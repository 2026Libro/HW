# OpenAPI 기반 스캔 세션·이미지 전송 (Issue #3)

`upload/client.py`는 스캔 세션 시작/종료, Raw JPEG/PNG 전송, 이미지·OCR 상태 조회를 제공한다. `upload/preview.py`는 원본 `camera/camera_preview.py`의 프레임 읽기·해상도 협상·MJPEG 미리보기를 재사용한다. 원본 카메라 코드 5개는 수정하지 않는다.

전원 문제로 실제 카메라는 실행하지 않는다. 기본적으로 loopback 전용이며, 허가된 HTTPS 원본에 한해 `HW_ALLOW_REMOTE=1`로 연결한다. localhost는 실제 연결 시 127.0.0.1로 고정하며 리다이렉트나 프록시는 사용하지 않는다. 자동 검증은 합성 이미지 및 로컬 Mock을 사용하며, 허가 후 기존 JPG의 실제 백엔드 접수도 검증했다.

## 근거와 확정 규격

2026-12-01 확보한 [OpenAPI](https://outspoken-giggle-alienable.ngrok-free.dev/openapi.json), Library Robot Backend 0.1.0 / OpenAPI 3.1.0에 근거한다. 서버 주소는 `https://outspoken-giggle-alienable.ngrok-free.dev`이나 실행 예제의 대상은 로컬 Mock이다. 관련 경로와 참조 스키마를 값 변경 없이 발췌한 오프라인 자료는 `tests/fixtures/backend-openapi.json`이다. 변경 전의 공개 명세 스냅샷이므로 최신 서버 변경을 자동 반영하지 않는다.

| 동작 | 요청·데이터 | 응답 |
| --- | --- | --- |
| 세션 생성 | POST /scan-sessions, JSON robot_id·shelf_id | 201, 서버 발급 id |
| 세션 조회 | GET /scan-sessions/{session_id} | 200, 세션 상태 |
| 세션 목록 | GET /scan-sessions?shelf_id=… | 200, items |
| 업로드 | POST /scan-sessions/{session_id}/images, Raw JPEG/PNG, query slot_id·captured_at·image_id | 202 신규 접수 / 200 이미 접수된 ID |
| 촬영 종료 | POST /scan-sessions/{session_id}/finish, JSON status | 200, 세션 상태 |
| 이미지 목록/OCR | GET /scan-sessions/{session_id}/images | 200, 이미지별 상태 |
| 이미지/OCR 단건 | GET /scan-images/{image_id} | 200, ScanImageRead |

- robot_id: `R` + 숫자 3자리 이상(예: R001). shelf_id: `R-01` 형태. slot_id: `R-01-01` 형태. Mock의 기본 로봇 키는 R001에만 연결된 것으로 모델링한다.
- 세션 ID는 생성 응답의 id를 사용한다. 기존 `mock-scan-001`을 실제 세션 ID로 간주하거나 변환하지 않는다.
- image_id는 서버 명세상 선택 항목이나 안전한 재시도를 위해 클라이언트에서는 필수다. `IMG-` + 영숫자/밑줄/하이픈 1~40자. 웹은 `IMG-` + UUID hex 32자로 생성해 파일과 작업 JSON에 고정한다.
- captured_at은 시간대를 포함하는 ISO 8601 문자열이다. 테스트 모드는 실제 촬영 시간이 아닌 합성 프레임의 모의 저장 시각을 사용한다.
- MIME은 image/jpeg 또는 image/png, 본문은 multipart/base64가 아닌 파일 bytes다. 클라이언트는 시작·종료 시그니처를 확인하며 완전한 이미지 디코딩 검증은 하지 않는다.
- Idempotency-Key 헤더는 보내지 않는다. query의 동일 image_id로 서버 중복 저장을 방지한다.
- 202는 **이미지 접수 성공**이다. OCR 상태 `PENDING`(대기), `PROCESSING`(처리 중), `DONE`(완료), `FAILED`(OCR 실패)는 별도 조회한다. OCR 실패가 이미지 업로드 실패라는 뜻은 아니다.
- 정상 응답의 id·세션·칸·OCR 상태를 검증한다. 중복 200은 최초 저장 정보를 반환한다. 방어적으로 응답이 비어 있거나 예상 이미지 형식이 아니면 GET /scan-images/{id}로 접수 여부를 확인한다. 신규 202의 잘못된 본문은 성공으로 기록하지 않는다.
- 종료 status는 COMPLETED 또는 INCOMPLETE다. 종료와 OCR 완료는 별개다. 클라이언트가 analysis-complete나 AI API를 호출하지 않는다.

## 확정 규격과 설정

| 환경변수 | 로컬 기본값 | 의미·미확정 범위 |
| --- | --- | --- |
| HW_BACKEND_URL | 없음, 필수 | 실행 시 http://127.0.0.1:8766. 실제 원격 주소는 차단 |
| HW_API_KEY | 없음, 필수 | 키는 환경변수에서 읽는다. 예제는 공개 더미 값 |
| HW_AUTH_HEADER | X-API-Key | 확정 헤더. 다른 값은 거부 |
| HW_MAX_IMAGE_BYTES | 20971520 | 확정 상한 20,971,520바이트. 로컬에서 더 낮게 제한 가능 |
| HW_CONFLICT_STATUSES | 409 | 자동 재시도하지 않을 4xx 코드 목록. 409는 항상 재시도 대상에서 제외 |
| HW_MOCK_ROBOT_ID | R001 | Mock에서 키에 연결된 로봇 ID |

2026-12-01 담당자 최종 확정: robot_id `R001`, shelf_id `R-01`, slot_id `R-01-01`을 웹 기본값과 예제에서 사용한다. 기존 ID 형식 검증은 유지한다.

동일 image_id와 동일 세션·칸은 200과 최초 저장 정보를 반환한다. 사진 내용·촬영 시각이 달라도 최초 저장 정보와 원본 bytes를 보존하며, COMPLETED/INCOMPLETE 종료 뒤에도 동일하게 처리한다. 동일 image_id의 다른 세션 또는 칸은 409 `DUPLICATE_REQUEST`다. Mock 오류 JSON은 `{"code":"DUPLICATE_REQUEST"}`로 모델링한다(오류 JSON의 필드명은 별도로 확정받지 않음). 이전 HW_MOCK_CONFLICT_POLICY 설정은 제거했다.

클라이언트 ledger는 같은 image_id의 대상 주소·이미지·MIME·전체 메타데이터 변경을 계속 거부한다. 웹도 기존 ID의 세션·칸 변경을 거부하고, 재시도는 보존된 사진과 메타데이터를 사용한다. 종료 후 신규 이미지 거부 및 서가 불일치 오류 상태는 Mock의 로컬 모델 정책이다.

기본 timeout 5초, 업로드/GET 최대 재시도 2회(총 3회). 408/429/500/502/503/504와 연결 실패·타임아웃만 지수 대기(0.25초부터 최대 4초) 후 재시도한다. 인증 오류와 설정한 충돌 코드는 재시도하지 않는다. Retry-After 등 서버별 재시도 정책은 미확정이다. 라이브러리 생성자의 timeout/retries로 조정한다.

**세션 생성과 종료 POST는 자동 재시도하지 않는다.** 생성의 결과가 불명확하면 로컬에 uncertain을 남기고 새 생성을 차단한다. 조회된 서버 세션 목록에서 담당 로봇·서가에 맞는 ID를 확인해 기존 세션 불러오기로 복구한다. 명확한 400/401/403/404/413/415/422 거부는 새 생성 재시도를 허용한다. 종료 응답 유실은 세션 조회로 먼저 확인하며 이미 같은 상태로 종료됐다면 POST를 반복하지 않는다. 서버에 세션 생성 멱등성 규격이 없으므로 후보가 없다는 이유만으로 자동 재생성하지 않는다.

## 로컬 실행

작업 경로 `/home/pi/HW`, 브랜치 `feature/3-camera-upload`. 두 터미널에 같은 Mock 인증 헤더·키를 설정한다. 운영 키를 예제에 넣거나 CLI 인자로 전달하지 않는다.

터미널 1:

```bash
cd /home/pi/HW
export HW_BACKEND_URL=http://127.0.0.1:8766
export HW_API_KEY=local-test-key
export HW_AUTH_HEADER=X-API-Key
export HW_MAX_IMAGE_BYTES=20971520
python3 -m upload.mock_server
```

Mock은 127.0.0.1:8766에 바인딩하고 `outputs/mock-openapi.sqlite3`에 세션, 이미지 메타데이터·fingerprint·Raw bytes를 저장한다. 이전 `outputs/mock.sqlite3`는 보존하며 사용하지 않는다. Mock은 AI를 호출하지 않으므로 기본 OCR 상태는 PENDING이다. 테스트에서만 `set_ocr_status()`로 PROCESSING/DONE/FAILED를 모의한다.

터미널 2:

```bash
cd /home/pi/HW
export HW_BACKEND_URL=http://127.0.0.1:8766
export HW_API_KEY=local-test-key
export HW_AUTH_HEADER=X-API-Key
mkdir -p outputs
python3 - <<'PY'
from pathlib import Path
import cv2
import numpy as np
p = Path('outputs/test.png')
if not p.exists():
    assert cv2.imwrite(str(p), np.full((1944, 2592, 3), 160, np.uint8))
PY
python3 -m upload.preview --test-image outputs/test.png
```

VS Code Ports에서 8765를 전달하고 표시된 전달 주소로 접속한다. 보통 PC의 http://127.0.0.1:8765 이지만 다른 포트가 배정되면 표시된 주소를 사용한다. Mock 포트 8766은 전달할 필요가 없다. 열린 폴더가 /home/pi/2026Libro여도 프로그램 실행 디렉터리는 /home/pi/HW다.

1. 로봇 R001 / 서가 R-01로 **세션 시작**. 서버 발급 ID는 읽기 전용으로 표시하고 로컬에 보존한다.
2. 칸 R-01-01 입력 후 **촬영 및 전송**. 합성 프레임을 원본 크기 JPEG 품질 95로 먼저 저장한다. 접수 성공과 별도로 OCR 대기/진행/완료/실패를 표시한다.
3. 실패하면 **같은 사진 전송 재시도** 또는 보존된 사진 버튼을 사용한다. 이미지 bytes·ID·시각·세션·칸을 유지하며 재촬영하지 않는다. 같은 세션에 미접수 작업이 있으면 새 전송 촬영보다 먼저 해결해야 한다.
4. **이미지·OCR 상태 조회** 또는 5초 간격 조회로 상태 확인. OCR 조회 실패가 이미 접수된 이미지의 실패로 바뀌지는 않는다.
5. 전부 접수됐으면 COMPLETED로 **세션 종료**. 미접수 작업이 있으면 COMPLETED를 차단하며, 중단 보고는 INCOMPLETE를 선택한다. 종료 후 이미 접수된 ID의 재전송은 가능하지만 신규 접수 가능 여부는 별도 규격이다.

**사진 저장**은 전송 없는 독립 저장이며 스캔 접수 대상에 자동 포함하지 않는다. **새 촬영 준비**는 브라우저 선택만 해제하며 기존 실패 파일을 삭제하지 않는다. 시작·종료·업로드는 UI busy 상태와 서버 lock으로 직렬화한다. 응답 유실 시 browser localStorage의 pending ID로 같은 작업을 확인할 수 있다. 저장된 세션은 서버 재시작 후 로드하고 상태 조회로 갱신한다. 생성 결과 불명 시 화면의 후보 ID를 선택하고 로봇/서가를 확인해 **기존 세션 불러오기**를 누른다.

웹 작업 디렉터리는 `outputs/openapi-preview/`이며 JPEG·작업 JSON·ledger와 `sessions/state.json`을 보존한다. 변경 전 프로그램은 `outputs/pre-openapi-backup/`에 보관했고, 기존 `outputs/preview-upload/`의 파일은 변환·삭제·재전송하지 않는다. 예전 UUID/slot-R-01/Mock 세션 ID는 새 규격으로 자동 변환하지 않는다.

원본 미리보기 코드와 마찬가지로 loopback에서만 제공한다. 웹의 키는 서버 환경변수에만 있으며 HTML·JSON·접근 로그에 노출하지 않는다. 파일·메타데이터·DB·키를 공개 포트나 Git에 노출하지 않는다. 저장 파일/JSON 간 비정상 종료로 남은 고아 파일은 자동 삭제하지 않으므로 디스크 오류 시 로컬을 확인한다. ledger만으로 서버 중복 방지를 보장할 수 없으며 서버 image_id 멱등성이 필요하다.

실제 카메라 모드는 명시적 `--camera` 옵션 뒤에만 있으나 이번에는 실행하지 않았고 전원 교체 전에는 사용하지 않는다. 세션 단위 이미지를 왼쪽부터 촬영 시각 순서로 전송하는 것은 작업자가 지켜야 한다. 미접수 작업 우선 재시도로 순서를 보조하지만 물리적인 좌우 위치를 프로그램이 판단하지는 않는다.

## CLI

기존 임시 CLI는 명시적 하위 명령으로 변경됐다. `--ledger`는 하위 명령보다 앞에 지정한다. 생성 후 반환된 id를 이후 명령의 `<서버발급ID>`에 넣는다.

```bash
python3 -m upload.client start --robot-id R001 --shelf-id R-01
python3 -m upload.client sessions --shelf-id R-01
python3 -m upload.client session --session-id '<서버발급ID>'
python3 -m upload.client upload outputs/test.png \
  --scan-session-id '<서버발급ID>' --slot-id R-01-01 \
  --captured-at '2026-12-01T16:00:00+09:00' --image-id IMG-example-001
python3 -m upload.client images --session-id '<서버발급ID>'
python3 -m upload.client image --image-id IMG-example-001
python3 -m upload.client finish --session-id '<서버발급ID>' --status COMPLETED
```

예제 captured_at은 합성 이미지용 고정값이므로 실제 촬영 시각으로 사용하지 않는다. CLI start는 자동 재시도하지 않지만 웹과 같은 로컬 uncertain 관리는 하지 않는다. 결과 불명 시 sessions로 먼저 확인한다. 업로드 재시도는 같은 ID·입력·ledger를 유지한다. CLI는 성공 시 0, 실패 시 1로 종료하고 키나 응답 본문을 포함하는 예외 원문을 출력하지 않는다.

## 검증

```bash
python3 -m unittest discover -s tests -v
```

기존 22개 회귀 테스트는 삭제하지 않고 실제 세션·ID 형식으로 입력을 갱신했다. JPEG/PNG, 20,971,520바이트 경계, 파일 보존, HTTP 오류·타임아웃·재시도·동시 중복, MJPEG 연속 프레임, 2592×1944 합성 이미지 저장, CLI·키 비노출 검증을 유지한다.

신규 계약 테스트는 세션 발급/종료/복구, 실제 query·ID 형식, 202와 200(본문 없음/비정형 JSON), 모든 OCR 상태, 미접수 상태 종료 방지, 결과 불명 중복 생성 방지, 인증 헤더·크기·Mock 충돌 설정, Raw bytes 보존, 원격 차단을 검증한다. Chromium에서는 실제 UI의 세션 시작 → 업로드 실패 → 동일 이미지 재시도 → 접수 성공 → Mock OCR 완료 조회 → 세션 종료를 실행한다. 브라우저 하네스는 미리보기 응답을 유한 JPEG로 제공하며 연속 MJPEG는 별도 HTTP 테스트로 검증한다. Chromium이 없으면 브라우저 케이스만 skip된다. 클라이언트·Mock은 표준 라이브러리, 웹/합성 이미지 테스트는 기존 OpenCV·NumPy를 사용한다.

### 이전 OpenAPI 반영 검증 결과 (역사적 기록, 최종 확정 반영 전)

전체 `python3 -m unittest discover -s tests -v`: **40개 통과, skip 없음, 25.865초**. 기존 22개 검증을 유지·갱신했고 신규 18개 API 검증을 추가했다. Chromium의 세션 시작·전송 실패·동일 이미지 재시도·접수 성공·모의 OCR DONE 조회·세션 종료까지 통과했다.

새 Python 소스 구문 검사, git diff --check, 기존 camera/ 추적 파일이 HEAD와 동일함을 확인했다. Git 후보 18개에서 출력물·DB·로그·캐시·에디터 설정이 없고 검사한 개인 키/GitHub 토큰/AWS 키 형식이 검출되지 않았다. 실제 API Key는 사용하지 않았으며 로컬 더미 키만 사용했다.

구버전 로컬 테스트 서버는 종료하고 새 Mock(8766)과 테스트 이미지 웹 서버(8765)를 실행했다. 기존 사용자 테스트 DB/사진은 보존했으며 새 DB와 작업 폴더를 사용한다. 현재 UI는 R001 / R-01로 세션을 시작한 뒤 R-01-01으로 테스트한다. Mock의 OCR 기본값은 PENDING이며 실제 AI나 카메라를 실행하지 않는다.

당시에는 API 헤더·크기·동일 ID 처리가 미확정이었다. 현재 규격은 위 확정 규격 절을 따른다. 실제 백엔드·카메라 실행 및 커밋·push는 수행하지 않았다.

이전 임시 API 사용자 검증 기록은 아래에 역사적 결과로 남긴다. 해당 기록은 현재 OpenAPI 호환성 검증 결과가 아니며 이전 파일과 DB를 보존했다.

### 사용자 PC 브라우저 직접 검증 (2026-12-01 KST)

사용자가 PC 브라우저에서 세션 `mock-scan-001`, 서가 칸 `slot-R-01`을 입력해 **촬영 및 전송**을 누르고 성공 메시지를 확인했다. 아래 저장 결과와 수신 기록을 별도로 대조했다.

| 항목 | 확인 결과 |
| --- | --- |
| 로컬 JPEG | `outputs/preview-upload/upload_2cc3e7b7-c9e0-4827-9811-2ad8b0e2bae9.jpg` |
| 디코딩 해상도 | 2592×1944 |
| 파일 크기 | 179,479 bytes (약 175.27 KiB) |
| SCAN 세션 ID | `mock-scan-001` |
| slot_id | `slot-R-01` |
| captured_at | `2026-12-01T15:24:08.432284+09:00` |
| image_id | `2cc3e7b7-c9e0-4827-9811-2ad8b0e2bae9` |
| 작업 JSON 상태 | `uploaded` |
| 클라이언트 ledger | 해당 ID `success` |
| Mock DB | 이미지 레코드 총 1개, 해당 ID 존재 |

Mock DB의 fingerprint가 위 네 메타데이터, MIME(image/jpeg), 실제 저장 JPG bytes로 재계산한 SHA-256과 일치했다. 따라서 해당 이미지와 메타데이터의 수신을 확인했다. Mock은 JPEG 파일 자체나 메타데이터 원문을 별도로 저장하지 않으며 image_id와 fingerprint만 보존한다. 실제 JPG 및 메타데이터 원문은 로컬 작업 폴더에 있다. 테스트 이미지 모드의 captured_at은 모의 저장 시각이며 실제 카메라 촬영 시각이 아니다.

사용자 테스트 후 `python3 -m unittest discover -s tests -v` 재실행: **22개 통과, skip 없음, 16.128초**. 테스트는 임시 Mock DB를 사용하므로 위 사용자 수신 기록을 변경하지 않았다.

Git 추적 파일과 신규 후보 15개를 검사해 이미지·DB·로그·캐시·환경변수 파일·에디터 설정이 포함되지 않음을 확인했다. 개인 키/GitHub 토큰/AWS 액세스 키 형식 패턴은 검출되지 않았다. 문서와 테스트의 키 값은 로컬 Mock용 공개 더미 값이며 실제 운영 API Key를 사용하지 않았다. 이미지, 작업 JSON, DB, .env 계열과 VS Code 설정은 기존 제외 규칙에 해당한다. 패턴 검사는 모든 형태의 비밀 정보 탐지를 보장하지 않는다.

원본 camera/ 코드는 HEAD와 동일하고 스테이징된 변경은 없다. 현재 feature/3-camera-upload에서 문서와 미추적 구현 파일만 유지하며, 실제 카메라/실제 백엔드 사용 및 커밋·push는 수행하지 않았다. API 미확정 항목과 원격 전송 기본 차단은 유지한다.

## 실제 API Key를 화면·명령 기록에 남기지 않고 입력

Bash에서 아래 명령을 사용한다. 실제 키를 Mock에 사용하지 말고, 현재 원격 차단은 유지한다. 아래는 입력 방법만 안내하며 요청을 보내지 않는다.

```bash
set +x
IFS= read -r -s -p 'API Key: ' HW_API_KEY
printf '\n'
export HW_API_KEY
# 사용을 마친 뒤:
unset HW_API_KEY
```

`set +x`로 명령 추적을 끄고 `read -s`로 화면 표시를 끈다. 키 자체를 명령에 적거나 echo/env/printenv로 출력하거나 .env·소스·스크린샷에 남기지 않는다. export된 키는 자식 프로세스에 전달되므로 해당 터미널에서 필요한 프로세스에만 사용한다.

## 최종 확정 규격 반영 검증 (2026-12-01 KST)

전체 unittest 46개 통과, skip 없음, 28.822초. 기존 40개를 갱신하고 6개 계약 테스트를 추가했다. Chromium 기본 ID·세션·전송 실패/재시도·OCR·종료, 내용/시각 변경 시 최초 정보·bytes 보존, 다른 세션/칸 409 DUPLICATE_REQUEST, 두 종료 상태 뒤 200, 클라이언트 ID 재사용 거부, 응답 유실 뒤 종료된 세션의 웹 재전송을 검증했다. 크기 경계 테스트는 20,971,520바이트 허용과 1바이트 초과 거부를 검증한다. Python 구문 및 git diff --check 통과. 원본 camera/는 HEAD와 동일하다. 실제 API Key·백엔드·카메라는 사용하지 않았고 커밋·push하지 않았다.

## 허가된 실제 백엔드 1장 테스트

담당자 허가 후 `HW_ALLOW_REMOTE=1`일 때만 `https://outspoken-giggle-alienable.ngrok-free.dev` 원본을 허용한다. 기본값은 계속 loopback 전용이며 다른 원격 주소·HTTP·포트·리다이렉트는 허용하지 않는다. 이전 절의 원격 차단 해제 옵션 없음 설명은 이 변경 이전 기록이다.

키가 이미 export된 Raspberry Pi 터미널에서 실행:

```bash
cd /home/pi/HW
set +x
export HW_BACKEND_URL=https://outspoken-giggle-alienable.ngrok-free.dev
export HW_AUTH_HEADER=X-API-Key
export HW_MAX_IMAGE_BYTES=20971520
export HW_ALLOW_REMOTE=1
python3 -m upload.live_test
unset HW_ALLOW_REMOTE
```

카메라를 열지 않는다. 기존 photo_20261117_154450_758843.jpg(1280×720, 294077바이트)를 전송한다. captured_at은 파일명의 KST 시각으로 복원한 값이며 EXIF 검증값은 아니다. 세션 ID·image_id·사진 해시·HTTP 상태·수신 정보·OCR 상태를 outputs/live-backend-test/state.json에 보존한다. API Key와 예외 원문은 기록하지 않는다. 동일 명령 재실행은 보존 상태를 사용하며 새 테스트 세션을 만들지 않는다. 생성 응답 유실로 phase=creating이면 자동 재생성하지 않고 서버 세션 목록과 대조해야 한다. 전송 응답 유실은 같은 image_id로 재시도하며 HTTP 200으로 복구될 수 있다. OCR은 최대 약 10초 관찰하며 PENDING/PROCESSING이면 완료 미확인으로 보고한다. COMPLETED는 이미지 전송 테스트 종료를 뜻하며 OCR 완료를 보장하지 않는다. 조회 실패 등으로 중단되면 상태를 보존하고 동일 명령으로 이어서 실행한다.

실행 준비 당시 Codex에서 인증정보 없이 /health HTTP 200, status=ok, database=ok, database_error=null을 확인했다. 이후 사용자가 키를 설정한 터미널에서 실행한 실제 결과는 아래에 기록한다.

## 실제 백엔드 연동 결과 (2026-12-01 KST)

사용자가 허가된 서버에서 기존 책장 JPG 1장 전송을 실행했다. 추가 서버 요청 없이 로컬 `outputs/live-backend-test/state.json`과 원본 파일의 크기·SHA-256, 응답 ID·세션·칸·해상도·촬영 시각의 일치를 검증했다.

| 항목 | 결과 |
| --- | --- |
| robot / shelf / slot | R001 / R-01 / R-01-01 |
| 세션 | SCAN-20261201074603-6130fa |
| 이미지 | IMG-0758d579d28d4c81b1f12663102fa8ce |
| 입력 | 기존 책장 JPG, 1280×720, 294,077바이트 |
| 신규 접수 | HTTP 202 |
| 서버 수신 시각 | 2026-12-01 16:46:04.498832 KST |
| 저장된 최종 OCR 상태 | PROCESSING, 완료 시각 없음 |
| 세션 종료 | COMPLETED, 2026-12-01 16:46:18.292261 KST |

**실제 백엔드의 이미지 접수·수신 정보 조회·세션 종료는 검증했다. 실제 카메라 촬영과 OCR 완료는 미검증이다.** 세션 COMPLETED는 OCR 완료를 의미하지 않는다. captured_at은 기존 파일명에서 KST로 복원한 값이며 EXIF로 검증한 시각은 아니다. 서버 원본 파일의 다운로드/해시 대조는 수행하지 않았다.

API Key·원본 사진·DB·로그·실행 결과 JSON은 Git에 포함하지 않는다. 저장된 테스트 결과만 검토했고 추가 실제 서버 요청은 하지 않았다.

최종 재검증 (2026-12-01 KST): 전체 자동 테스트 **48개 통과, skip 없음, 29.694초**. Python 구문·git diff --check 통과. 커밋 후보 13개에서 개인 키/GitHub 토큰/AWS 키 및 장문 인증값 패턴이 검출되지 않았다. 패턴 검사는 모든 비밀 형식을 보장하지 않는다. 실제 이미지·DB·로그·테스트 출력·환경 파일 제외와 원본 camera/ 무변경을 확인했다.

## PC 파일 수동 이미지 전송 (카메라 없이 사용)

카메라 촬영 모드와 수동 모드는 서버 실행 옵션으로 구분한다. `--manual`은 카메라 객체나 MJPEG 스트림을 만들지 않는다. 기존 `--test-image FILE`과 `--camera` 촬영·미리보기 동작은 유지하며, 수동 모드로 바꾸려면 서버를 종료한 후 `--manual`로 다시 실행한다. 수동 모드의 파일은 라즈베리파이 경로가 아닌 PC 브라우저의 파일 선택 창에서 고른다.

이번 검증은 로컬 Mock 전용이다. 실제 운영 키 대신 공개 더미 키를 사용한다.

터미널 1:

```bash
cd /home/pi/HW
unset HW_ALLOW_REMOTE
export HW_BACKEND_URL=http://127.0.0.1:8766
export HW_API_KEY=local-test-key
export HW_AUTH_HEADER=X-API-Key
export HW_MAX_IMAGE_BYTES=20971520
python3 -m upload.mock_server
```

터미널 2(별도 터미널에 위와 같은 Mock 환경변수 설정):

```bash
cd /home/pi/HW
unset HW_ALLOW_REMOTE
export HW_BACKEND_URL=http://127.0.0.1:8766
export HW_API_KEY=local-test-key
export HW_AUTH_HEADER=X-API-Key
export HW_MAX_IMAGE_BYTES=20971520
python3 -m upload.preview --manual --directory outputs/manual-preview
```

1. VS Code Ports로 8765를 전달한 PC 브라우저에서 웹 화면에 접속한다.
2. R001 / R-01로 세션을 시작하거나 기존 서버 세션을 불러온다.
3. PC의 JPEG/PNG를 선택하고 표시된 사진 미리보기를 확인한다. 최대 20,971,520바이트이며 브라우저 검증 외에 서버가 시그니처·MIME·디코딩을 다시 검증한다. 파일명은 저장 경로로 사용하지 않는다.
4. 사진을 실제 촬영한 시각을 시간대 포함 ISO 8601로 입력한다(예: `2026-12-01T16:00:00+09:00`). EXIF 자동 추출은 제공하지 않으며 파일 수정 시각을 촬영 시각으로 사용하지 않는다.
5. R-01-01을 확인하고 **선택 사진 전송**을 누른다. 원본 JPEG/PNG bytes를 로컬에 보존하고 기존 클라이언트로 전송한다. API Key는 서버 환경변수에서만 읽으며 브라우저 요청에 넣지 않는다.
6. 전송 실패 시 **같은 사진 전송 재시도** 또는 **보존된 사진 재시도**를 사용한다. 파일을 다시 선택하거나 재촬영하지 않고 기존 ID·파일·시각·세션·칸을 유지한다. 같은 ID의 파일·시각·세션·칸 변경은 거부한다. 응답 유실 시에도 먼저 보존된 작업을 확인한다.
7. 이미지·OCR 상태를 조회한 뒤 기존 세션 종료 기능을 사용한다. 접수 성공은 OCR 완료와 다르다. 저장된 실패 작업이 있으면 먼저 해결한다.

선택 사진을 다시 보내려면 먼저 기존 작업 상태를 확인한다. 새 전송은 새 image_id를 발급하므로 **새 촬영 준비**를 누르면 별도 작업이 된다. 브라우저 선택 사진 미리보기는 PC의 object URL을 사용한다. 원본 파일·작업 JSON·DB는 outputs/manual-preview 안에 보존하고 Git에서 제외한다.
                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               