"""Camera preview integration; defaults to camera-free test mode."""
import argparse
import hashlib
import re
from urllib.parse import parse_qs, urlsplit
import numpy as np
from datetime import datetime
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
from threading import Lock, Thread
import time

import cv2
from camera import camera_preview as original
from .camera_stream import CameraPreview
from .capture_quality import capture as quality_capture
from .quality import QualityConfig
from .ai_review import Review
from .client import Client, UploadError, IMAGE, SLOT, validate, new_image_id, MAX_BYTES, timestamp

PAGE = Path(__file__).with_name('preview.html').read_text()
ADMIN_PAGE = Path(__file__).with_name('admin.html')
# 관리자 화면이 읽는 백엔드 GET 경로 (읽기 전용)
ADMIN_API_PATHS = (
    r'/health', r'/tasks', r'/tasks/TASK-[A-Za-z0-9_-]+', r'/verifications',
    r'/scan-sessions/[A-Za-z0-9_-]+/images', r'/scan-sessions/[A-Za-z0-9_-]+/rescan-requests',
    r'/scan-sessions/[A-Za-z0-9_-]+/slots/[A-Z]-[0-9]{2}-[0-9]{2}/merge-results', r'/merge-results/[A-Za-z0-9_-]+',
    r'/scan-images/IMG-[A-Za-z0-9_-]+/analysis', r'/scan-images/IMG-[A-Za-z0-9_-]+/file',
)


def upload_failure(error):
    status = getattr(error, 'http_status', None)
    hints = {401: 'API 키 인증 실패: 백엔드 API 키를 다시 입력하세요.',
             403: '접근 거부: 로봇 ID와 API 키의 권한을 확인하세요.',
             404: '세션 또는 API 경로가 없습니다. 백엔드 서버 재시작 여부와 세션 ID를 확인하세요.',
             409: '세션 종료 또는 이미지 ID 충돌입니다. 같은 사진을 보존하고 서버 담당자에게 확인하세요.',
             413: '서버가 이미지 크기를 거부했습니다. 제한은 최대 20 MiB입니다.',
             415: '서버가 JPEG/PNG Content-Type을 거부했습니다.',
             422: '서버가 세션·칸 ID·촬영 시각 또는 요청 형식을 거부했습니다.',
             429: '서버 요청 제한입니다. 잠시 후 같은 사진으로 재시도하세요.'}
    if isinstance(error, UploadError):
        hint = hints.get(status, '서버 응답이 유실되었거나 접수 응답 검증에 실패했습니다. 같은 사진·ID로 재시도하세요.')
        if status in (200, 202):
            hint = 'HTTP 응답은 받았지만 이미지 ID·세션·칸·OCR 상태 형식이 맞지 않아 접수 성공을 확정하지 않았습니다.'
        elif status and status >= 500:
            hint = '백엔드 서버 내부 오류입니다. 서버 상태를 확인하고 같은 사진으로 재시도하세요.'
        return dict(code='UPLOAD_NOT_CONFIRMED', message=hint, http_status=status,
                    attempts=error.attempts, detail=error.detail or str(error))
    if isinstance(error, ValueError):
        return dict(code='LOCAL_VALIDATION',message='로컬 이미지 형식·크기·ID·시각을 확인하세요. 사진은 보존했습니다.', http_status=None)
    return dict(code='LOCAL_IO',message='로컬 파일 또는 ledger 읽기·쓰기 실패입니다. 디스크 공간과 권한을 확인하세요.', http_status=None)


class SessionConnection:
    """Read-only, bounded health probe; never locks capture or creates a session."""
    def __init__(self, client):
        self.probe = Client(client.origin.geturl(), client.key, client.ledger, timeout=20, retries=0, allow_remote=True)
        self.lock = Lock()
        self.failures = 0
        self.checked = 0
        self.result = dict(available=False, http_status=None, state="checking")

    def check(self):
        now = time.monotonic()
        if now - self.checked < 10:
            return dict(self.result)
        if not self.lock.acquire(blocking=False):
            return dict(self.result)
        try:
            try:
                status, _, _ = self.probe._request('GET', '/health')
                self.failures = 0
                self.result = dict(available=True, http_status=status, state="online")
            except (UploadError, OSError) as error:
                self.failures += 1
                if self.failures >= 3:
                    self.result = dict(available=False, http_status=getattr(error, 'http_status', None), state='offline')
                else:
                    self.result = dict(self.result, state='checking', http_status=getattr(error, 'http_status', None))
            self.checked = time.monotonic()
            return dict(self.result)
        finally:
            self.lock.release()


