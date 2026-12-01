"""One existing JPG against the explicitly approved backend; never opens a camera."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from .client import Client, UploadError, APPROVED_ORIGIN, new_image_id

PHOTO = Path('/home/pi/2026Libro/images/photo_20261117_154450_758843.jpg')
DIRECTORY = Path('outputs/live-backend-test')


def save(state):
    tmp = DIRECTORY / 'state.tmp'
    with tmp.open('w') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(DIRECTORY / 'state.json')


def main():
    os.umask(0o077)
    if not os.environ.get('HW_API_KEY'):
        print('HW_API_KEY is unavailable; run in the terminal where it was exported.')
        return 1
    if os.environ.get('HW_BACKEND_URL') != APPROVED_ORIGIN or os.environ.get('HW_ALLOW_REMOTE') != '1':
        print('Set the approved HW_BACKEND_URL and HW_ALLOW_REMOTE=1.')
        return 1
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    # Prevent simultaneous scripts from creating/uploading two test sessions.
    import fcntl
    with (DIRECTORY / 'run.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('A test is already running.')
            return 1
        state_path = DIRECTORY / 'state.json'
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        c = Client.from_env(DIRECTORY / 'ledger.sqlite3')
        c.timeout = 30
        try:
            code, health, _ = c._request('GET', '/health', retry=True)
            if code != 200 or not isinstance(health, dict) or health.get('status') != 'ok' or health.get('database') != 'ok':
                raise UploadError('Health or database not ready')
            print('Health: HTTP 200; server=ok; database=ok')
            raw = PHOTO.read_bytes()
            if not raw.startswith(b'\xff\xd8\xff') or not raw.endswith(b'\xff\xd9') or not 0 < len(raw) <= c.max_bytes:
                raise ValueError('Invalid test JPEG')
            digest = hashlib.sha256(raw).hexdigest()
            if not state:
                state = dict(image=str(PHOTO),sha256=digest,bytes=len(raw),image_id=new_image_id(),
                    # Filename records original local capture time; Raspberry Pi timezone was KST.
                    captured_at='2026-11-17T15:44:50.758843+09:00',
                    captured_at_source='filename (KST assumed; not EXIF verified)',
                    robot_id='R001',shelf_id='R-01',slot_id='R-01-01',phase='ready')
                save(state)
            if state['sha256'] != digest:
                raise ValueError('Test photo changed')
            if state['phase'] == 'creating':
                print('Session creation outcome unknown. Do not create again; reconcile server sessions first.')
                return 1
            if state['phase'] == 'ready':
                state['phase'] = 'creating'; save(state)
                session = c.create_session('R001','R-01')
                state.update(session_id=session['id'],phase='created'); save(state)
                print('Session created: HTTP 201; id='+session['id'])
            if state['phase'] == 'created':
                receipt = c.upload(PHOTO,state['session_id'],'R-01-01',state['captured_at'],state['image_id'])
                state.update(upload_http_status=receipt.get('http_status'),upload_receipt=receipt['image'],phase='accepted')
                save(state)
                print('Upload HTTP: '+str(receipt.get('http_status'))+' (202=new; 200=previously accepted)')
            if state['phase'] == 'accepted':
                # Bounded observation; session finish does not mean OCR finished.
                for attempt in range(6):
                    data = c.get_image(state['image_id'])
                    c._image(data,state['image_id'],state['session_id'],'R-01-01')
                    listed = c.list_images(state['session_id'])
                    if not any(i['id'] == state['image_id'] for i in listed):
                        raise UploadError('Image missing from session')
                    state['server_image'] = data; save(state)
                    print('Received image: '+data['id']+'; OCR='+data['ocr_status'])
                    if data['ocr_status'] in ('DONE','FAILED'): break
                    if attempt < 5: time.sleep(2)
                latest = c.get_session(state['session_id'])
                if latest['status'] == 'IN_PROGRESS':
                    latest = c.finish_session(state['session_id'],'COMPLETED')
                if latest['status'] != 'COMPLETED': raise UploadError('Unexpected terminal status')
                state.update(session=latest,phase='finished');save(state)
            if state['phase'] == 'finished':
                state['server_image'] = c.get_image(state['image_id']);save(state)
                report = {k:state.get(k) for k in ('session_id','image_id','bytes','upload_http_status','phase')}
                report['ocr_status'] = state['server_image']['ocr_status']
                print(json.dumps(report,ensure_ascii=False))
                print('Result saved: outputs/live-backend-test/state.json (no API key)')
                return 0
        except (UploadError,ValueError,OSError,sqlite3.Error):
            # Never print exception text, headers, key, raw response or traceback.
            print('Test stopped; phase='+state.get('phase','preflight')+'. Retain state and retry the same command; creation uncertainty needs reconciliation.')
            return 1


if __name__ == '__main__':
    sys.exit(main())
