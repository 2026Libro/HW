#!/usr/bin/python3
"""Take one photo after manually positioning the book 50 cm from the lens."""

from datetime import datetime
from pathlib import Path
import subprocess
import sys

import cv2

from camera_focus_test import control, countdown, read_frame, settle


def main():
    print("렌즈 앞면에서 책 표면까지 50cm로 맞추세요. 거리를 자동 측정하지는 않습니다.")
    print("책과 카메라를 평행하게 고정하세요. MJPG / 2592x1944 / 수동 초점 52")
    input("준비되면 Enter를 누르세요 (취소: Ctrl+C): ")
    device = "/dev/video0"
    camera = cv2.VideoCapture()
    original = {}
    try:
        if not camera.open(device, cv2.CAP_V4L2):
            raise RuntimeError("카메라 연결 실패: /dev/video0")
        camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 2592)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 1944)
        code = int(camera.get(cv2.CAP_PROP_FOURCC))
        fourcc = "".join(chr((code >> (8 * i)) & 255) for i in range(4))
        size = tuple(int(camera.get(prop)) for prop in
                     (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"실제 적용: {fourcc}, {size[0]}x{size[1]}", flush=True)
        if fourcc != "MJPG" or size != (2592, 1944):
            raise RuntimeError("요청한 형식 또는 해상도 적용 실패")
        original["focus_automatic_continuous"] = control(device, "focus_automatic_continuous")
        control(device, "focus_automatic_continuous", 0)
        original["focus_absolute"] = control(device, "focus_absolute")
        control(device, "focus_absolute", 52)
        print("수동 초점 52 적용. 카메라 안정화 중 (3초 이상)...", flush=True)
        settle(camera, 3)
        print("촬영 카운트다운", flush=True)
        countdown(5, camera)
        print("▶ 지금 촬영합니다!", flush=True)
        frame = read_frame(camera)
        folder = Path(__file__).resolve().parent / "images" / "quality_test"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"distance_50cm_focus52_{datetime.now():%Y%m%d_%H%M%S_%f}.jpg"
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise RuntimeError("JPEG 인코딩 실패")
        # Exclusive creation prevents overwriting any existing photo.
        with path.open("xb") as handle:
            handle.write(encoded.tobytes())
        saved = cv2.imread(str(path))
        if saved is None or saved.shape[:2] != (1944, 2592):
            raise RuntimeError(f"저장 이미지 검증 실패: {path}")
        print(f"촬영 성공: 2592x1944, {path.stat().st_size} bytes\n저장: {path}", flush=True)
    finally:
        try:
            for name in ("focus_absolute", "focus_automatic_continuous"):
                if name in original:
                    try:
                        control(device, name, original[name])
                    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                        print(f"설정 복원 실패 ({name}): {exc}", file=sys.stderr)
        finally:
            camera.release()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("촬영 중단", file=sys.stderr)
        sys.exit(130)
    except (EOFError, OSError, RuntimeError, ValueError, subprocess.SubprocessError, cv2.error) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stderr, file=sys.stderr)
        sys.exit(1)
