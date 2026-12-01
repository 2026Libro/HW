#!/usr/bin/python3
"""Compare manual focus with a stationary text target in the frame center."""

import argparse
import csv
from datetime import datetime
from pathlib import Path
import statistics
import subprocess
import sys
import time

import cv2


def control(device, name, value=None):
    option = f"--get-ctrl={name}" if value is None else f"--set-ctrl={name}={value}"
    result = subprocess.run(
        ["v4l2-ctl", "-d", device, option], capture_output=True, text=True, check=True
    )
    if value is None:
        return int(result.stdout.strip().rsplit(":", 1)[1])
    if control(device, name) != value:
        raise RuntimeError(f"카메라 설정 적용 실패: {name}={value}")


def read_frame(camera):
    ok, frame = camera.read()
    if not ok or frame is None or frame.size == 0:
        raise RuntimeError("카메라 프레임 읽기 실패")
    if frame.shape[:2] != (1944, 2592):
        raise RuntimeError(f"실제 프레임 해상도 불일치: {frame.shape}")
    return frame


def settle(camera, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        read_frame(camera)


def countdown(seconds, camera=None):
    for remaining in range(seconds, 0, -1):
        print(f"  {remaining}초...", flush=True)
        if camera is None:
            time.sleep(1)
        else:
            settle(camera, 1.0)


def sharpness(frame):
    height, width = frame.shape[:2]
    # Score only the central half: keep book text inside this region.
    roi = frame[height // 4:3 * height // 4, width // 4:3 * width // 4]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def main():
    parser = argparse.ArgumentParser(description="고정된 책 글자를 대상으로 수동 초점 비교 촬영")
    parser.add_argument("--device", default="/dev/video0")
    parser.add_argument("--focus-values", nargs="+", type=int,
                        default=list(range(0, 121, 10)) + [122])
    parser.add_argument("--settle", type=float, default=2.0, help="초점 변경 후 안정화 시간(초)")
    parser.add_argument("--countdown", type=int, default=5, help="준비 완료 후 시작 대기 시간(초)")
    parser.add_argument("--shot-countdown", type=int, default=3, help="각 초점 촬영 전 카운트다운(초)")
    args = parser.parse_args()
    if any(not 0 <= value <= 122 for value in args.focus_values) or args.settle <= 0:
        parser.error("초점 값은 0~122, 안정화 시간은 0보다 커야 합니다")
    if args.countdown < 0 or args.shot_countdown < 0:
        parser.error("카운트다운은 0 이상의 정수여야 합니다")

    print("책 글자를 화면 중앙에 배치하고 카메라와 책을 고정하세요.", flush=True)
    print("Enter를 누르기 전에는 카메라를 열거나 촬영하지 않습니다. 취소: Ctrl+C", flush=True)
    try:
        input("준비되면 Enter를 누르세요: ")
    except EOFError:
        raise RuntimeError("입력을 받을 수 없습니다. SSH 터미널에서 직접 실행하세요.") from None
    print("시작 카운트다운", flush=True)
    countdown(args.countdown)

    output = (Path(__file__).resolve().parent / "images" / "focus_test" /
              datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    camera = cv2.VideoCapture()
    original = {}
    try:
        if not camera.open(args.device, cv2.CAP_V4L2):
            raise RuntimeError(f"카메라 연결 실패: {args.device}")
        camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 2592)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 1944)
        code = int(camera.get(cv2.CAP_PROP_FOURCC))
        fourcc = "".join(chr((code >> (8 * i)) & 255) for i in range(4))
        size = tuple(int(camera.get(prop)) for prop in
                     (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"적용 형식: {fourcc}, 해상도: {size[0]}x{size[1]}", flush=True)
        if fourcc != "MJPG" or size != (2592, 1944):
            raise RuntimeError("요청한 MJPG / 2592x1944가 적용되지 않았습니다")
        original["focus_automatic_continuous"] = control(args.device, "focus_automatic_continuous")
        control(args.device, "focus_automatic_continuous", 0)
        original["focus_absolute"] = control(args.device, "focus_absolute")
        output.mkdir(parents=True, exist_ok=False)
        print("카메라 초기 안정화 중 (3초 이상)...", flush=True)
        settle(camera, 3.0)
        results = []
        with (output / "scores.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["focus", "median_sharpness", "image"])
            for focus in dict.fromkeys(args.focus_values):
                print(f"초점 {focus}: 설정 및 안정화 중 ({args.settle}초 이상)", flush=True)
                control(args.device, "focus_absolute", focus)
                settle(camera, args.settle)
                print(f"초점 {focus}: 촬영 카운트다운", flush=True)
                countdown(args.shot_countdown, camera)
                print(f"▶ 촬영 중: 초점 {focus} (비교용 3프레임)", flush=True)
                samples = []
                for _ in range(3):
                    frame = read_frame(camera)
                    samples.append((sharpness(frame), frame))
                score = statistics.median(item[0] for item in samples)
                frame = min(samples, key=lambda item: abs(item[0] - score))[1]
                path = output / f"focus_{focus:03d}.jpg"
                if not cv2.imwrite(str(path), frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
                    raise RuntimeError(f"이미지 저장 실패: {path}")
                saved = cv2.imread(str(path))
                if saved is None or saved.shape != frame.shape:
                    raise RuntimeError(f"저장 이미지 검증 실패: {path}")
                writer.writerow([focus, f"{score:.3f}", str(path)])
                handle.flush()
                results.append((score, focus, path))
                print(f"초점 {focus:3d} | 중앙 선명도 {score:.3f} | {path}", flush=True)
        score, focus, path = max(results, key=lambda item: item[0])
        print(f"최고 점수: 초점 {focus}, 점수 {score:.3f}\n사진: {path}", flush=True)
        print("점수는 비교용입니다. 글자를 눈으로 확인하세요. 원래 초점 설정으로 복원합니다.")
    finally:
        try:
            for name in ("focus_absolute", "focus_automatic_continuous"):
                if name in original:
                    try:
                        control(args.device, name, original[name])
                    except (subprocess.SubprocessError, RuntimeError, OSError) as exc:
                        print(f"설정 복원 실패 ({name}): {exc}", file=sys.stderr)
        finally:
            camera.release()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("촬영을 중단했습니다.", file=sys.stderr)
        sys.exit(130)
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, cv2.error) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stderr, file=sys.stderr)
        sys.exit(1)
