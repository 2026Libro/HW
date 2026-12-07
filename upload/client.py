"""Scan client; remote traffic requires explicit opt-in to the approved HTTPS origin."""
import argparse
from datetime import datetime
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import quote, urlencode, urlsplit
import uuid

APPROVED_ORIGIN = "https://outspoken-giggle-alienable.ngrok-free.dev"

AI_DEMO_ORIGIN = "https://0138-14-42-86-31.ngrok-free.app"

MAX_BYTES = 20_971_520  # Confirmed backend limit (20 MiB).
RETRYABLE = {408, 429, 500, 502, 503, 504}
SLOT = r'[A-Z]-\d{2}-\d{2}'
IMAGE = r'IMG-[A-Za-z0-9_-]{1,40}'


class UploadError(Exception):
    def __init__(self, message, http_status=None, attempts=None, detail=None):
        super().__init__(message)
        self.http_status = http_status
        self.attempts = attempts
        self.detail = detail


def validate(pattern, value):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError('Invalid identifier format')
    return value


def new_image_id():
    return 'IMG-' + uuid.uuid4().hex


def session_path(session_id):
    if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 256:
        raise ValueError('Invalid session ID')
    return '/scan-sessions/' + quote(session_id, safe='')


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, AttributeError):
        raise ValueError('Expected ISO 8601 timestamp') from None
    if dt.utcoffset() is None:
        raise ValueError('Timezone required')