class Jobs:
    def __init__(self, preview, client, directory):
        self.preview, self.client = preview, client
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.review = None
        self.quality_config = QualityConfig.load(os.environ.get("HW_QUALITY_CONFIG"))
        self.session_file = self.directory / 'sessions' / 'state.json'
        self.session_file.parent.mkdir(exist_ok=True)
        self.session = json.loads(self.session_file.read_text()) if self.session_file.exists() else dict(session=None, uncertain=False)

    def records(self):
        records = []
        for path in sorted(self.directory.glob('*.json')):
            record = json.loads(path.read_text())
            image = (self.directory / record.get('file', '')).resolve()
            record['local_file_exists'] = image.parent == self.directory.resolve() and image.is_file() and image.stat().st_size > 0
            records.append(record)
        return records

    def persist(self, job):
        path = self.directory / (job['image_id'] + '.json')
        temp = path.with_suffix('.tmp')
        with temp.open('w') as f:
            json.dump(job, f)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(path)

    def save_session(self):
        temp = self.session_file.with_suffix('.tmp')
        with temp.open('w') as f:
            json.dump(self.session, f)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(self.session_file)

    def session_action(self, action, data):
        if not self.lock.acquire(blocking=False):
            raise Busy()
        try:
            current = self.session.get('session')
            if action == 'start':
                validate(r'R\d{3,}', data.get('robot_id'))
                validate(r'[A-Z]-\d{2}', data.get('shelf_id'))
                if self.session.get('uncertain') or (current and current['status'] == 'IN_PROGRESS'):
                    raise ValueError('Reconcile or finish current session first')
                # Persist uncertainty BEFORE a non-idempotent request.
                self.session = dict(session=current, uncertain=True, robot_id=data['robot_id'], shelf_id=data['shelf_id'])
                self.save_session()
                try:
                    created = self.client.create_session(data['robot_id'], data['shelf_id'])
                except UploadError as error:
                    if error.http_status in (400,401,403,404,413,415,422):
                        self.session = dict(session=current, uncertain=False)
                        self.save_session()
                    raise
                self.session = dict(session=created, uncertain=False)
                self.save_session()
            elif action == 'resume':
                found = self.client.get_session(data['session_id'])
                if found.get('robot_id') != data.get('robot_id') or found.get('shelf_id') != data.get('shelf_id'):
                    raise ValueError('Session belongs to different robot or shelf')
                self.session = dict(session=found, uncertain=False)
                self.save_session()
            elif action == 'finish':
                if not current or self.session.get('uncertain'):
                    raise ValueError('No confirmed session')
                desired = data.get('status')
                if desired not in ('COMPLETED','INCOMPLETE'):
                    raise ValueError('Invalid finish status')
                if desired == 'COMPLETED' and any(j.get('scan_session_id') == current['id'] and j['state'] in ('pending','failed') for j in self.records()):
                    raise ValueError('Retry pending images before COMPLETED')
                if desired == 'COMPLETED' and current['status'] == 'IN_PROGRESS' and self.review is not None:
                    self.review.guard_finish(current['id'])
                latest = self.client.get_session(current['id'])
                if latest['status'] != desired:
                    if latest['status'] != 'IN_PROGRESS':
                        raise ValueError('Session already ended differently')
                    # Reconcile on next status request if response is lost; do not auto-retry.
                    latest = self.client.finish_session(current['id'], desired)
                    self.session.pop('finish_uncertain', None)
                self.session['session'] = latest
                self.save_session()
            elif action != 'status':
                raise ValueError('Invalid session action')
            current = self.session.get('session')
            result = dict(self.session)
            if current:
                result['session'] = self.client.get_session(current['id'])
                self.session['session'] = result['session']
                self.save_session()
                result['images'] = self.client.list_images(current['id'])
            else:
                result['images'] = []
            if self.session.get('uncertain') and self.session.get('shelf_id'):
                result['candidates'] = self.client.list_sessions(self.session['shelf_id'])['items']
            return result
        finally:
            self.lock.release()

    def execute(self, data, save_only=False, manual=None, rescan=None, stored_only=False):
        if not self.lock.acquire(blocking=False):
            raise Busy()
        started = time.monotonic()
        stage = 'validation'
        try:
            image_id = validate(IMAGE, data['image_id']) if data.get('image_id') else new_image_id() if save_only else validate(IMAGE, data.get('image_id'))
            path = self.directory / (image_id + '.json')
            if path.exists():
                job = json.loads(path.read_text())
                if stored_only and job['state'] == 'saved':
                    # Bind only on an explicit send action, before the first network POST.
                    current = self.session.get('session')
                    slot = validate(SLOT, data.get('slot_id'))
                    if (not current or self.session.get('uncertain') or self.session.get('finish_uncertain')
                            or current['status'] != 'IN_PROGRESS' or data.get('scan_session_id') != current['id']
                            or not slot.startswith(current['shelf_id'] + '-')):
                        raise ValueError('Start or resume matching session first')
                    latest = self.client.get_session(current['id'])
                    if latest['status'] != 'IN_PROGRESS':
                        raise ValueError('Session has ended')
                    job.update(scan_session_id=current['id'], slot_id=slot, state='pending')
                    self.persist(job)
                for field in ('scan_session_id', 'slot_id'):
                    if field in data and data[field] != job.get(field):
                        raise ValueError('image_id already bound to different metadata')
                if manual is not None and (job.get('sha256') != hashlib.sha256(manual).hexdigest() or data.get('captured_at') != job['captured_at']):
                    raise ValueError('image_id already bound to different content or time')
                if rescan and (job.get('review_link',{}).get('source_image_id'),job.get('review_link',{}).get('request_id')) != rescan:
                    raise ValueError('Recapture identity mismatch')
                if job['state'] == 'uploaded' and job.get('http_status') in (200, 202):
                    self.client._image(job.get('backend_image'), job['image_id'], job['scan_session_id'], job['slot_id'])
                    return job
                # Persisted metadata always wins on retries: never recapture.
            else:
                if stored_only:
                    raise ValueError('Stored image required; never recapture on retry')
                if not save_only:
                    validate(SLOT, data.get('slot_id'))
                    current = self.session.get('session')
                    if (not current or self.session.get('uncertain') or current['status'] != 'IN_PROGRESS'
                            or data.get('scan_session_id') != current['id'] or not data['slot_id'].startswith(current['shelf_id']+'-')):
                        raise ValueError('Start or resume matching session first')
                    if any(j.get('scan_session_id') == current['id'] and j['state'] in ('pending','failed') for j in self.records()):
                        raise ValueError('Resolve earlier pending images before new capture')
                    for key in ('scan_session_id', 'slot_id'):
                        if not isinstance(data.get(key), str) or not data[key].strip() or len(data[key]) > 256:
                            raise ValueError('Enter session and slot IDs')
                review_link = None
                if rescan:
                    if self.review is None or not self.review.enabled or manual is not None:
                        raise ValueError('Actual AI recapture unavailable')
                    review_link = self.review.capture_link(self.records(), data, *rescan)
                quality_parent = None
                if data.get('quality_retry_of'):
                    parent_id = validate(IMAGE, data['quality_retry_of'])
                    parent_path = self.directory / (parent_id+'.json')
                    quality_parent = json.loads(parent_path.read_text())
                    if quality_parent.get('state') != 'quality_blocked' or any(quality_parent.get(k)!=data.get(k) for k in ('scan_session_id','slot_id')):
                        raise ValueError('Quality retake context mismatch')
                measurement = None
                if manual is not None:
                    timestamp(data.get('captured_at'))
                    if not 0 < len(manual) <= MAX_BYTES:
                        raise ValueError('Invalid image size')
                    if manual.startswith(b'\xff\xd8\xff') and manual.endswith(b'\xff\xd9'):
                        extension = '.jpg'
                    elif manual.startswith(b'\x89PNG\r\n\x1a\n') and manual.endswith(b'IEND\xaeB`\x82'):
                        extension = '.png'
                    else:
                        raise ValueError('Expected JPEG or PNG')
                    frame = cv2.imdecode(np.frombuffer(manual, np.uint8), cv2.IMREAD_COLOR)
                    if frame is None:
                        raise ValueError('Image decode failed')
                    captured_at = data['captured_at']
                    content = manual
                else:
                    if self.preview is None:
                        raise ValueError('Camera capture unavailable in manual mode')
                    stage = 'capture'
                    frame, measurement = quality_capture(
                        self.preview, data.get('capture_mode', 'single'),
                        data.get('quality_policy', 'observe'), self.quality_config,
                        count=data.get('frame_count', 3))
                    captured_at = measurement['captured_at']
                    extension = '.jpg'
                    ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
                    if not ok:
                        raise RuntimeError('JPEG encoding failed')
                    content = jpeg.tobytes()
                stage = 'save'
                filename = 'upload_' + image_id + extension
                with (self.directory / filename).open('xb') as f:
                    f.write(content)
                    f.flush()
                    os.fsync(f.fileno())
                job = dict(image_id=image_id, file=filename, captured_at=captured_at,
                           scan_session_id=None if save_only else data.get('scan_session_id'), slot_id=None if save_only else data.get('slot_id'),
                           source='manual' if manual is not None else 'camera',
                           sha256=hashlib.sha256(content).hexdigest(),
                           width=frame.shape[1], height=frame.shape[0], state='saved' if save_only else 'pending',
                           capture_ok=True, saved_ok=True, saved_at=datetime.now().astimezone().isoformat(),
                           events=[], failure_count=0)
                if measurement is not None:
                    job['measurement'] = measurement
                    job['measurement']['capture_seconds'] = time.monotonic()-started
                    job['measurement']['recapture_count'] = (quality_parent.get('measurement',{}).get('recapture_count',0)+1) if quality_parent else (review_link or {}).get('capture_round', 1)-1
                    if quality_parent:
                        job['quality_retry_of'] = quality_parent['image_id']
                if review_link is not None:
                    job['review_link'] = review_link
                self.persist(job)
            if save_only:
                return job
            if not job.get('scan_session_id') or not job.get('slot_id'):
                raise ValueError('Use explicit send-saved with a confirmed session and slot')
            measurement = job.get('measurement') or {}
            if measurement.get('policy') == 'enforce' and (measurement.get('quality') or {}).get('passed') is not True:
                if data.get('quality_override') is not True:
                    job.update(state='quality_blocked', transfer_state='not_sent',
                               quality_message='품질 부적합 또는 선명도 기준 미교정 · 원본 보존 · 재촬영하거나 수동 전송하세요.')
                    self.persist(job)
                    return job
                job['quality_override'] = True
            stage = 'transfer'
            job['transfer_state'] = 'uploading'
            job['last_attempt_at'] = datetime.now().astimezone().isoformat()
            job.pop('error', None)
            self.persist(job)
            transfer_started = time.monotonic()
            try:
                receipt = self.client.upload(self.directory / job['file'], job['scan_session_id'],
                                   job['slot_id'], job['captured_at'], job['image_id'])
                code = receipt.get('http_status')
                if code not in (200, 202):
                    raise UploadError('No verified HTTP 200/202 receipt', code)
                try:
                    self.client._image(receipt.get('image'), job['image_id'], job['scan_session_id'], job['slot_id'])
                except UploadError:
                    raise UploadError('Invalid image acknowledgement; HTTP receipt not verified', code) from None
                job['state'] = 'uploaded'
                job['backend_image'] = receipt.get('image')
                job['http_status'] = code
                job['transferred_at'] = receipt.get('accepted_at') or datetime.now().astimezone().isoformat()
                job['acknowledgement_source'] = receipt.get('acknowledgement_source', 'network')
                job['attempts'] = receipt.get('attempts')
                job['transfer_state'] = 'accepted'
                job.setdefault('events', []).append(dict(at=job['transferred_at'], outcome='accepted', http_status=code,
                                                          source=job['acknowledgement_source']))
            except (UploadError, ValueError, OSError, sqlite3.Error) as error:
                job['state'] = 'failed'
                job['transfer_state'] = 'failed'
                job['http_status'] = getattr(error, 'http_status', None)
                job['error'] = upload_failure(error)
                job['failure_count'] = job.get('failure_count', 0) + 1
                job.setdefault('events', []).append(dict(at=datetime.now().astimezone().isoformat(),
                                                        outcome='failed', http_status=job['http_status'], error=job['error']))
            elapsed = time.monotonic()-transfer_started
            job.setdefault('measurement', {}).setdefault('transfer_attempts', []).append(dict(
                seconds=elapsed, success=job['state']=='uploaded', http_status=job.get('http_status'),
                source=job.get('acknowledgement_source') if job['state']=='uploaded' else 'network'))
            job['measurement']['transfer_seconds'] = elapsed
            self.persist(job)
            return job
        except (RuntimeError, OSError, ValueError, cv2.error) as error:
            # Append-only failed capture evidence, separate from job glob and sessions.
            folder = self.directory / 'measurements'
            folder.mkdir(exist_ok=True)
            with (folder / 'failures.jsonl').open('a') as handle:
                handle.write(json.dumps(dict(at=datetime.now().astimezone().isoformat(),
                    image_id=data.get('image_id'), mode=data.get('capture_mode','single'),
                    stage=stage, capture_success=False if stage=='capture' else True if stage in ('save','transfer') else None, elapsed_seconds=time.monotonic()-started,
                    failure_type=type(error).__name__))+'\n')
            raise
        finally:
            self.lock.release()


