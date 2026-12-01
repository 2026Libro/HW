#!/usr/bin/env python3
"""USB webcam preview and full-size snapshots over a forwarded local port."""

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import sys
from threading import Condition, Thread
from time import monotonic

import cv2


ADDRESS = ("127.0.0.1", 8765)
OUTPUT_DIR = Path(__file__).resolve().parent / "images"
RESOLUTIONS = ((2592, 1944), (2048, 1536), (1920, 1080), (1600, 1200),
               (1280, 960), (1280, 720), (640, 480))
PREVIEW_WIDTH = 1280
PREVIEW_FPS = 12

PAGE = """<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>책등 카메라</title>
<style>
body { margin: 1rem auto; padding: 0 1rem; max-width: 1280px;
       background: #17191c; color: #f5f5f5; font: 1rem system-ui, sans-serif; }
header { display: flex; align-items: center; gap: 1rem; flex-wrap: wrap; }
h1 { font-size: 1.25rem; }
button { padding: .65rem 1rem; font: inherit; cursor: pointer; }
img { display: block; width: auto; max-width: 100%; height: auto; background: #090a0b; }
#status { min-height: 1.5em; overflow-wrap: anywhere; }
</style>
<header>
<h1>책등 카메라</h1>
<button id="capture" type="button">사진 촬영</button>
<span>촬영 해상도 __RESOLUTION__</span>
</header>
<p id="status" role="status"></p>
<img id="preview" src="/stream" alt="책등 실시간 미리보기">
<script>
const button = document.getElementById('capture');
const status = document.getElementById('status');
document.getElementById('preview').addEventListener('error', () => {
  status.textContent = '미리보기 연결이 끊겼습니다. Pi 터미널을 확인하고 페이지를 새로고침하세요.';
});
button.addEventListener('click', async () => {
  button.disabled = true;
  status.textContent = '사진 저장 중…';
  try {
    const response = await fetch('/capture', {
      method: 'POST', headers: {'X-Camera-Capture': '1'}
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    status.textContent = `저장 완료 · images/${result.file} (${result.width}×${result.height})`;
  } catch (error) {
    status.textContent = '촬영 실패 · ' + error.message;
  } finally {
    button.disabled = false;
  }
});
</script>
</html>
"""


def read_frame(camera):
    ok, frame = camera.read()
    if not ok or frame is None or frame.size == 0:
        raise RuntimeError("카메라 프레임을 읽을 수 없습니다.")
    return frame


def configure_camera(camera):
    if not camera.isOpened():
        raise RuntimeError("/dev/video0을 열 수 없습니다. USB 연결, 권한, 다른 촬영 프로그램을 확인하세요.")
    camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    camera.set(cv2.CAP_PROP_FPS, 15)
    for width, height in RESOLUTIONS:
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        negotiated = (int(camera.get(cv2.CAP_PROP_FRAME_WIDTH)),
                      int(camera.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        try:
            frame = read_frame(camera)
        except (RuntimeError, cv2.error) as error:
            print(f"요청 {width}×{height}, 협상 {negotiated[0]}×{negotiated[1]}: {error}",
                  file=sys.stderr, flush=True)
            continue
        actual = frame.shape[1], frame.shape[0]
        print(f"요청 {width}×{height}, 협상 {negotiated[0]}×{negotiated[1]}, "
              f"실제 프레임 {actual[0]}×{actual[1]}", flush=True)
        if actual == (width, height) or (width, height) == RESOLUTIONS[-1]:
            for _ in range(8):
                frame = read_frame(camera)
            return frame
    raise RuntimeError("읽을 수 있는 카메라 해상도를 찾지 못했습니다.")


def encode_preview(frame):
    height, width = frame.shape[:2]
    if width > PREVIEW_WIDTH:
        frame = cv2.resize(frame, (PREVIEW_WIDTH, round(height * PREVIEW_WIDTH / width)),
                           interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise RuntimeError("미리보기 JPEG를 만들 수 없습니다.")
    return jpeg.tobytes()


class Preview:
    def __init__(self, frame):
        self.condition = Condition()
        self.height, self.width = frame.shape[:2]
        self.frame = frame
        self.jpeg = encode_preview(frame)
        self.sequence = 0
        self.closed = False

    def publish(self, frame, jpeg=None):
        with self.condition:
            self.frame = frame
            if jpeg is not None:
                self.jpeg = jpeg
                self.sequence += 1
                self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()

    def capture(self):
        with self.condition:
            if self.closed:
                raise RuntimeError("카메라가 종료되었습니다.")
            frame = self.frame
            captured_at = datetime.now().astimezone()
        filename = f"preview_{captured_at:%Y%m%d_%H%M%S_%f}.jpg"
        ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise RuntimeError("촬영 JPEG를 만들 수 없습니다.")
        with (OUTPUT_DIR / filename).open("xb") as output:
            output.write(jpeg.tobytes())
        height, width = frame.shape[:2]
        print(f"저장: {OUTPUT_DIR / filename} ({width}×{height})", flush=True)
        return {"file": filename, "width": width, "height": height}


class CameraHandler(BaseHTTPRequestHandler):
    def send_bytes(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        preview = self.server.preview
        if self.path == "/":
            resolution = f"{preview.width}×{preview.height}"
            self.send_bytes(200, "text/html; charset=utf-8",
                            PAGE.replace("__RESOLUTION__", resolution).encode())
        elif self.path == "/stream":
            self.stream(preview)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/capture":
            self.send_error(404)
            return
        if self.headers.get("X-Camera-Capture") != "1":
            self.send_error(403)
            return
        try:
            result = self.server.preview.capture()
            status = 201
        except (RuntimeError, OSError, cv2.error) as error:
            result = {"error": str(error)}
            status = 503
        self.send_bytes(status, "application/json; charset=utf-8",
                        json.dumps(result, ensure_ascii=False).encode())

    def stream(self, preview):
        self.connection.settimeout(5)
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        sequence = -1
        try:
            while True:
                with preview.condition:
                    preview.condition.wait_for(
                        lambda: preview.closed or preview.sequence != sequence)
                    if preview.closed:
                        return
                    sequence, jpeg = preview.sequence, preview.jpeg
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n"
                                 + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                                 + jpeg + b"\r\n")
        except (ConnectionError, TimeoutError):
            pass


def main():
    with ThreadingHTTPServer(ADDRESS, CameraHandler) as server:
        camera = cv2.VideoCapture()
        try:
            camera.open("/dev/video0", cv2.CAP_V4L2)
            preview = Preview(configure_camera(camera))
            server.preview = preview
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            worker = Thread(target=server.serve_forever)
            worker.start()
            print(f"미리보기: http://{ADDRESS[0]}:{ADDRESS[1]}  |  종료: Ctrl+C", flush=True)
            try:
                next_preview = 0.0
                while True:
                    frame = read_frame(camera)
                    now = monotonic()
                    jpeg = None
                    if now >= next_preview:
                        jpeg = encode_preview(frame)
                        next_preview = now + 1 / PREVIEW_FPS
                    preview.publish(frame, jpeg)
            finally:
                preview.close()
                server.shutdown()
                worker.join()
        finally:
            camera.release()


def stop(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    try:
        main()
    except KeyboardInterrupt:
        print("종료: 카메라 해제", flush=True)
    except (RuntimeError, OSError, cv2.error) as error:
        sys.exit(f"오류: {error}")