class Client:
    def __init__(self, base_url, api_key, ledger, timeout=5, retries=2,
                 sleep=time.sleep, auth_header='X-API-Key', max_bytes=MAX_BYTES,
                 conflict_statuses=(409,), allow_remote=False):
        u = urlsplit(base_url)
        if (u.scheme not in ('http', 'https') or not u.hostname or u.username
                or u.password or u.query or u.fragment or u.path not in ('', '/')):
            raise ValueError('Base URL must be an HTTP(S) origin')
        if u.hostname not in ('127.0.0.1', 'localhost', '::1'):
            if not allow_remote or base_url.rstrip('/') not in (APPROVED_ORIGIN, AI_DEMO_ORIGIN):
                raise ValueError('Remote origin not explicitly authorized')
        # Prevent localhost aliases from resolving outside loopback; connections use literal IP.
        self.host = '127.0.0.1' if u.hostname == 'localhost' else u.hostname
        if not api_key or any(ord(c) < 32 or ord(c) > 126 for c in api_key):
            raise ValueError('API key missing or invalid')
        if auth_header != 'X-API-Key':
            raise ValueError('Invalid authentication header')
        if not 0 < timeout <= 120 or not 0 <= retries <= 5 or not 0 < max_bytes <= MAX_BYTES:
            raise ValueError('Invalid timeout, retries or image size policy')
        if any(not isinstance(s, int) or not 400 <= s < 500 for s in conflict_statuses):
            raise ValueError('Conflict statuses must be 4xx')
        self.origin, self.key, self.ledger = u, api_key, Path(ledger)
        self.demo_mode = os.environ.get('HW_AI_DEMO') == '1'
        if self.demo_mode and base_url.rstrip('/') != AI_DEMO_ORIGIN and u.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('Demo mode requires demo origin or loopback')
        self.auth_header, self.max_bytes = auth_header, max_bytes
        self.conflict_statuses = set(conflict_statuses)
        self.timeout, self.retries, self.sleep = timeout, retries, sleep

    @classmethod
    def from_env(cls, ledger):
        return cls(os.environ.get('HW_BACKEND_URL', ''), os.environ.get('HW_API_KEY', ''), ledger,
                   auth_header=os.environ.get('HW_AUTH_HEADER', 'X-API-Key'),
                   max_bytes=int(os.environ.get('HW_MAX_IMAGE_BYTES', str(MAX_BYTES))),
                   conflict_statuses=tuple(int(x) for x in os.environ.get('HW_CONFLICT_STATUSES', '409').split(',') if x),
                   allow_remote=os.environ.get('HW_ALLOW_REMOTE') == '1')

    def _request(self, method, target, body=None, mime='application/json', retry=False):
        for attempt in range((self.retries if retry else 0) + 1):
            conn_class = http.client.HTTPSConnection if self.origin.scheme == 'https' else http.client.HTTPConnection
            conn = conn_class(self.host, self.origin.port, timeout=self.timeout)
            try:
                headers = {self.auth_header:self.key, 'Content-Type':mime}
                if self.origin.geturl().rstrip('/') == AI_DEMO_ORIGIN:
                    headers['ngrok-skip-browser-warning'] = 'true'
                conn.request(method, target, body=body, headers=headers)
                response = conn.getresponse()
                status = response.status
                data = response.read(1_048_577)
                if len(data) > 1_048_576:
                    raise UploadError('Response exceeds local limit', status, attempt + 1)
                if 200 <= status < 300:
                    if not data:
                        return status, None, attempt + 1
                    try:
                        return status, json.loads(data), attempt + 1
                    except (ValueError, UnicodeError):
                        raise UploadError('Invalid JSON response', status, attempt + 1) from None
                again = status in RETRYABLE and status not in self.conflict_statuses
                error = 'HTTP ' + str(status)
                error_status = status
                detail = None
                try:
                    payload = json.loads(data)
                    if isinstance(payload, dict):
                        value = payload.get('detail', payload.get('message', payload.get('error', payload.get('code'))))
                        if value is not None:
                            detail = self.safe_detail(value)
                except (ValueError, UnicodeError):
                    pass
            except (OSError, http.client.HTTPException):
                again, error = True, 'Connection failure or timeout; outcome may be unknown'
                error_status = None
                detail = None
            finally:
                conn.close()
            if not retry or not again or attempt == self.retries:
                raise UploadError(error, error_status, attempt + 1, detail)
            self.sleep(min(0.25 * 2 ** attempt, 4))

    def safe_detail(self, value):
        # Keep diagnostics useful without recording credentials or arbitrary response objects.
        if isinstance(value, list):
            value = '; '.join(str(item.get('msg', 'Validation error')) for item in value if isinstance(item, dict))
        elif not isinstance(value, (str, int, float)):
            return 'Server returned an error object'
        value = str(value).replace(self.key, '[REDACTED]')
        value = re.sub(r'(?i)(authorization|x-api-key|api[_-]?key|token)(["\' :\t=]+)[^\s,;}]+', r'\1: [REDACTED]', value)
        return ''.join(c if c.isprintable() else ' ' for c in value)[:600]

    def cached_receipt(self, db, image_id):
        meta = db.execute('SELECT http_status,accepted_at FROM receipt_meta WHERE image_id=?', (image_id,)).fetchone()
        receipt = db.execute('SELECT response FROM receipts WHERE image_id=?', (image_id,)).fetchone()
        if not meta or meta[0] not in (200, 202) or not receipt:
            return None  # Old ledgers are reconciled with a real idempotent POST, never an invented HTTP code.
        return dict(status='already_uploaded', image_id=image_id, attempts=0, http_status=meta[0],
                    accepted_at=meta[1], acknowledgement_source='ledger', image=json.loads(receipt[0]))

    def create_session(self, robot_id, shelf_id):
        validate(r'R\d{3,}', robot_id)
        validate(r'[A-Z]-\d{2}', shelf_id)
        # No automatic retry: session creation has no documented idempotency key.
        status, data, _ = self._request('POST', '/scan-sessions', json.dumps(dict(robot_id=robot_id,shelf_id=shelf_id)).encode())
        if status != 201 or not isinstance(data, dict) or not data.get('id'):
            raise UploadError('Invalid session creation response; reconcile before creating again')
        if data.get('robot_id') != robot_id or data.get('shelf_id') != shelf_id or data.get('status') != 'IN_PROGRESS':
            raise UploadError('Unexpected created session')
        session_path(data['id'])
        return data

    def get_session(self, session_id):
        status, data, _ = self._request('GET', session_path(session_id), retry=True)
        if (status != 200 or not isinstance(data, dict) or data.get('id') != session_id
                or data.get('status') not in ('IN_PROGRESS','COMPLETED','INCOMPLETE')
                or not isinstance(data.get('robot_id'),str) or not isinstance(data.get('shelf_id'),str)):
            raise UploadError('Invalid session response')
        return data

    def list_sessions(self, shelf_id):
        validate(r'[A-Z]-\d{2}', shelf_id)
        status, data, _ = self._request('GET', '/scan-sessions?' + urlencode(dict(shelf_id=shelf_id,limit=100)), retry=True)
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get('items'), list):
            raise UploadError('Invalid session list')
        return data

    def finish_session(self, session_id, status='COMPLETED'):
        if status not in ('COMPLETED','INCOMPLETE'):
            raise ValueError('Invalid session finish status')
        code, data, _ = self._request('POST', session_path(session_id) + '/finish', json.dumps(dict(status=status)).encode())
        if code != 200 or not isinstance(data, dict) or data.get('id') != session_id or data.get('status') != status:
            raise UploadError('Invalid finish response; query session before retry')
        return data

    def list_images(self, session_id):
        code, data, _ = self._request('GET', session_path(session_id) + '/images', retry=True)
        if code != 200 or not isinstance(data, list):
            raise UploadError('Invalid image list')
        for image in data:
            self._image(image, image.get('id') if isinstance(image,dict) else None, session_id)
        return data

    def get_image(self, image_id):
        validate(IMAGE, image_id)
        code, data, _ = self._request('GET', '/scan-images/' + quote(image_id,safe=''), retry=True)
        if code != 200:
            raise UploadError('Invalid image response')
        return self._image(data, image_id)

    def get_image_file(self, image_id):
        validate(IMAGE,image_id)
        conn_class=http.client.HTTPSConnection if self.origin.scheme=='https' else http.client.HTTPConnection
        conn=conn_class(self.host,self.origin.port,timeout=self.timeout)
        try:
            headers={self.auth_header:self.key}
            if self.origin.geturl().rstrip('/')==AI_DEMO_ORIGIN:headers['ngrok-skip-browser-warning']='true'
            conn.request('GET','/scan-images/'+quote(image_id,safe='')+'/file',headers=headers)
            response=conn.getresponse();data=response.read(MAX_BYTES+1)
            if response.status!=200:
                raise UploadError('Server image HTTP '+str(response.status),response.status,detail=self.safe_detail(data[:1000].decode('utf-8',errors='replace')))
            if len(data)>MAX_BYTES:raise UploadError('Server image too large',response.status)
            if data.startswith(b'\xff\xd8\xff') and data.endswith(b'\xff\xd9'):mime='image/jpeg'
            elif data.startswith(b'\x89PNG\r\n\x1a\n') and data.endswith(b'IEND\xaeB`\x82'):mime='image/png'
            else:raise UploadError('Server response is not raw JPEG/PNG',response.status)
            return data,mime
        except (OSError,http.client.HTTPException):
            raise UploadError('Server image connection failure') from None
        finally:conn.close()

    def get_analysis(self, image_id, scan_session_id, slot_id):
        validate(IMAGE, image_id)
        code, data, _ = self._request('GET', '/scan-images/' + quote(image_id, safe='') + '/analysis')
        self._analysis_identity(code, data, image_id, scan_session_id, slot_id)
        return data

    def get_rescan(self, image_id, scan_session_id, slot_id):
        validate(IMAGE, image_id)
        code, data, _ = self._request('GET', '/scan-images/' + quote(image_id, safe='') + '/rescan')
        self._analysis_identity(code, data, image_id, scan_session_id, slot_id)
        return data

    @staticmethod
    def _analysis_identity(code, data, image_id, scan_session_id, slot_id):
        if (code != 200 or not isinstance(data, dict) or data.get('image_id') != image_id
                or data.get('scan_session_id') != scan_session_id or data.get('slot_id') != slot_id
                or data.get('ocr_status') not in ('PENDING', 'PROCESSING', 'DONE', 'FAILED')):
            raise UploadError('Analysis identity/status not confirmed', code)

    @staticmethod
    def _image(data, image_id, session_id=None, slot_id=None):
        if (not isinstance(data,dict) or not image_id or data.get('id') != image_id
                or data.get('ocr_status') not in ('PENDING','PROCESSING','DONE','FAILED')
                or (session_id and data.get('scan_session_id') != session_id)
                or (slot_id and data.get('slot_id') != slot_id)):
            raise UploadError('Invalid image acknowledgement')
        return data

    def upload(self, image, scan_session_id, slot_id, captured_at, image_id):
        validate(SLOT,slot_id); validate(IMAGE,image_id); timestamp(captured_at)
        target = session_path(scan_session_id) + '/images?' + urlencode(dict(slot_id=slot_id,captured_at=captured_at,image_id=image_id))
        with Path(image).open('rb') as f:
            body = f.read(self.max_bytes + 1)
        if not body or len(body) > self.max_bytes:
            raise ValueError('Image exceeds configured local size policy or is empty')
        if body.startswith(b'\xff\xd8\xff') and body.endswith(b'\xff\xd9'):
            mime='image/jpeg'
        elif body.startswith(b'\x89PNG\r\n\x1a\n') and body.endswith(b'IEND\xaeB`\x82'):
            mime='image/png'
        else:
            raise ValueError('Expected JPEG or PNG signature; not full decode validation')
        fingerprint=hashlib.sha256((self.origin.geturl().rstrip('/')+target+mime).encode()+body).hexdigest()
        self.ledger.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.ledger,timeout=self.timeout)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS uploads (image_id TEXT PRIMARY KEY, fingerprint TEXT, state TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS receipts (image_id TEXT PRIMARY KEY, response TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS receipt_meta (image_id TEXT PRIMARY KEY, http_status INTEGER, accepted_at TEXT)')
            db.commit()
            # One transaction covers lookup and upload: concurrent processes cannot race.
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT fingerprint,state FROM uploads WHERE image_id=?',(image_id,)).fetchone()
            if row and row[0] != fingerprint:
                raise UploadError('image_id already bound to different content or metadata')
            if row and row[1]=='success':
                cached = self.cached_receipt(db, image_id)
                if cached:
                    self._image(cached['image'], image_id, scan_session_id, slot_id)
                    return cached
            db.execute('INSERT OR REPLACE INTO uploads VALUES (?,?,?)',(image_id,fingerprint,'pending'))
            # Commit the binding before any network I/O so crash recovery retains it.
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT fingerprint,state FROM uploads WHERE image_id=?',(image_id,)).fetchone()
            if row != (fingerprint,'pending'):
                if row == (fingerprint,'success'):
                    cached = self.cached_receipt(db, image_id)
                    if cached:
                        self._image(cached['image'], image_id, scan_session_id, slot_id)
                        return cached
                raise UploadError('Concurrent image_id conflict')
            code,data,attempts=self._request('POST',target,body,mime,retry=True)
            if code not in (200,202):
                raise UploadError('Unexpected upload status', code, attempts)
            # Confirmed duplicate responses return the original image; retain defensive reconciliation.
            if code==200:
                try:
                    self._image(data,image_id,scan_session_id,slot_id)
                except UploadError:
                    if self.demo_mode:
                        raise UploadError('Duplicate acknowledgement invalid; demo server has no image lookup', code, attempts) from None
                    data=self.get_image(image_id)
            try:
                self._image(data,image_id,scan_session_id,slot_id)
            except UploadError:
                raise UploadError('Invalid image acknowledgement; HTTP receipt not verified', code, attempts) from None
            accepted_at = datetime.now().astimezone().isoformat()
            db.execute('INSERT OR REPLACE INTO receipt_meta VALUES (?,?,?)', (image_id, code, accepted_at))
            db.execute('UPDATE uploads SET state=? WHERE image_id=?',('success',image_id))
            db.execute('INSERT OR REPLACE INTO receipts VALUES (?,?)',(image_id,json.dumps(data)))
            db.commit()
            return dict(status='uploaded',image_id=image_id,attempts=attempts,http_status=code,image=data,
                        accepted_at=accepted_at,acknowledgement_source='network')
        finally:
            db.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    create=sub.add_parser('start');create.add_argument('--robot-id',required=True);create.add_argument('--shelf-id',required=True)
    finish=sub.add_parser('finish');finish.add_argument('--session-id',required=True);finish.add_argument('--status',choices=('COMPLETED','INCOMPLETE'),default='COMPLETED')
    for action in ('session','images'):
        cmd=sub.add_parser(action);cmd.add_argument('--session-id',required=True)
    sessions=sub.add_parser('sessions');sessions.add_argument('--shelf-id',required=True)
    get=sub.add_parser('image');get.add_argument('--image-id',required=True)
    up=sub.add_parser('upload');up.add_argument('image')
    for field in ('scan-session-id','slot-id','captured-at','image-id'):up.add_argument('--'+field,required=True)
    p.add_argument('--ledger',default='outputs/openapi-upload/ledger.sqlite3')
    a=p.parse_args()
    try:
        c=Client.from_env(a.ledger)
        if a.action=='start':result=c.create_session(a.robot_id,a.shelf_id)
        elif a.action=='finish':result=c.finish_session(a.session_id,a.status)
        elif a.action=='session':result=c.get_session(a.session_id)
        elif a.action=='sessions':result=c.list_sessions(a.shelf_id)
        elif a.action=='images':result=c.list_images(a.session_id)
        elif a.action=='image':result=c.get_image(a.image_id)
        else:result=c.upload(a.image,a.scan_session_id,a.slot_id,a.captured_at,a.image_id)
        print(json.dumps(result))
    except (ValueError,OSError,sqlite3.Error,UploadError):
        p.exit(1,'Request failed; check local input and Mock configuration.\n')


if __name__=='__main__':main()
