import base64
import json
import os
from pathlib import Path
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import cv2
import numpy as np
import test_upload
import test_preview_upload as browser_tests
from upload.preview import make_server, main, Jobs
from upload.client import MAX_BYTES

class ManualTests(unittest.TestCase):
    make_client=test_upload.UploadTests.make_client
    request=browser_tests.PreviewTests.request
    def setUp(self):
        test_upload.UploadTests.setUp(self)
        self.mock=self.server
        with patch('cv2.VideoCapture',side_effect=AssertionError('Camera prohibited')):
            self.web=make_server(None,self.client,self.root/'images',port=0,mode='수동 이미지 전송 모드',start_review=False)
        self.web.jobs.session_action('resume',dict(session_id=self.session,robot_id='R001',shelf_id='R-01'))
        self.wt=Thread(target=self.web.serve_forever);self.wt.start()
    def tearDown(self):
        self.web.shutdown();self.wt.join();self.web.server_close()
        test_upload.UploadTests.tearDown(self)
    def send_file(self,body=None,image_id='IMG-manual',mime='image/png',captured='2026-12-01T16:00:00+09:00',extra_headers=None):
        import http.client
        q=urlencode(dict(image_id=image_id,scan_session_id=self.session,slot_id='R-01-01',captured_at=captured))
        c=http.client.HTTPConnection('127.0.0.1',self.web.server_port,timeout=20)
        try:
            headers={'X-Camera-Capture':'1','Content-Type':mime};headers.update(extra_headers or {})
            c.request('POST','/manual-upload?'+q,self.image.read_bytes() if body is None else body,headers)
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()
    def test_png_jpeg_exact_bytes_and_ocr(self):
        for ext,mime in (('.png','image/png'),('.jpg','image/jpeg')):
            ok,data=cv2.imencode(ext,np.zeros((40,60,3),np.uint8));self.assertTrue(ok)
            status,job=self.send_file(data.tobytes(),image_id='IMG-'+ext[1:],mime=mime)
            self.assertEqual(status,200);self.assertEqual(job['state'],'uploaded');self.assertEqual(job['http_status'],202)
            self.assertEqual((job['width'],job['height']),(60,40))
            self.assertEqual((self.root/'images'/job['file']).read_bytes(),data.tobytes())
            self.assertEqual(self.mock.db.execute('SELECT raw FROM images WHERE id=?',(job['image_id'],)).fetchone()[0],data.tobytes())
        self.mock.set_ocr_status('IMG-png','DONE')
        status,raw=self.request('POST','/session-status',{})
        self.assertIn('DONE',raw.decode());self.assertNotIn('local-test-key',raw.decode())
    def test_invalid_inputs_and_size(self):
        for body,mime,stamp in ((b'bad','image/png','2026-12-01T16:00:00Z'),(b'\x89PNG\r\n\x1a\nIEND\xaeB`\x82','image/png','2026-12-01T16:00:00Z'),(self.image.read_bytes(),'image/jpeg','2026-12-01T16:00:00Z'),(self.image.read_bytes(),'image/png','2026-12-01T16:00:00')):
            self.assertEqual(self.send_file(body,mime=mime,captured=stamp)[0],400)
        self.assertEqual(self.send_file(b'x',extra_headers={'Content-Length':str(MAX_BYTES+1)})[0],413)
        self.assertEqual(self.mock.requests,0)
        self.assertEqual(list((self.root/'images').glob('*.png')),[])
    def test_exact_size_boundary(self):
        ok,jpeg=cv2.imencode('.jpg',np.zeros((16,16,3),np.uint8));raw=jpeg.tobytes();raw=raw[:-2]+b'0'*(MAX_BYTES-len(raw))+raw[-2:]
        self.assertEqual(len(raw),MAX_BYTES)
        self.assertEqual(self.send_file(raw,mime='image/jpeg')[1]['state'],'uploaded')
    def test_retry_rebind_and_restart(self):
        self.mock.failures=[503]*3
        _,job=self.send_file();self.assertEqual(job['state'],'failed')
        self.web.jobs=Jobs(None,self.client,self.root/'images')
        self.assertEqual(self.send_file(captured='2026-12-02T16:00:00+09:00')[0],400)
        ok,changed=cv2.imencode('.png',np.ones((16,16,3),np.uint8)*255)
        self.assertTrue(ok)
        self.assertEqual(self.send_file(changed.tobytes())[0],400)
        status,raw=self.request('POST','/upload',{'image_id':'IMG-manual'})
        self.assertEqual(json.loads(raw)['state'],'uploaded')
        count=self.mock.requests
        self.assertEqual(self.send_file()[1]['state'],'uploaded');self.assertEqual(self.mock.requests,count)
        self.assertEqual(self.request('POST','/upload',{'image_id':'IMG-manual','slot_id':'R-01-02'})[0],400)
    def test_manual_page_no_stream_or_capture(self):
        status,page=self.request('GET','/legacy');self.assertEqual(status,200)
        self.assertIn(b'const manualMode=true',page)
        self.assertNotIn(b'local-test-key',page)
        self.assertEqual(self.request('GET','/stream')[0],404)
        self.assertEqual(self.request('POST','/capture',{})[0],400)
    def test_manual_entry_never_opens_camera(self):
        with patch.dict(os.environ,HW_BACKEND_URL=self.url,HW_API_KEY='local-test-key'),patch('sys.argv',['preview','--manual','--port','0','--directory',str(self.root/'entry')]),patch('cv2.VideoCapture',side_effect=AssertionError('Camera prohibited')),patch('upload.preview.time.sleep',side_effect=KeyboardInterrupt):
            main()
        self.assertEqual(self.mock.requests,0)
    @unittest.skipUnless(browser_tests.shutil.which('chromium'),'Chromium required')
    def test_browser_manual_select_preview_retry_ocr_finish(self):
        encoded=base64.b64encode(self.image.read_bytes()).decode()
        harness=browser_tests.HARNESS
        # Exercise actual file input, preview, and manual upload button.
        harness=harness.replace("phase=2;d.getElementById('upload').click();d.getElementById('upload').click();", "phase=2;const bytes=Uint8Array.from(atob('"+encoded+"'),c=>c.charCodeAt(0));const dt=new DataTransfer();dt.items.add(new File([bytes],'books.png',{type:'image/png'}));d.getElementById('file').files=dt.files;d.getElementById('file').dispatchEvent(new Event('change'));d.getElementById('capturedAt').value='2026-12-01T16:00:00+09:00';setTimeout(()=>{if(d.getElementById('selectedPreview').naturalWidth===0){document.getElementById('result').textContent='FAIL preview';return;}d.getElementById('manualSend').click();},100);")
        with patch.object(browser_tests,'HARNESS',harness),patch('cv2.VideoCapture',side_effect=AssertionError('Camera prohibited')):
            browser_tests.PreviewTests.test_browser_ui_failure_retry_to_mock(self)
        self.assertEqual(self.mock.db.execute('SELECT raw FROM images').fetchone()[0],self.image.read_bytes())
