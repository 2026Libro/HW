# 카메라 촬영 도구

기존 촬영 스크립트 5개의 내용을 변경하지 않고 이 폴더로 이전했습니다.

## 환경과 의존성

Raspberry Pi / Linux와 V4L2 USB 카메라를 사용합니다. 외부 Python 의존성은 OpenCV의 `cv2`이며 나머지 import는 Python 표준 라이브러리 또는 같은 폴더의 모듈입니다.
OpenCV는 NumPy를 함께 사용합니다. `v4l2-ctl`은 Python 패키지가 아닌 OS 명령이며 초점 제어 스크립트에서 필요합니다.

이번 이전 검증 환경은 Python 3.13.5, OpenCV 4.10.0, NumPy 2.2.4입니다. 다른 버전의 호환성이나 새 환경에서의 재설치는 검증하지 않았습니다.
Raspberry Pi OS/Debian 계열에서 시스템 패키지를 사용하는 설치 예시는 다음과 같습니다. 이번 작업에서는 패키지를 추가 설치하지 않았습니다.

```bash
sudo apt update
sudo apt install python3-opencv v4l-utils
/usr/bin/python3 -c "import cv2; print(cv2.__version__)"
v4l2-ctl --version
```

가상환경을 사용한다면 시스템 OpenCV가 보이도록 구성하거나 해당 환경에 맞는 OpenCV를 별도로 설치해야 합니다. 시스템 Python과 가상환경의 패키지를 혼동하지 마세요.

## 실행

저장소 루트에서 다음과 같이 파일 경로로 실행합니다. 다른 디렉터리에서는 절대 경로를 사용할 수 있습니다.

```bash
cd /home/pi/HW
/usr/bin/python3 camera/camera_test.py
/usr/bin/python3 camera/camera_auto.py
/usr/bin/python3 camera/camera_preview.py
/usr/bin/python3 camera/camera_focus_test.py --focus-values 48 52 56
/usr/bin/python3 camera/camera_50cm.py
```

각 명령은 개별 프로그램입니다. 카메라를 동시에 점유하지 않도록 하나씩 실행합니다.
`camera_50cm.py`는 같은 폴더의 `camera_focus_test.py`에서 `control`, `countdown`, `read_frame`, `settle`을 가져옵니다.
파일 직접 실행 시 Python이 스크립트 폴더를 import 경로에 넣으므로 별도 PYTHONPATH 설정이 필요 없습니다.
패키지 실행(`python -m camera.camera_50cm`)은 현재 import 구조의 지원 대상이 아닙니다.

| 스크립트 | 동작과 장치 | 저장 위치 |
| --- | --- | --- |
| camera_test.py | `/dev/video0`, 실패 시 `/dev/video1`; Enter 후 5초 대기 촬영, 1280×720 요청 | `camera/images/photo_*.jpg` |
| camera_auto.py | `/dev/video0`; 시작 후 자동으로 5초 간격 5장 촬영, 1280×720 요청 | `camera/images/auto/book_1.jpg` ~ `book_5.jpg` |
| camera_preview.py | `/dev/video0`; 가용 해상도 선택, 웹 미리보기와 버튼 촬영 | `camera/images/preview_*.jpg` |
| camera_focus_test.py | Enter 후 초점별 비교; 기본 `/dev/video0`, MJPG 2592×1944 | `camera/images/focus_test/<실행시각>/focus_*.jpg`, `scores.csv` |
| camera_50cm.py | 50cm 수동 배치, Enter 후 안정화·카운트다운; `/dev/video0`, MJPG 2592×1944, 수동 초점 52 | `camera/images/quality_test/distance_50cm_focus52_*.jpg` |

저장 위치는 각 파일의 `__file__` 기준이며 현재 작업 디렉터리에 영향받지 않습니다.
`camera_auto.py`의 `book_1.jpg`~`book_5.jpg`는 재실행 시 덮어씁니다. 다른 촬영 프로그램은 시각 기반 이름을 사용합니다.
50cm 거리는 자동 측정하지 않습니다. 수동 초점 지원 장치와 요청 해상도 지원 여부를 확인해야 합니다.

웹 미리보기는 `127.0.0.1:8765`에서만 열립니다. 원격 PC에서 사용할 때는 SSH 포트 포워딩 후 PC의 `http://127.0.0.1:8765`를 엽니다.

```bash
ssh -L 8765:127.0.0.1:8765 <Pi사용자>@<Pi호스트>
```

## 검증과 데이터 관리

이전 시 코드 5개의 SHA-256이 준비 복사본과 일치함을 확인했습니다.
Python 구문·실제 OpenCV import·보조 함수·JPEG 처리·출력 경로·Git 제외 동작은 장치 없이 검사합니다.
실제 촬영, 렌즈 이동과 복원, 카운트다운 타이밍, HTTP 스트리밍의 실장치 동작은 별도 확인이 필요합니다.

`camera/images/`, CSV, 캐시, 가상환경, `.env`와 인증 파일은 루트 `.gitignore`로 제외합니다.
사진과 자동 생성 실험 데이터는 커밋하지 않습니다. 소스에 직접 입력한 비밀 값은 Git 제외 설정으로 차단되지 않으므로 별도 검사합니다.
