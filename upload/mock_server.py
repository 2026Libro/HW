"""Loopback mock of the captured backend OpenAPI; no AI or device access."""
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
import uuid
from urllib.parse import parse_qs, unquote, urlsplit
from .client import IMAGE, SLOT, MAX_BYTES, timestamp


def now():
    return datetime.now(timezone.utc).isoformat()


class MockServer(ThreadingHTTPServer):
    daemon_threads=True

    def __init__(self,address,key,database=':memory:',auth_header='X-API-Key',
                 max_bytes=MAX_BYTES,robot_id='R001'):
        if address[0]!='127.0.0.1':raise ValueError('Loopback binding required')
        if auth_header != 'X-API-Key' or not 0 < max_bytes <= MAX_BYTES:
            raise ValueError('Invalid confirmed authentication header or size limit')
        super().__init__(address,Handler)
        self.key,self.auth_header,self.max_bytes=key,auth_header,max_bytes
        self.robot_id=robot_id
        self.lock=Lock()
        self.db=sqlite3.connect(database,check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY,payload TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS images (id TEXT PRIMARY KEY,fingerprint TEXT,payload TEXT,raw BLOB)')
        self.db.commit()
        self.requests,self.session_creates=0,0
        self.failures=[]
        self.delay_after_store=0
        self.duplicate_body=True

    def server_close(self):
        super().server_close();self.db.close()

    def set_ocr_status(self,image_id,status):
        if status not in ('PENDING','PROCESSING','DONE','FAILED'):raise ValueError()
        with self.lock:
            row=self.db.execute('SELECT payload FROM images WHERE id=?',(image_id,)).fetchone()
            data=json.loads(row[0]);data['ocr_status']=status
            data['ocr_error']='Mock OCR failure' if status=='FAILED' else None
            data['ocr_completed_at']=now() if status in ('DONE','FAILED') else None
            data['book_count']=0 if status=='DONE' else None
            self.db.execute('UPDATE images SET payload=? WHERE id=?',(json.dumps(data),image_id));self.db.commit()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass

    def reply(self,status,body=None,mime='application/json'):
        data=body if isinstance(body,bytes) else json.dumps(body).encode() if body is not None else b''
        self.send_response(status);self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)));self.end_headers()
        try:self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):pass

    def read_body(self,limit):
        if self.headers.get('Transfer-Encoding'):raise ValueError()
        length=int(self.headers.get('Content-Length','0'))
        if not 0<length<=limit:raise ValueError()
        data=self.rfile.read(length)
        if len(data)!=length:raise ValueError()
        return data

    def do_GET(self):
        u=urlsplit(self.path);path=unquote(u.path)
        with self.server.lock:
            if path=='/health':return self.reply(200,dict(status='ok',database='ok',database_error=None))
            if path=='/scan-sessions':
                shelf=parse_qs(u.query).get('shelf_id',[None])[0]
                rows=[json.loads(r[0]) for r in self.server.db.execute('SELECT payload FROM sessions')]
                rows=[r for r in rows if shelf is None or r['shelf_id']==shelf]
                return self.reply(200,dict(items=rows,total=len(rows),limit=100,offset=0))
            match=re.fullmatch(r'/scan-sessions/([^/]+)(/images)?',path)
            if match:
                session_id,suffix=match.groups()
                row=self.server.db.execute('SELECT payload FROM sessions WHERE id=?',(session_id,)).fetchone()
                if not row:return self.reply(404,{})
                if not suffix:return self.reply(200,json.loads(row[0]))
                rows=[json.loads(r[0]) for r in self.server.db.execute('SELECT payload FROM images')]
                rows=[r for r in rows if r['scan_session_id']==session_id]
                return self.reply(200,sorted(rows,key=lambda r:(r['slot_id'],r['captured_at'])))
            match=re.fullmatch(r'/scan-images/([^/]+)(/file)?',path)
            if match:
                row=self.server.db.execute('SELECT payload,raw FROM images WHERE id=?',(match[1],)).fetchone()
                if not row:return self.reply(404,{})
                if match[2]:return self.reply(200,row[1],'image/png' if row[1].startswith(b'\x89PNG') else 'image/jpeg')
                return self.reply(200,json.loads(row[0]))
        self.reply(404,{})

    def do_POST(self):
        self.connection.settimeout(5)
        if self.headers.get(self.server.auth_header)!=self.server.key:return self.reply(401,{})
        u=urlsplit(self.path);path=unquote(u.path)
        try:
            with self.server.lock:
                if path=='/scan-sessions':
                    if self.headers.get('Content-Type')!='application/json':return self.reply(415,{})
                    data=json.loads(self.read_body(4096))
                    if (set(data)!= {'robot_id','shelf_id'} or not re.fullmatch(r'R\d{3,}',data['robot_id'])
                            or not re.fullmatch(r'[A-Z]-\d{2}',data['shelf_id'])):return self.reply(422,{})
                    if data['robot_id']!=self.server.robot_id:return self.reply(403,{})
                    session=dict(id='SCAN-'+uuid.uuid4().hex,**data,status='IN_PROGRESS',started_at=now(),finished_at=None,observation_count=0)
                    self.server.db.execute('INSERT INTO sessions VALUES (?,?)',(session['id'],json.dumps(session)))
                    self.server.db.commit();self.server.session_creates+=1
                    return self.reply(201,session)
                match=re.fullmatch(r'/scan-sessions/([^/]+)/(images|finish)',path)
                if not match:return self.reply(404,{})
                session_id,action=match.groups()
                row=self.server.db.execute('SELECT payload FROM sessions WHERE id=?',(session_id,)).fetchone()
                if not row:return self.reply(404,{})
                session=json.loads(row[0])
                if session['robot_id']!=self.server.robot_id:return self.reply(403,{})
                if action=='finish':
                    if self.headers.get('Content-Type')!='application/json':return self.reply(415,{})
                    data=json.loads(self.read_body(4096))
                    if set(data)!={'status'} or data['status'] not in ('COMPLETED','INCOMPLETE'):return self.reply(422,{})
                    # Mock-only policy: already-finished sessions cannot change terminal status.
                    if session['status']!='IN_PROGRESS' and session['status']!=data['status']:return self.reply(409,{})
                    session.update(status=data['status'],finished_at=session['finished_at'] or now())
                    self.server.db.execute('UPDATE sessions SET payload=? WHERE id=?',(json.dumps(session),session_id))
                    self.server.db.commit();return self.reply(200,session)
                meta=parse_qs(u.query)
                if (set(meta)-{'slot_id','captured_at','image_id'} or not {'slot_id','captured_at'}<=set(meta)
                        or any(len(v)!=1 for v in meta.values())):return self.reply(422,{})
                slot=meta['slot_id'][0];captured=meta['captured_at'][0]
                if not re.fullmatch(SLOT,slot):return self.reply(422,{})
                timestamp(captured)
                image_id=meta.get('image_id',['IMG-'+uuid.uuid4().hex])[0]
                if not re.fullmatch(IMAGE,image_id):return self.reply(422,{})
                mime=self.headers.get('Content-Type')
                if mime not in ('image/jpeg','image/png'):return self.reply(415,{})
                try:body=self.read_body(self.server.max_bytes)
                except ValueError:return self.reply(413,{})
                metadata={k:[v] for k,v in dict(scan_session_id=session_id,slot_id=slot,captured_at=captured,image_id=image_id).items()}
                fingerprint=hashlib.sha256(json.dumps(metadata,sort_keys=True).encode()+mime.encode()+body).hexdigest()
                self.server.requests+=1
                if self.server.failures:return self.reply(self.server.failures.pop(0),{})
                existing=self.server.db.execute('SELECT fingerprint,payload FROM images WHERE id=?',(image_id,)).fetchone()
                if existing:
                    saved=json.loads(existing[1])
                    if saved['scan_session_id']!=session_id or saved['slot_id']!=slot:
                        return self.reply(409,{'code':'DUPLICATE_REQUEST'})
                    duplicate = self.server.duplicate_body
                    return self.reply(200,duplicate if isinstance(duplicate,dict) else json.loads(existing[1]) if duplicate else None)
                if not slot.startswith(session['shelf_id']+'-'):return self.reply(422,{})
                if session['status']!='IN_PROGRESS':return self.reply(409,{})
                data=dict(id=image_id,scan_session_id=session_id,slot_id=slot,image_ref=image_id,
                          image_width=None,image_height=None,captured_at=captured,received_at=now(),
                          ocr_status='PENDING',ocr_error=None,book_count=None,ocr_completed_at=None,
                          image_url='/scan-images/'+image_id+'/file')
                self.server.db.execute('INSERT INTO images VALUES (?,?,?,?)',(image_id,fingerprint,json.dumps(data),body))
                self.server.db.commit()
                delay=self.server.delay_after_store;self.server.delay_after_store=0
            if delay:
                import time
                time.sleep(delay)
            self.reply(202,data)
        except (ValueError,KeyError,TypeError):self.reply(422,{})
        except (OSError,TimeoutError):pass


if __name__=='__main__':
    key=os.environ.get('HW_API_KEY')
    if not key:raise SystemExit('Set HW_API_KEY for local mock')
    Path('outputs').mkdir(exist_ok=True)
    with MockServer(('127.0.0.1',8766),key,'outputs/mock-openapi.sqlite3',
                    auth_header=os.environ.get('HW_AUTH_HEADER','X-API-Key'),
                    max_bytes=int(os.environ.get('HW_MAX_IMAGE_BYTES',str(MAX_BYTES))),
                    robot_id=os.environ.get('HW_MOCK_ROBOT_ID','R001')) as server:
        print('OpenAPI Mock: http://127.0.0.1:8766 (no real backend or AI)',flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
