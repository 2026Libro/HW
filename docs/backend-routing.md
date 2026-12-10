# Backend 경로 및 최신 촬영 코드 실행 검증 (Issue #6)

## 운영 장애 재점검 (2026-12-11 KST, 오프라인 실행 개선 전)

이 절은 수정 전 진단 기록이다. 이후 오프라인 실행 개선 및 최신 검증 범위는 [offline-camera.md](offline-camera.md)를 참조한다.

현재 웹 화면 미실행의 직접 원인은 승인된 ngrok 엔드포인트의 오프라인 상태다. 복구 완료가 아니며, 운영 백엔드 복구 후 Windows 실제 실행 검증이 필요하다.

### 실행 설정과 실패 경로

- 저장소의 `tools/windows/Install-LIBRO.ps1`은 `%LOCALAPPDATA%\LIBROCamera`에 설치하고 Backend 바로가기에 `-Action Start -Mode backend`를 지정한다. 기본 `RemoteRoot=/home/pi/HW`, `LocalPort=8767`이다. Windows 실제 `.lnk`와 `config.json`에는 이 환경에서 접근할 수 없어 설치본 값은 미검증이다.
- Windows `LIBRO-Camera.ps1`은 `config.json`의 SSH 호스트와 RemoteRoot를 읽고 `python3 <RemoteRoot>/tools/camera_launcher.py start --mode backend --detach --key-stdin`을 호출한다. 키는 stdin으로 전달한다.
- 실제 `/home/pi/HW`와 저장소의 backend 모드는 모두 `upload/client.py`의 `APPROVED_ORIGIN=https://outspoken-giggle-alienable.ngrok-free.dev`를 사용한다. launcher가 프로세스의 `HW_BACKEND_URL`을 이 값으로 설정하므로 Windows config에는 백엔드 origin 설정이 없다.
- startup 검사는 `GET /health`, 인증 헤더는 `X-API-Key`다. 검사 실패 시 launcher는 exit 1로 종료하며 `upload.preview`를 시작하지 않는다. 따라서 Pi 8765가 열리지 않고 Windows 제어 호출은 `CONTROL_FAILED` 후 `RECONNECT_PENDING`으로 재시도한다. 이후 단계의 터널과 브라우저 실행에도 도달하지 못한다. Windows 8767은 터널의 로컬 포트이므로 Pi에서 해당 포트가 비어 있는 것 자체는 오류가 아니다.

### 실측 및 원인 구분

API 키 없이 승인된 origin에 읽기 전용 요청을 보내 다음을 확인했다. 리디렉션 대체 주소나 다른 서버는 사용하지 않았다.

| 경로 | HTTP | Content-Type | ngrok-error-code |
| --- | --- | --- | --- |
| `/health` | 404 | text/plain | ERR_NGROK_3200 |
| `/openapi.json` | 404 | text/plain | ERR_NGROK_3200 |
| `/` | 404 | text/plain | ERR_NGROK_3200 |

