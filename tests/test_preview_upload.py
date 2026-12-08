import concurrent.futures
import http.client
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
import uuid

import cv2
import numpy as np
from upload.client import Client
from upload.mock_server import MockServer
from upload.preview import Handler, Jobs, make_server, main
from camera.camera_preview import encode_preview

HARNESS = '''<!doctype html><meta charset="utf-8"><div id="result">RUNNING</div>
<iframe id="ui" src="/legacy"></iframe><script>
const frame=document.getElementById('ui');let phase=0;let tick=0;
frame.onload=()=>{const d=frame.contentDocument;if(d.getElementById('robot').value!=='R001'||d.getElementById('shelf').value!=='R-01'||d.getElementById('slot').value!=='R-01-01'){document.getElementById('result').textContent='FAIL defaults';return;}
const timer=setInterval(()=>{const text=d.getElementById('status').textContent;const ready=!d.getElementById('upload').disabled;const session=d.getElementById('sessionState').textContent;
if(phase===0&&!d.getElementById('start').disabled&&session==='COMPLETED'){phase=1;d.getElementById('start').click();}
else if(phase===1&&ready&&session==='IN_PROGRESS'){phase=2;d.getElementById('upload').click();d.getElementById('upload').click();}
else if(phase===2&&text.includes('전송 실패 또는 확인 대기')&&!d.getElementById('retry').disabled){phase=3;d.getElementById('retry').click();}
else if(phase===3&&ready&&text.includes('사진 저장 및 전송 성공')){phase=4;fetch('/mock-test/ocr-done').then(()=>d.getElementById('refresh').click());}
else if(phase===4&&ready&&d.getElementById('ocr').textContent.includes('OCR 완료')){phase=5;d.getElementById('finish').click();}
else if(phase===5&&!d.getElementById('start').disabled&&session==='COMPLETED'){document.getElementById('result').textContent='BROWSER_PASS';clearInterval(timer);}
if(++tick>1000){document.getElementById('result').textContent='FAIL '+phase+' '+text;clearInterval(timer);}
},50);};</script>'''



