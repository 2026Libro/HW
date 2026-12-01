#!/usr/bin/python3
"""Capture five fresh webcam frames at five-second start intervals."""

from datetime import datetime
from pathlib import Path
import sys
import time

import cv2


DEVICE = "/dev/video0"
COUNT = 5
INTERVAL = 5.0
OUTPUT_DIR = Path(__file__).resolve().parent / "images" / "auto"


def read_frame(camera, context):
    ok, frame = camera.read()
    if not ok or frame is None or frame.size == 0:
        raise RuntimeError(f"{context}: 카메라 프레임 읽기 실패")
    return frame


def main():
    print(f"OpenCV {cv2.__version__}, 장치: {DEVICE}, 백엔드: V4L2", flush=True)
    camera = cv2.VideoCapture()
    try:
        if not camera.open(DEVICE, cv2.CAP_V4L2):
            raise RuntimeError(f"카메라 연결 실패: {DEVICE} (연결·권한·사용 중 여부 확인)")
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        width = int(camera.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(camera.get(cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"요청 해상도: 1280x720, 장치 협상 해상도: {width}x{height}", flush=True)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        for _ in range(15):
            read_frame(camera, "카메라 안정화")
            time.sleep(0.1)

        starts = []
        first_start = time.monotonic()
        for number in range(1, COUNT + 1):
            deadline = first_start + (number - 1) * INTERVAL
            # Drain frames during the wait so the next capture is current.
            while time.monotonic() < deadline:
                read_frame(camera, "촬영 대기")
            started = time.monotonic()
            captured_at = datetime.now().astimezone().isoformat(timespec="milliseconds")
            frame = read_frame(camera, f"사진 {number} 촬영")
            starts.append(started)
            output = OUTPUT_DIR / f"book_{number}.jpg"
            if not cv2.imwrite(str(output), frame):
                raise RuntimeError(f"이미지 저장 실패: {output}")
            saved = cv2.imread(str(output))
            if saved is None or saved.shape != frame.shape:
                raise RuntimeError(f"저장 이미지 검증 실패: {output}")
            actual_height, actual_width = saved.shape[:2]
            interval = "첫 촬영" if number == 1 else f"시작 간격 {started - starts[-2]:.3f}초"
            print(
                f"[{number}/{COUNT}] 촬영 시각: {captured_at} | {interval} | "
                f"{actual_width}x{actual_height} | {output} ({output.stat().st_size} bytes)",
                flush=True,
            )
        print("완료: 사진 5장 저장 및 재읽기 검증 성공", flush=True)
        return 0
    finally:
        camera.release()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("사용자 중단: 카메라 해제 완료", file=sys.stderr)
        sys.exit(130)
    except (RuntimeError, OSError, cv2.error) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        sys.exit(1)