[ngrok 공식 설명](https://ngrok.com/docs/errors/err_ngrok_3200)에 따르면 이 코드는 엔드포인트 오프라인을 뜻한다. 이번 응답은 백엔드 애플리케이션의 health 경로 404가 아니라 ngrok 계층에서 생성된 오류다. ngrok agent 종료/연결 해제, 엔드포인트 변경 또는 비활성화 중 어떤 운영 사건이 있었는지는 백엔드 담당자와 ngrok 대시보드 확인이 필요하다. 주소의 **만료 자체를 입증한 것은 아니다**.

현재 API 명세를 다운로드할 수 없으므로 health 경로 변경 여부는 확인 불가다. 실제 키로 인증한 요청도 하지 않았으므로 키 유효성을 판단하지 않는다. 다만 관측한 404를 API 키 재입력으로 해결할 근거는 없다.

호스트 권한의 loopback 연결 확인에서 Pi 8765와 8767 모두 connection refused였다. 기존 `/home/pi/HW/outputs/launcher` 로그는 원문을 출력하지 않고 고정 진단 토큰만 집계했다. `server.log`의 `HEALTH_FAILED http=404`와 `bootstrap.log`의 `Health failed (HTTP 404)`가 각각 38회 확인됐다. 이는 보존된 로그 내 횟수이며 이번 작업 중 실행 시도 횟수가 아니다.

### 전원과 배포 상태

`vcgencmd get_throttled` 실측은 `0x50000`이다. 비트 16(과거 저전압), 18(과거 스로틀링)이 설정됐고 현재 상태 비트 0/2는 꺼져 있다. [Raspberry Pi 공식 비트 정의](https://www.raspberrypi.com/documentation/computers/os.html#get_throttled) 기준이며 현재 부하에서 전원 안정성 전체를 검증한 것은 아니다. 전원 어댑터·케이블·USB 주변기기 부하를 현장에서 확인하고 실제 촬영 전후 값을 비교해야 한다. 기록 초기화를 위한 재부팅이나 촬영은 수행하지 않았다. 원격 ngrok의 404는 이 전원 이력과 별도로 처리한다.

실제 `/home/pi/HW`의 launcher, client, Windows 스크립트는 작업 저장소와 내용이 다르고 배포 트리에는 기존 미커밋 변경이 있다. backend origin과 health 경로는 같지만 전체 배포본이 최신이라고 판단할 수 없다. 기존 작업 보존을 위해 덮어쓰지 않았다.

### 백엔드 담당자 조치와 복구 확인 순서

1. 승인된 도메인의 ngrok endpoint/agent 상태, 백엔드 프로세스와 upstream 포트를 확인하고 기존 도메인을 복구한다. 도메인이 바뀌었다면 새 공식 origin과 변경 이유를 확인받은 후 허용 목록 변경을 검토한다.
2. 운영 `GET /health`의 경로, 기대 JSON, 인증 필요 여부와 `X-API-Key` 명세를 확인한다. 현재 오류만으로 경로·인증 설정을 바꾸지 않는다.
3. endpoint 복구 후 `/health`와 `/openapi.json`을 재확인한다. 키가 필요한 검증은 숨김 입력으로 하고 값은 로그·명령 인자·저장소에 남기지 않는다.
4. Windows의 실제 config와 바로가기 대상이 위 설정인지 확인한 뒤 기존 Backend 아이콘으로 실행한다. launcher의 `ready=true`, Pi 8765, Windows 터널 8767 및 `http://127.0.0.1:8767/` 실제 표시를 순서대로 확인한다.
5. 실제 카메라·AI 분석·재촬영 피드백·사진 비교까지의 운영 검증은 백엔드 복구 후 별도로 수행한다. 단순 health 성공을 전체 기능 성공으로 기록하지 않는다.

이번 작업은 진단 문서만 변경한다. 서버 주소, health 검사, 실행 코드, UI, 사진, DB, 세션 기록과 키 저장 설정은 변경하지 않았다. 운영 백엔드가 오프라인이어서 실제 웹 화면 실행까지의 복구 검증은 진행할 수 없었다.

작업일: 2026-12-07 KST. Issue: https://github.com/2026Libro/HW/issues/6 . 작업 브랜치: `fix/6-backend-launch`. 기존 #3/#5 및 미커밋 변경을 포함해 보존한다. 최신 origin/develop은 `70eef1219a8b419d2e3e08aae937eb97f6424d0f`로 변경이 없었고, main/develop에 직접 push하지 않았다.

## 전송 경로

```text
실제 카메라 (MJPG 2592×1944)
  → 기존 HW Jobs (품질 평가·프레임 선택·원본 저장)
  → 기존 Client.upload
  → BE: POST /scan-sessions/{session_id}/images (Raw JPEG/PNG)
  → BE의 비동기 AI 요청 (서버 AI_OCR_URL 설정 시)
  → AI 결과가 BE에 저장
  → HW 화면/별도 FE: BE의 GET /scan-images/{image_id}/analysis 등으로 조회
```

- **Backend 바로가기:** `-Action Start -Mode backend` → `$RemoteRoot/tools/camera_launcher.py start --mode backend --detach --key-stdin` → `upload.preview --camera` → `APPROVED_ORIGIN` 직접 전송.
- **Stop 바로가기:** 기존 소유 프로세스·시작 시각 확인, 재연결 관리자 중지, 관리 SSH 터널 종료, Pi 서버 SIGTERM 절차를 그대로 사용한다. 스캔 세션을 COMPLETED로 만들거나 사진/DB를 지우지 않는다.
- Windows의 기본 RemoteRoot는 `/home/pi/HW`, 브라우저 포트는 8767, Pi는 8765다. 기존 설치의 실제 RemoteRoot 값은 Windows config.json이 결정한다. 실제 PC의 config/바로가기에는 이 작업 환경에서 접근하지 못했다.

## 확인한 차이와 최소 수정

하드웨어는 백엔드에만 사진을 전송한다. 모든 허용된 백엔드 주소(로컬 포함)에서 같은 Review 분석/재촬영 조회기를 기본 활성화하고 `HW_AI_ANALYSIS=0`일 때만 비활성화한다. 원격 주소 허용 정책은 `APPROVED_ORIGIN`과 `HW_ALLOW_REMOTE=1`을 유지하므로 배포 ngrok 주소 변경 시 승인 주소도 갱신한다. 분석 기능 활성화는 이 주소와의 문자열 비교에 의존하지 않는다.

세션 연결 확인과 분석 조회의 요청 제한 시간은 20초다. 연결 확인은 주기적으로 다시 시도하고 분석 조회는 최대 30초 간격으로 재시도한다. 3회 연속 실패 후에만 연결 실패 상태를 표시하며 성공하면 실패 횟수를 초기화한다. 브라우저 연결 확인 제한 시간은 30초이며 브라우저 요청 실패도 3회까지 확인한다. 백엔드 촬영 종료는 OCR 완료와 분리하며 미접수 사진이 있는 경우만 COMPLETED를 막는다. 세션 생성/종료는 중복 처리를 피하기 위해 자동 재전송하지 않는다.

현재 BE는 `analysis_started_at`, `ocr_completed_at`, `analysis_elapsed_seconds`를 명시한다. 이 값이 실제 응답에 있을 때만 분석 경과와 완료 후 관측 지연을 기록한다. 필드 누락/잘못된 값은 기존처럼 미측정으로 둔다. 분석 경과는 BE→AI 요청부터 BE 결과 저장까지의 시간이며 순수 모델 추론 시간과 동일하지 않다. 두 서버 시각으로 계산한 관측 지연은 시계 동기화에 의존한다. 음수 지연은 임의로 0으로 바꾸지 않고 경고를 기록한다.

`tools/camera_launcher.py status`에는 실행 루트, 모드, 대상 origin, 데이터 경로, 실행 시작 당시 소스 해시와 현재 소스 해시 일치 여부(`source_current`)를 추가했다. 비밀 키와 환경변수 값은 저장하지 않는다. 소스 해시는 Python/HTML/JS 코드만 포함한다. 기존 Windows 스크립트는 추가 필드를 무시하므로 기존 동작과 호환된다.

새 `restart --mode backend --detach` 명령은 새 키 입력 검증을 먼저 하고, 기존 안전한 Stop이 성공한 뒤 기존 detached_start를 재사용한다. 키 누락/잘못된 형식 또는 종료 대기 상태면 기존 서버를 강제 종료하거나 두 번째 카메라 소유자를 만들지 않는다. 이 명령은 항상 독립 실행 서버로 시작하며 `--detach`는 명시적으로 적어 사용할 수 있다. 입력 형식 검증이 백엔드 인증 성공을 보장하지는 않는다.

## 실행과 재시작

Windows에서는 기존 Backend 바로가기를 사용한다. 이미 실행 중인 서버가 있으면 기존 Stop으로 종료한 뒤 Backend를 실행한다. Windows 설치기를 다시 실행하면 Backend / Stop 바로가기만 생성하고 이전 AI 바로가기를 제거한다. 단, 실제 설치의 RemoteRoot가 `/home/pi/HW`인지 확인해야 한다.

Pi 터미널에서는 다음을 사용한다. 키는 숨김 입력 또는 기존 메모리 환경변수만 사용하고 명령에 값으로 적지 않는다.

```bash
python3 /home/pi/HW/tools/camera_launcher.py status
python3 /home/pi/HW/tools/camera_launcher.py restart --mode backend --detach
python3 /home/pi/HW/tools/camera_launcher.py stop
```

`ready=true`, `mode=backend`, `root=/home/pi/HW`, `backend_origin=APPROVED_ORIGIN`, `source_current=true`로 최신 코드 실행을 확인한다. `ready`는 로컬 웹 서버 준비 상태이며 백엔드 업로드 인증이나 OCR 성공을 뜻하지 않는다. 저장된 백엔드 세션·칸과 전송 이력을 계속 사용한다.

## 검증 근거

원자료와 로그는 `/home/pi/2026Libro/hw-quality-work/outputs/backend-routing-validation/`에 보존한다. 실제 사진·DB·응답은 Git에 추가하지 않는다.

- 작업 시작 시 호스트의 관리 서버는 실행 중이지 않았고 8765 포트도 비어 있었다. 예전 `outputs/launcher/state.json`의 PID는 살아 있는 관리 서버로 인정되지 않았다.
- sandbox에서는 카메라/프로세스가 보이지 않았지만 호스트 권한으로 `/dev/video0`을 확인했다. 앞선 보고서의 장치 미검증은 제한된 실행 환경 기준이며 실제 장치 부재를 의미하지 않는다.
- 실제 BE `/health`: HTTP 200, status/database `ok`. `/openapi.json`: HTTP 200.
- 기존 문서의 이미지 `IMG-0758d579d28d4c81b1f12663102fa8ce`를 새 업로드 없이 GET 조회: HTTP 200, OCR DONE. 해당 오래된 응답의 상세 result/rescan 및 분석 시작 시각은 없었다. 이를 새로운 촬영의 OCR/도서 인식 성공으로 주장하지 않는다.
- 기존 **103개 자동 테스트 재실행: 모두 통과, 104.385초, skip 없음**.
- 종료 정책 보존까지 포함한 최종 전체 **114개 테스트 통과, 106.537초, skip 없음** (기존 103개 + 신규 11개). Python compileall과 변경 파일 공백 검사도 통과했다.
- 신규 Backend/재시작 테스트는 Mock에서 업로드→기존 분석/재촬영 GET→완료 후 polling 중단→세션 종료, Backend 전용 origin, 해시 추적, 키 누락 시 무중지, 종료 대기 시 무중복 실행, 실제 별도 프로세스의 재시작·Stop과 키 로그 미노출을 확인한다.

실제 카메라와 로컬 Mock 전송 결과(각 1회 측정, 실제 BE/AI 전송 아님):

| 방식 | 실제 해상도 | 후보 수 | 촬영·원본 저장 시간 | Mock 전송 경과 | 결과 |
|---|---|---:|---:|---:|---|
| 기존 단일 | 2592×1944 | 1 | 0.119828초 | 0.076017초 | HTTP 202, 원본 SHA-256 일치 |
| 최적 3장 | 2592×1944 | 3 | 0.433316초 | 0.050376초 | HTTP 202, 서로 다른 후보 |
| 최적 5장 | 2592×1944 | 5 | 0.701814초 | 0.047266초 | HTTP 202, 서로 다른 후보 |

연속 스트림 10프레임을 받았고 촬영 도중 스트림 번호 갱신을 확인했다. 세 촬영 모두 품질 판정은 부적합이었다(평균 밝기 약 2.5/255). 검사 기록 모드로 **로컬 Mock에만** 전송했다. 실제 백엔드에는 이 어두운 사진을 전송하지 않았다. 세 표본은 책등/OCR 성능 비교 자료로 적합하지 않다. 전원 기록은 전후 `throttled=0x50000`으로 같았다. 촬영 환경의 조명/렌즈 가림 확인과 키 제공이 있어야 새 실제 BE→AI 검증을 진행할 수 있다.

재현 가능한 독립 카메라 검증 도구:

```bash
python3 tools/verify_camera_quality.py --camera --output outputs/camera-quality-new-run
```

기존 launcher의 장치 소유 잠금을 공유하고, 장치가 점유되어 있으면 다른 프로세스를 종료하지 않고 거부한다. 새 전용 출력 디렉터리와 Mock 세션만 사용한다.

실제 Windows 바탕화면 실행, Windows DPAPI/SSH 터널, 새 실제 BE 업로드, 새 사진 AI 완료 및 별도 FE 반영은 별도 현장 확인 대상이다. 단순 health 200이나 Mock 성공을 이 항목들의 성공으로 간주하지 않는다.

## AI 직접 연결 제거 후 검증 (2026-12-07)

- 전체 자동 테스트 119개 통과(129.850초, skip 없음). Chromium에서 백엔드 세션 시작, 촬영·전송, 분석 결과 표시, 부분 재촬영, 세션 종료 흐름을 확인했다. 분석 응답은 로컬 Mock 데이터다.
- 20초 요청 제한, 3회 연속 실패 후 연결 실패 표시, 성공 시 실패 횟수 초기화, 진행 중인 health 요청 때문에 기존 연결 상태가 사라지지 않는 동작을 검증했다. 로컬 백엔드의 분석 기본 활성화와 명시적 해제도 확인했다.
- 실제 USB 카메라: 2592×1944 사진 3장 모두 로컬 Mock 백엔드 HTTP 202, 저장/전송 원본 바이트 일치, 스트림 14프레임, 세션 COMPLETED. 전원 상태는 전후 `throttled=0x0`. 결과는 `outputs/backend-only-camera-check/report.json`에 보존하고 사진·DB·출력은 Git에서 제외한다.
- 운영 백엔드 API 키가 실행 환경에 없어 새 실제 백엔드 세션/업로드/AI 분석/부분 재촬영/종료는 미검증이다. Windows PowerShell 실행 환경도 없어 Windows 설치/바로가기는 현장 검증이 필요하다.
- Python compileall, `git diff --check` 통과. 기존 원격 주소 허용 정책과 백엔드의 비동기 분석/촬영 종료 정책은 유지한다.

## 관리자 화면 브랜치 반영 (PR #10)

`feature/9-hw-admin-ui`에도 백엔드 전용 변경을 반영했다. `/admin`의 세션 상태 조회는 30초까지 기다리고, 중복 조회를 막으며, 3회 연속 실패 후에만 연결 불가로 표시한다. 성공 시 실패 횟수를 초기화한다. 관리자 화면의 백엔드 조회는 기존 허용 목록 프록시를 사용하고 브라우저의 ngrok 우회 헤더는 제거했다.

관리자 화면과 허용된 백엔드 프록시, 허용 목록 밖 경로 거부, Chromium의 실패 횟수·복구·중복 요청 방지를 자동 테스트로 확인했다. 실제 카메라를 이용한 `/admin`의 분석 결과→부분 재촬영 전체 흐름과 새 운영 백엔드 업로드는 이번 작업에서 검증하지 않았다.

PR 브랜치 전체 회귀 테스트 121개 통과(132.329초, skip 없음). Python compileall과 `git diff --check`도 통과했다.