class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mock = MockServer(('127.0.0.1', 0), 'test-key')
        self.mt = Thread(target=self.mock.serve_forever); self.mt.start()
        self.client = Client('http://127.0.0.1:' + str(self.mock.server_port), 'test-key',
                             self.root / 'ledger.sqlite3', retries=2, sleep=lambda _: None)
        self.frame = np.full((1944, 2592, 3), 160, np.uint8)
        with patch('cv2.VideoCapture', side_effect=AssertionError('Camera prohibited')):
            self.web = make_server(self.frame, self.client, self.root / 'images', port=0,start_review=False)
        self.session = self.web.jobs.session_action('start', dict(robot_id='R001',shelf_id='R-01'))['session']['id']
        self.wt = Thread(target=self.web.serve_forever); self.wt.start()

    def tearDown(self):
        self.web.preview.close(); self.web.shutdown(); self.wt.join(); self.web.server_close()
        self.mock.shutdown(); self.mt.join(); self.mock.server_close()
        self.tmp.cleanup()

    def request(self, method, path, data=None, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.web.server_port, timeout=10)
        try:
            c.request(method, path, json.dumps(data) if data is not None else None,
                      headers or {'X-Camera-Capture':'1','Content-Type':'application/json'})
            r = c.getresponse(); return r.status, r.read()
        finally:
            c.close()

    def payload(self):
        return dict(image_id='IMG-'+uuid.uuid4().hex, scan_session_id=self.session, slot_id='R-01-01')

    def test_page_stream_save_and_full_resolution(self):
        status, page = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('촬영 및 전송'.encode(), page)
        c = http.client.HTTPConnection('127.0.0.1', self.web.server_port, timeout=5)
        c.request('GET', '/stream'); r = c.getresponse()
        self.assertIn('multipart/', r.getheader('Content-Type'))
        def stream_frame():
            self.assertEqual(r.readline(), b'--frame\r\n')
            headers = {}
            while True:
                line = r.readline()
                if line == b'\r\n':
                    break
                name, value = line.decode().split(':',1)
                headers[name.lower()] = value.strip()
            jpeg = r.read(int(headers['content-length']))
            self.assertEqual(r.read(2), b'\r\n')
            return jpeg
        first = stream_frame()
        changed = np.zeros_like(self.frame)
        self.web.preview.publish(changed, encode_preview(changed))
        second = stream_frame()
        self.assertNotEqual(first, second)
        self.assertEqual(cv2.imdecode(np.frombuffer(first,dtype=np.uint8),cv2.IMREAD_COLOR).shape[:2],(960,1280))
        c.close()
        status, body = self.request('POST', '/capture', {})
        job = json.loads(body)
        self.assertEqual((job['width'], job['height']), (2592,1944))
        decoded = cv2.imread(str(self.root / 'images' / job['file']))
        self.assertEqual(decoded.shape[:2], (1944,2592))
        self.assertEqual(self.mock.requests, 0)

    def test_failed_upload_retry_persistence_and_duplicate(self):
        data = self.payload(); self.mock.failures = [503]*3
        status, body = self.request('POST', '/upload', data)
        job = json.loads(body); self.assertEqual(job['state'], 'failed')
        image = self.root / 'images' / job['file']; original = image.read_bytes()
        # Simulate restart: reconstruct job manager from disk and a new preview frame.
        self.web.jobs = Jobs(self.web.preview, self.client, self.root / 'images')
        self.web.preview.publish(np.zeros_like(self.frame))
        status, body = self.request('POST', '/upload', {'image_id':data['image_id']})
        done = json.loads(body); self.assertEqual(done['state'],'uploaded')
        self.assertEqual(done['captured_at'],job['captured_at'])
        self.assertEqual(image.read_bytes(),original)
        import hashlib
        metadata = {k:[done[k]] for k in ('scan_session_id','slot_id','captured_at','image_id')}
        expected = hashlib.sha256(json.dumps(metadata,sort_keys=True).encode()+b'image/jpeg'+original).hexdigest()
        self.assertEqual(self.mock.db.execute('SELECT fingerprint FROM images').fetchone()[0], expected)
        self.request('POST','/upload',data)
        self.assertEqual(self.mock.requests,4)
        self.assertEqual(len([p for p in (self.root/'images').iterdir() if p.suffix in ('.jpg','.png')]),1)

    def test_test_image_entry_point_never_opens_camera(self):
        import os
        image = self.root / 'input.png'
        self.assertTrue(cv2.imwrite(str(image), self.frame))
        with patch.dict(os.environ, {'HW_BACKEND_URL': 'http://127.0.0.1:' + str(self.mock.server_port), 'HW_API_KEY':'test-key'}), \
             patch('sys.argv', ['preview', '--test-image', str(image), '--port','0','--directory',str(self.root/'cli')]), \
             patch('cv2.VideoCapture', side_effect=AssertionError('Camera prohibited')), \
             patch('upload.preview.time.sleep', side_effect=KeyboardInterrupt):
            main()
        self.assertEqual(self.mock.requests, 0)

    def test_validation_and_busy(self):
        self.assertEqual(self.request('POST','/upload', self.payload(), {'Content-Type':'application/json'})[0],403)
        bad=self.payload();bad['slot_id']=''
        self.assertEqual(self.request('POST','/upload',bad)[0],400)
        self.web.jobs.lock.acquire()
        try:self.assertEqual(self.request('POST','/upload',self.payload())[0],409)
        finally:self.web.jobs.lock.release()
        self.assertEqual(self.mock.requests,0)

    def test_concurrent_same_id(self):
        data=self.payload()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _:self.request('POST','/upload',data)[0], range(2)))
        self.assertTrue(all(s in (200,409) for s in results))
        self.assertEqual(self.mock.requests,1)

    def test_capture_failure_does_not_upload(self):
        self.web.preview.close()
        self.assertEqual(self.request('POST','/upload',self.payload())[0],503)
        self.assertEqual(self.mock.requests,0)

    @unittest.skipUnless(shutil.which('chromium'), 'Chromium required for real browser test')
    def test_browser_ui_failure_retry_to_mock(self):
        self.web.jobs.session_action('finish', {'status':'COMPLETED'})
        mock = self.mock
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path=='/mock-test/ocr-done':
                    ids = [r[0] for r in mock.db.execute('SELECT id FROM images')]
                    for image_id in ids: mock.set_ocr_status(image_id,'DONE')
                    inner.send_bytes(200,'application/json',b'{}')
                elif inner.path=='/stream':
                    inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                elif inner.path=='/browser-test':
                    inner.send_bytes(200,'text/html; charset=utf-8',HARNESS.encode())
                else:super().do_GET()
        self.web.RequestHandlerClass=BrowserHandler
        self.mock.failures=[503]*3
        import os
        import select
        import signal
        import time
        browser = subprocess.Popen(['bash','-c',
            'exec chromium --headless --no-sandbox --disable-gpu --disable-extensions '
            '--disable-background-networking --no-first-run --no-proxy-server --password-store=basic --use-mock-keychain '
            '--user-data-dir="$1" --remote-debugging-pipe 3<&0 4>&1',
            'browser-test', str(self.root/'browser')], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        buffer = b''
        serial = 0
        events=[]
        def command(method, params, session=None):
            nonlocal serial, buffer
            serial += 1
            message = dict(id=serial, method=method, params=params)
            if session:
                message['sessionId'] = session
            browser.stdin.write(json.dumps(message).encode() + b'\0')
            browser.stdin.flush()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if b'\0' in buffer:
                    raw, buffer = buffer.split(b'\0',1)
                    answer = json.loads(raw)
                    if answer.get('method'): events.append(answer)
                    if answer.get('id') == serial:
                        if 'error' in answer:
                            raise AssertionError(answer['error'])
                        return answer['result']
                elif select.select([browser.stdout],[],[],0.1)[0]:
                    data = os.read(browser.stdout.fileno(),65536)
                    if not data:
                        raise AssertionError('Browser disconnected')
                    buffer += data
            raise AssertionError('Browser command timed out: '+str(events[-8:])[-3500:])
        try:
            # Initialize the interactive harness once; navigating twice can create a session
            # in the first page before the second page starts waiting for COMPLETED.
            target = command('Target.createTarget', {'url':'about:blank'})
            session = command('Target.attachToTarget', {'targetId':target['targetId'],'flatten':True})['sessionId']
            command('Page.enable', {}, session)
            command('Page.navigate', {'url':'http://127.0.0.1:'+str(self.web.server_port)+'/browser-test'},session)
            deadline = time.monotonic() + 20
            text = ''
            while time.monotonic() < deadline:
                result = command('Runtime.evaluate', {'expression':"document.getElementById('result')?.textContent",'returnByValue':True},session)
                text = result.get('result',{}).get('value','')
                if text == 'BROWSER_PASS' or text.startswith('FAIL'):
                    break
                time.sleep(0.1)
            debug = command('Runtime.evaluate', {'expression':"JSON.stringify({phase:typeof phase==='undefined'?null:phase,url:location.href,ui:document.getElementById('ui')?.contentDocument?.body?.innerText,html:document.documentElement.outerHTML})",'returnByValue':True},session)
            self.assertEqual(text, 'BROWSER_PASS', str((result,debug))[:6000])
        finally:
            os.killpg(browser.pid, signal.SIGTERM)
            browser.communicate(timeout=10)
        self.assertEqual(self.mock.db.execute('SELECT COUNT(*) FROM images').fetchone()[0],1)
        self.assertEqual(self.mock.requests,4)
        self.assertEqual(len([p for p in (self.root/'images').iterdir() if p.suffix in ('.jpg','.png')]),1)


if __name__=='__main__':unittest.main()