class Busy(Exception):
    pass


class Handler(original.CameraHandler):
    def log_message(self, *args):
        pass

    def send_bytes(self, status, content_type, body):
        try:
            super().send_bytes(status, content_type, body)
        except (ConnectionError, TimeoutError):
            # Browser refresh or SSH tunnel reconnect must never affect the camera.
            pass

    def stream(self, preview):
        self.connection.settimeout(20)
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
            self.send_header('Cache-Control', 'no-store, no-cache')
            self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()
            sequence = -1
            while True:
                with preview.condition:
                    preview.condition.wait_for(lambda: preview.closed or preview.sequence != sequence, timeout=2)
                    if preview.closed:
                        return
                    sequence, jpeg = preview.sequence, preview.jpeg
                if not jpeg:
                    continue
                # Heartbeat frames keep a stream open during a brief USB recovery.
                self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\n'
                                 + f'Content-Length: {len(jpeg)}\r\nX-Sequence: {sequence}\r\n\r\n'.encode()
                                 + jpeg + b'\r\n')
        except (ConnectionError, TimeoutError, OSError):
            pass

    def admin_api(self, target):
        """관리자 화면용 백엔드 조회 통로. 허용한 GET 경로만, 인증키는 서버에만 둔다. 쓰기 요청은 받지 않는다."""
        path, _, query = target.partition('?')
        if not any(re.fullmatch(p, path) for p in ADMIN_API_PATHS) or not re.fullmatch(r'[A-Za-z0-9_=&.\-]*', query):
            return self.send_bytes(404, 'application/json', b'{"error":"Not an allowed backend read"}')
        c = self.server.jobs.client
        reader = Client(c.origin.geturl(), c.key, c.ledger, timeout=20, retries=0, allow_remote=True)
        try:
            if path.endswith('/file'):
                data, mime = reader.get_image_file(path.split('/')[2])
                return self.send_bytes(200, mime, data)
            status, data, _ = reader._request('GET', target)
            return self.send_bytes(status, 'application/json; charset=utf-8', json.dumps(data, ensure_ascii=False).encode())
        except UploadError as error:
            body = dict(error=str(error), http_status=getattr(error, 'http_status', None))
            return self.send_bytes(502, 'application/json; charset=utf-8', json.dumps(body, ensure_ascii=False).encode())

    def do_GET(self):
        route = urlsplit(self.path).path
        if route in ('/', '/admin'):
            return self.send_bytes(200, 'text/html; charset=utf-8', ADMIN_PAGE.read_bytes())
        if route.startswith('/admin-api/'):
            return self.admin_api(self.path[len('/admin-api'):])
        if route == '/review-state':
            query = parse_qs(urlsplit(self.path).query)
            current = self.server.jobs.session.get('session') or {}
            sid = query.get('session_id',[current.get('id')])[0]
            if sid != current.get('id'):
                return self.send_bytes(409,'application/json',b'{"error":"Session changed"}')
            state = self.server.review.snapshot(sid, query.get('slot_id',[None])[0])
            return self.send_bytes(200,'application/json; charset=utf-8',json.dumps(state,ensure_ascii=False).encode())
        if route == '/results.js':
            return self.send_bytes(200,'text/javascript; charset=utf-8',Path(__file__).with_name('results.js').read_bytes())
        if route == '/review.js':
            return self.send_bytes(200, 'text/javascript; charset=utf-8', Path(__file__).with_name('review.js').read_bytes())
        if route == '/stream' and self.server.preview is not None:
            return self.stream(self.server.preview)
        if route == '/session-state':
            connection = self.server.session_connection.check()
            state = dict(self.server.jobs.session)
            current = state.get('session')
            # These persisted sessions only enter Jobs via validated create/get/finish responses.
            confirmed = isinstance(current, dict) and bool(current.get('id')) and current.get('status') in ('IN_PROGRESS', 'COMPLETED', 'INCOMPLETE') and not state.get('uncertain') and not state.get('finish_uncertain')
            state.update(connection=connection, session_confirmed=confirmed)
            self.send_bytes(200, 'application/json', json.dumps(state).encode())
            return
        if route == '/camera-status':
            preview = self.server.preview
            status = preview.status() if hasattr(preview, 'status') else dict(available=preview is not None and not preview.closed, sequence=preview.sequence if preview else 0, managed=False)
            self.send_bytes(200, 'application/json', json.dumps(status).encode())
            return
        if route == '/legacy':
            p = self.server.preview
            body = PAGE.replace('__MODE__', self.server.mode).replace('__RESOLUTION__', f'{p.width}×{p.height}' if p else '파일 선택')
            self.send_bytes(200, 'text/html; charset=utf-8', body.replace('__MANUAL__', 'true' if p is None else 'false').encode())
        elif self.path == '/jobs':
            self.send_bytes(200, 'application/json', json.dumps(self.server.jobs.records()).encode())
        elif re.fullmatch(r'/jobs/IMG-[A-Za-z0-9_-]{1,40}/server-original', self.path):
            try:
                image_id=self.path.split('/')[2]
                job=json.loads((self.server.jobs.directory/(image_id+'.json')).read_text())
                current=self.server.jobs.session.get('session') or {}
                if not self.server.review.enabled or job['scan_session_id']!=current.get('id') or job['state']!='uploaded':
                    return self.send_bytes(409,'application/json',b'{"error":"Accepted image in current session required"}')
                data,mime=self.server.jobs.client.get_image_file(image_id)
                if hashlib.sha256(data).hexdigest()!=job['sha256']:
                    return self.send_bytes(502,'application/json',b'{"error":"Server file differs from uploaded original"}')
                return self.send_bytes(200,mime,data)
            except UploadError as error:
                diagnostic=upload_failure(error)
                return self.send_bytes(502,'application/json; charset=utf-8',json.dumps(dict(error=diagnostic['message'],diagnostic=diagnostic),ensure_ascii=False).encode())
            except (OSError,ValueError,KeyError):
                return self.send_bytes(404,'application/json',b'{"error":"Original unavailable"}')
        elif re.fullmatch(r'/jobs/IMG-[A-Za-z0-9_-]{1,40}/original', self.path):
            image_id = self.path.split('/')[2]
            try:
                job = json.loads((self.server.jobs.directory / (image_id + '.json')).read_text())
                path = (self.server.jobs.directory / job['file']).resolve()
                if path.parent != self.server.jobs.directory.resolve() or path.suffix.lower() not in ('.jpg', '.jpeg', '.png'):
                    raise ValueError('Invalid image path')
                self.send_bytes(200, 'image/png' if path.suffix.lower() == '.png' else 'image/jpeg', path.read_bytes())
            except (OSError, ValueError, KeyError):
                self.send_bytes(404, 'application/json', b'{"error":"Original unavailable"}')
        elif re.fullmatch(r'/jobs/IMG-[A-Za-z0-9_-]{1,40}/thumbnail', self.path):
            image_id = self.path.split('/')[2]
            try:
                job = json.loads((self.server.jobs.directory / (image_id + '.json')).read_text())
                path = (self.server.jobs.directory / job['file']).resolve()
                if path.parent != self.server.jobs.directory.resolve():
                    raise ValueError('Invalid path')
                frame = cv2.imread(str(path))
                if frame is None:
                    raise ValueError('Image unavailable')
                height, width = frame.shape[:2]
                scale = min(240 / width, 180 / height, 1)
                frame = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))))
                ok, encoded = cv2.imencode('.jpg', frame)
                if not ok:
                    raise ValueError('Thumbnail failed')
                self.send_bytes(200, 'image/jpeg', encoded.tobytes())
            except (OSError, ValueError, KeyError, cv2.error):
                self.send_bytes(404, 'application/json', b'{"error":"Thumbnail unavailable"}')
        elif self.server.preview is None:
            self.send_bytes(404, 'text/plain', b'Manual mode: no camera stream')
        else:
            super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path == '/manual-upload':
            return self.manual_upload()
        status, result = 200, {}
        if self.path not in ('/capture', '/send-saved', '/upload', '/recapture', '/review-refresh', '/session-start', '/session-finish', '/session-status', '/session-resume'):
            status, result = 404, {'error': 'Unknown action'}
        elif self.headers.get('X-Camera-Capture') != '1' or self.headers.get('Content-Type') != 'application/json':
            status, result = 403, {'error': 'Invalid request headers'}
        else:
            try:
                self.connection.settimeout(5)
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 4096:
                    raise ValueError()
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError()
                if self.path == '/review-refresh':
                    self.server.review.refresh()
                    result = {'refresh_requested': True}
                elif self.path == '/recapture':
                    if not self.server.review.enabled or self.server.preview is None:
                        raise ValueError('Actual recapture unavailable')
                    result = self.server.jobs.execute(data, rescan=(data['source_image_id'],data['request_id']))
                elif self.path.startswith('/session-'):
                    result = self.server.jobs.session_action(self.path.removeprefix('/session-'), data)
                else:
                    result = self.server.jobs.execute(data, self.path == '/capture', stored_only=self.path == '/send-saved')
            except Busy:
                status, result = 409, {'error': '다른 촬영 또는 전송 처리 중입니다.'}
            except (ValueError, KeyError, TypeError) as error:
                status, result = 400, {'error': 'AI 촬영 작업이 남아 정상 종료할 수 없습니다. 분석·재촬영·미전송 사진을 확인하거나 중단 시 INCOMPLETE를 선택하세요.' if 'AI_CAPTURE_WORK_PENDING' in str(error) else '세션·요청·이미지 ID를 확인하세요. 종료된 세션에서는 새 촬영 전송을 할 수 없습니다. 이미 촬영한 요청은 같은 사진으로 재전송하고, 분석·재촬영 요청이 확인된 뒤 진행하세요.', 'stage': 'validation'}
            except UploadError as error:
                diagnostic = upload_failure(error)
                status, result = 502, {'error': diagnostic['message'], 'diagnostic': diagnostic}
            except sqlite3.Error:
                status, result = 503, {'error': '로컬 ledger 저장 실패. 디스크 공간과 권한을 확인하세요.'}
            except (RuntimeError, cv2.error):
                status, result = 503, {'error': '카메라 촬영 또는 JPEG 인코딩 실패. 카메라 연결을 확인하세요.', 'stage': 'capture'}
            except OSError:
                status, result = 503, {'error': '사진 저장 또는 작업 기록 실패. 디스크 공간·권한과 보존된 사진을 확인하세요.', 'stage': 'save'}
        self.send_bytes(status, 'application/json; charset=utf-8', json.dumps(result, ensure_ascii=False).encode())

    def manual_upload(self):
        status, result = 200, {}
        try:
            if self.server.preview is not None:
                raise ValueError('Start with --manual for file uploads')
            if self.headers.get('X-Camera-Capture') != '1':
                self.send_bytes(403, 'application/json', b'{}')
                return
            if self.headers.get('Transfer-Encoding'):
                raise ValueError('Unsupported transfer encoding')
            if self.headers.get('Content-Type') not in ('image/jpeg', 'image/png'):
                raise ValueError('Expected JPEG or PNG')
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= MAX_BYTES:
                self.send_bytes(413, 'application/json', b'{"error":"Image size limit exceeded"}')
                return
            meta = parse_qs(urlsplit(self.path).query)
            if set(meta) != {'image_id','scan_session_id','slot_id','captured_at'} or any(len(v)!=1 for v in meta.values()):
                raise ValueError('Invalid metadata')
            self.connection.settimeout(30)
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError('Incomplete body')
            expected = 'image/png' if body.startswith(b'\x89PNG') else 'image/jpeg'
            if self.headers.get('Content-Type') != expected:
                raise ValueError('MIME mismatch')
            result = self.server.jobs.execute({k:v[0] for k,v in meta.items()}, manual=body)
        except Busy:
            status, result = 409, {'error':'다른 작업 처리 중입니다.'}
        except (ValueError, KeyError, TypeError, cv2.error):
            status, result = 400, {'error':'JPEG/PNG 파일과 촬영 시각·세션·칸을 확인하세요.'}
        except (OSError, RuntimeError, sqlite3.Error, UploadError):
            status, result = 503, {'error':'저장 또는 전송 실패. 보존된 작업을 확인하세요.'}
        self.send_bytes(status, 'application/json; charset=utf-8', json.dumps(result, ensure_ascii=False).encode())


