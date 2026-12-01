"""Camera preview integration; defaults to camera-free test mode."""
import argparse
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
from .client import Client, UploadError, IMAGE, SLOT, validate, new_image_id

PAGE = Path(__file__).with_name('preview.html').read_text()


class Jobs:
    def __init__(self, preview, client, directory):
        self.preview, self.client = preview, client
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.session_file = self.directory / 'sessions' / 'state.json'
        self.session_file.parent.mkdir(exist_ok=True)
        self.session = json.loads(self.session_file.read_text()) if self.session_file.exists() else dict(session=None, uncertain=False)

    def records(self):
        return [json.loads(p.read_text()) for p in sorted(self.directory.glob('*.json'))]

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
                latest = self.client.get_session(current['id'])
                if latest['status'] != desired:
                    if latest['status'] != 'IN_PROGRESS':
                        raise ValueError('Session already ended differently')
                    # Reconcile on next status request if response is lost; do not auto-retry.
                    latest = self.client.finish_session(current['id'], desired)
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

    def execute(self, data, save_only=False):
        if not self.lock.acquire(blocking=False):
            raise Busy()
        try:
            image_id = validate(IMAGE, data['image_id']) if not save_only else new_image_id()
            path = self.directory / (image_id + '.json')
            if path.exists():
                job = json.loads(path.read_text())
                for field in ('scan_session_id', 'slot_id'):
                    if field in data and data[field] != job.get(field):
                        raise ValueError('image_id already bound to different metadata')
                if job['state'] == 'uploaded':
                    return job
                # Persisted metadata always wins on retries: never recapture.
            else:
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
                with self.preview.condition:
                    if self.preview.closed:
                        raise RuntimeError('Preview closed')
                    frame = self.preview.frame.copy()
                    captured_at = datetime.now().astimezone().isoformat()
                filename = 'upload_' + image_id + '.jpg'
                ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
                if not ok:
                    raise RuntimeError('JPEG encoding failed')
                with (self.directory / filename).open('xb') as f:
                    f.write(jpeg.tobytes())
                    f.flush()
                    os.fsync(f.fileno())
                job = dict(image_id=image_id, file=filename, captured_at=captured_at,
                           scan_session_id=data.get('scan_session_id'), slot_id=data.get('slot_id'),
                           width=frame.shape[1], height=frame.shape[0], state='saved' if save_only else 'pending')
                self.persist(job)
            if save_only:
                return job
            try:
                receipt = self.client.upload(self.directory / job['file'], job['scan_session_id'],
                                   job['slot_id'], job['captured_at'], job['image_id'])
                job['state'] = 'uploaded'
                job['backend_image'] = receipt.get('image')
                job['http_status'] = receipt.get('http_status')
            except (UploadError, ValueError, OSError, sqlite3.Error):
                job['state'] = 'failed'
            self.persist(job)
            return job
        finally:
            self.lock.release()


class Busy(Exception):
    pass


class Handler(original.CameraHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/':
            p = self.server.preview
            body = PAGE.replace('__MODE__', self.server.mode).replace('__RESOLUTION__', f'{p.width}×{p.height}')
            self.send_bytes(200, 'text/html; charset=utf-8', body.encode())
        elif self.path == '/jobs':
            self.send_bytes(200, 'application/json', json.dumps(self.server.jobs.records()).encode())
        else:
            super().do_GET()

    def do_POST(self):
        status, result = 200, {}
        if self.path not in ('/capture', '/upload', '/session-start', '/session-finish', '/session-status', '/session-resume'):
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
                if self.path.startswith('/session-'):
                    result = self.server.jobs.session_action(self.path.removeprefix('/session-'), data)
                else:
                    result = self.server.jobs.execute(data, self.path == '/capture')
            except Busy:
                status, result = 409, {'error': '다른 촬영 또는 전송 처리 중입니다.'}
            except (ValueError, KeyError, TypeError):
                status, result = 400, {'error': '입력한 ID와 요청 내용을 확인하세요.'}
            except (UploadError, sqlite3.Error):
                status, result = 502, {'error': 'Mock 요청 실패 또는 결과 불명. 상태 조회 후 기존 세션 불러오기로 확인하세요.'}
            except (RuntimeError, OSError, cv2.error):
                status, result = 503, {'error': '사진 저장 또는 작업 기록 실패. 로컬 파일을 확인하세요.'}
        self.send_bytes(status, 'application/json; charset=utf-8', json.dumps(result, ensure_ascii=False).encode())


def make_server(frame, client, directory, port=8765, mode='테스트 이미지 모드'):
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.preview = original.Preview(frame)
    server.jobs = Jobs(server.preview, client, directory)
    server.mode = mode
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--test-image', help='Required in default test mode; no camera access')
    parser.add_argument('--camera', action='store_true', help='Explicit real camera opt-in; do not use until power fixed')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--directory', default='outputs/openapi-preview')
    args = parser.parse_args()
    if bool(args.test_image) == bool(args.camera):
        parser.error('Choose --test-image FILE or explicit --camera')
    camera = None
    try:
        client = Client.from_env(Path(args.directory) / 'upload-ledger.sqlite3')
        if args.test_image:
            frame = cv2.imread(args.test_image)
            if frame is None:
                raise ValueError('Cannot decode test image')
        else:
            camera = cv2.VideoCapture()
            camera.open('/dev/video0', cv2.CAP_V4L2)
            frame = original.configure_camera(camera)
        with make_server(frame, client, args.directory, args.port,
                         '실제 카메라 모드' if camera else '테스트 이미지 모드 (촬영 시각은 모의 저장 시각)') as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            print(f'Preview: http://127.0.0.1:{server.server_port}', flush=True)
            try:
                while True:
                    if camera:
                        frame = original.read_frame(camera)
                    server.preview.publish(frame, original.encode_preview(frame))
                    time.sleep(1 / original.PREVIEW_FPS)
            finally:
                server.preview.close()
                server.shutdown()
                worker.join()
    except KeyboardInterrupt:
        pass
    except (ValueError, RuntimeError, OSError, cv2.error):
        parser.exit(1, 'Preview startup or capture failed; check local settings and input.\n')
    finally:
        if camera is not None:
            camera.release()


if __name__ == '__main__':
    main()
