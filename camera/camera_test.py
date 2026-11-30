#!/usr/bin/python3
"""Capture one USB webcam photo using OpenCV's V4L2 backend."""

from datetime import datetime
from pathlib import Path
import sys
import time

import cv2


def main():
    output = (Path(__file__).resolve().parent / "images" /
              f"photo_{datetime.now():%Y%m%d_%H%M%S_%f}.jpg")
    print(f"OpenCV: {cv2.__version__}", flush=True)
    errors = []
    for device in ("/dev/video0", "/dev/video1"):
        print(f"Opening {device} with V4L2", flush=True)
        camera = cv2.VideoCapture(device, cv2.CAP_V4L2)
        try:
            if not camera.isOpened():
                raise RuntimeError("Could not open camera (check permissions or device usage)")
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
            print(
                f"Negotiated resolution: {int(camera.get(cv2.CAP_PROP_FRAME_WIDTH))}x"
                f"{int(camera.get(cv2.CAP_PROP_FRAME_HEIGHT))}", flush=True
            )
            # Discard initial frames while exposure and white balance settle.
            for _ in range(15):
                ok, frame = camera.read()
                if not ok or frame is None or frame.size == 0:
                    raise RuntimeError("Failed to read a warm-up frame")
                time.sleep(0.1)
            print("준비 완료. 엔터를 누르면 5초 뒤 촬영합니다. 취소: Ctrl+C", flush=True)
            # Keep draining frames while waiting so the captured image is current.
            import select
            while not select.select([sys.stdin], [], [], 0)[0]:
                ok, frame = camera.read()
                if not ok or frame is None or frame.size == 0:
                    raise RuntimeError("촬영 대기 중 프레임 읽기 실패")
            if sys.stdin.readline() == "":
                raise RuntimeError("입력을 받을 수 없습니다. 터미널에서 직접 실행하세요.")
            deadline = time.monotonic() + 5
            remaining_shown = None
            while time.monotonic() < deadline:
                remaining = int(deadline - time.monotonic()) + 1
                if remaining != remaining_shown:
                    print(f"{remaining}초...", flush=True)
                    remaining_shown = remaining
                ok, frame = camera.read()
                if not ok or frame is None or frame.size == 0:
                    raise RuntimeError("카운트다운 중 프레임 읽기 실패")
            print("촬영!", flush=True)
            ok, frame = camera.read()
            if not ok or frame is None or frame.size == 0:
                raise RuntimeError("Failed to capture photo")
        except (RuntimeError, cv2.error) as exc:
            errors.append(f"{device}: {exc}")
            print(errors[-1], file=sys.stderr, flush=True)
            continue
        finally:
            camera.release()

        output.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(output), frame):
            raise RuntimeError(f"Failed to save {output}")
        saved = cv2.imread(str(output))
        if saved is None or saved.shape != frame.shape:
            raise RuntimeError(f"Saved image verification failed: {output}")
        height, width = saved.shape[:2]
        print(f"SUCCESS: device={device}, image={width}x{height}")
        print(f"Saved: {output} ({output.stat().st_size} bytes)")
        return 0
    raise RuntimeError("All camera devices failed:\n" + "\n".join(errors))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, cv2.error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