class CameraHTTPServer(ThreadingHTTPServer):
    request_queue_size = 32
    daemon_threads = True

    def server_close(self):
        if getattr(self, 'review', None) is not None:
            self.review.close()
        super().server_close()


def make_server(frame, client, directory, port=8765, mode='테스트 이미지 모드', preview=None, start_review=True):
    server = CameraHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.preview = preview if preview is not None else original.Preview(frame) if frame is not None else None
    server.jobs = Jobs(server.preview, client, directory)
    server.review = Review(server.jobs, latest_only=True, enabled=os.environ.get('HW_AI_ANALYSIS', '1') != '0')
    server.jobs.review = server.review
    if start_review:
        server.review.start()
    server.session_connection = SessionConnection(client)
    server.mode = mode
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--test-image', help='Required in default test mode; no camera access')
    parser.add_argument('--manual', action='store_true', help='Browser file upload only; never opens a camera')
    parser.add_argument('--camera', action='store_true', help='Explicit real camera opt-in; do not use until power fixed')
    parser.add_argument('--start-session', action='store_true', help='Create R001 / R-01 session if no saved session exists')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--directory', default='outputs/openapi-preview')
    args = parser.parse_args()
    if sum((bool(args.test_image), args.camera, args.manual)) != 1:
        parser.error('Choose --manual, --test-image FILE or explicit --camera')
    camera = None
    try:
        client = Client.from_env(Path(args.directory) / 'upload-ledger.sqlite3')
        if args.manual:
            frame = None
        elif args.test_image:
            frame = cv2.imread(args.test_image)
            if frame is None:
                raise ValueError('Cannot decode test image')
        else:
            camera = CameraPreview().start()
            frame = None
        with make_server(frame, client, args.directory, args.port,
                         '수동 이미지 전송 모드' if args.manual else '실제 카메라 모드' if camera else '테스트 이미지 모드 (촬영 시각은 모의 저장 시각)', preview=camera, start_review=False) as server:
            if args.start_session and not server.jobs.session.get('session') and not server.jobs.session.get('uncertain'):
                try:
                    server.jobs.session_action('start', dict(robot_id='R001', shelf_id='R-01'))
                except UploadError as error:
                    print('SESSION_UNAVAILABLE HTTP=' + str(error.http_status) + '; local camera remains available', flush=True)
            # Startup owns Jobs until automatic session initialization is complete.
            server.review.start()
            worker = Thread(target=server.serve_forever)
            worker.start()
            print(f'Preview: http://127.0.0.1:{server.server_port}', flush=True)
            try:
                while True:
                    if not camera and server.preview is not None:
                        server.preview.publish(frame, original.encode_preview(frame))
                    time.sleep(.2 if camera else 1 / original.PREVIEW_FPS)
            finally:
                if server.preview is not None:
                    server.preview.close()
                server.shutdown()
                worker.join()
    except KeyboardInterrupt:
        pass
    except (ValueError, RuntimeError, OSError, cv2.error, UploadError) as error:
        print('PREVIEW_FAILURE '+type(error).__name__+' HTTP='+str(getattr(error, 'http_status', None)), flush=True)
        parser.exit(1, 'Preview startup failed; see launcher/server.log.\n')
    finally:
        if camera is not None:
            camera.release()


if __name__ == '__main__':
    main()
