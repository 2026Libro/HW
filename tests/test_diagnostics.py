"""Receipt-based upload diagnostics; no real credentials, camera or remote server."""
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch
from upload.client import UploadError
import test_preview_upload


class DiagnosticsTests(unittest.TestCase):
    setUp = test_preview_upload.PreviewTests.setUp
    tearDown = test_preview_upload.PreviewTests.tearDown
    request = test_preview_upload.PreviewTests.request
    payload = test_preview_upload.PreviewTests.payload

    def test_saved_only_never_calls_ai_and_has_thumbnail(self):
        _, raw = self.request('POST','/capture',{})
        job=json.loads(raw)
        self.assertTrue(job['capture_ok']);self.assertTrue(job['saved_ok'])
        self.assertEqual(job['state'],'saved');self.assertEqual(self.mock.requests,0)
        status, image = self.request('GET','/jobs/'+job['image_id']+'/thumbnail')
        self.assertEqual(status,200);self.assertTrue(image.startswith(b'\xff\xd8'))
        status,_=self.request('GET','/jobs/../../etc/passwd/thumbnail');self.assertEqual(status,404)

    def test_failure_persists_http_detail_and_retry_keeps_original(self):
        data=self.payload()
        with patch.object(self.client,'upload',side_effect=UploadError('HTTP 401',401,1,'Invalid API key')):
            _,raw=self.request('POST','/upload',data)
        failed=json.loads(raw);self.assertEqual(failed['state'],'failed')
        self.assertEqual(failed['http_status'],401);self.assertIn('인증',failed['error']['message'])
        self.assertEqual(failed['error']['detail'],'Invalid API key');self.assertEqual(failed['failure_count'],1)
        image=(self.root/'images'/failed['file']).read_bytes()
        _,raw=self.request('POST','/upload',dict(image_id=data['image_id']))
        accepted=json.loads(raw);self.assertEqual(accepted['state'],'uploaded')
        self.assertEqual(accepted['http_status'],202);self.assertTrue(accepted['transferred_at'])
        self.assertEqual(accepted['failure_count'],1)
        self.assertEqual([e['outcome'] for e in accepted['events']],['failed','accepted'])
        self.assertEqual((self.root/'images'/accepted['file']).read_bytes(),image)

    def test_arbitrary_http_200_without_image_ack_is_not_success(self):
        with patch.object(self.client,'upload',return_value=dict(http_status=200,image={'success':True})):
            _,raw=self.request('POST','/upload',self.payload())
        failed=json.loads(raw);self.assertEqual(failed['state'],'failed')
        self.assertNotIn('backend_image',failed)

    def test_pending_phase_observable_before_server_reply(self):
        entered=threading.Event();release=threading.Event();result=[]
        actual=self.client.upload
        def delayed(*args):
            entered.set();release.wait(5);return actual(*args)
        data=self.payload()
        with patch.object(self.client,'upload',side_effect=delayed):
            worker=threading.Thread(target=lambda:result.append(self.request('POST','/upload',data)))
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                _,raw=self.request('GET','/jobs')
                job=next(j for j in json.loads(raw) if j['image_id']==data['image_id'])
                self.assertEqual(job['transfer_state'],'uploading');self.assertEqual(job['state'],'pending')
                self.assertTrue(job['local_file_exists']);self.assertNotIn('http_status',job)
            finally:release.set();worker.join(10)
        self.assertEqual(json.loads(result[0][1])['http_status'],202)

    def test_cached_receipt_contains_original_http_code_and_time(self):
        data=self.payload()
        _,raw=self.request('POST','/upload',data);job=json.loads(raw)
        receipt=self.client.upload(self.root/'images'/job['file'],job['scan_session_id'],job['slot_id'],job['captured_at'],job['image_id'])
        self.assertEqual(receipt['http_status'],202);self.assertEqual(receipt['acknowledgement_source'],'ledger')
        self.assertEqual(receipt['accepted_at'],job['transferred_at']);self.assertEqual(self.mock.requests,1)

    def test_key_is_redacted_from_server_error(self):
        from upload.mock_server import Handler
        original=Handler.do_POST
        def unauthorized(handler):handler.reply(401,dict(detail='API key: '+self.client.key))
        with patch.object(Handler,'do_POST',unauthorized):
            _,raw=self.request('POST','/upload',self.payload())
        self.assertNotIn(self.client.key.encode(),raw)
        failed=json.loads(raw)
        text=(self.root/'images'/(failed['image_id']+'.json')).read_text()
        self.assertNotIn(self.client.key,text);self.assertIn('REDACTED',text)
        self.assertEqual(failed['http_status'],401)

    def test_closed_session_blocks_new_upload(self):
        self.web.jobs.session_action('finish',dict(status='COMPLETED'))
        code,raw=self.request('POST','/upload',self.payload())
        self.assertEqual(code,400);self.assertIn('종료된 세션',raw.decode())
        self.assertEqual(self.mock.requests,0)

    @unittest.skipUnless(__import__('shutil').which('chromium'), 'Chromium required')
    def test_browser_failure_retry_metrics_thumbnail_beep_and_layout(self):
        import base64
        import os
        import select
        import signal
        import subprocess
        import time
        from upload.preview import Handler
        self.mock.failures=[503]*3
        harness = """<!doctype html><meta charset="utf-8"><style>html,body{margin:0}iframe{border:0;width:100vw;height:100vh}#result{position:fixed;top:0;left:0;z-index:5}</style><span id="result">RUNNING</span><iframe id="ui" src="/legacy"></iframe><script>
        const f=document.getElementById('ui');f.onload=async()=>{const w=f.contentWindow,d=f.contentDocument;
        const pause=()=>new Promise(r=>setTimeout(r,60));
        async function wait(test){for(let i=0;i<300;i++){if(test())return;await pause();}throw Error('Timeout: '+d.getElementById('status').textContent);}
        const check=(v,t)=>{if(!v)throw Error(t);};
        try{
        await wait(()=>d.getElementById('scan').value.length>0&&!d.getElementById('upload').disabled);
        w.eval("window.beepCount=0; audioContext={state:'running',currentTime:0,destination:{},resume:()=>Promise.resolve(),createOscillator:()=>({frequency:{},connect(){},start(){window.beepCount++},stop(){}}),createGain:()=>({gain:{setValueAtTime(){},exponentialRampToValueAtTime(){}},connect(){}})};");
        d.getElementById('upload').click();
        await wait(()=>d.getElementById('status').textContent.includes('전송 실패 또는 확인 대기')&&!d.getElementById('upload').disabled);
        check(d.getElementById('captureCount').textContent==='1','capture count');
        check(d.getElementById('acceptedCount').textContent==='0','false success count');
        check(d.getElementById('failedCount').textContent==='1','failure count');
        check(d.getElementById('status').textContent.includes('503'),'HTTP error missing');
        check(w.beepCount===0,'failure beep');
        d.getElementById('retry').click();
        await wait(()=>d.getElementById('acceptedCount').textContent==='1'&&!d.getElementById('upload').disabled);
        await wait(()=>d.getElementById('lastThumbnail').naturalWidth>0);
        check(d.getElementById('failedCount').textContent==='1','lost historical failure count');
        check(d.getElementById('captureCount').textContent==='1','retry recaptured');
        check(d.getElementById('status').textContent.includes('HTTP 202'),'receipt status missing');
        check(d.getElementById('status').dataset.tone==='success','success color');
        check(d.getElementById('lastImageId').textContent.startsWith('IMG-'),'last ID missing');
        check(d.getElementById('lastTransferredAt').textContent!=='접수 미확인','last transfer time missing');
        check(w.beepCount===1,'success beep count');
        check(w.eval("verified({state:'uploaded',http_status:200,backend_image:{success:true}})")===false,'fake receipt accepted');
        const p=d.getElementById('preview').getBoundingClientRect(),b=d.getElementById('upload').getBoundingClientRect();
        check(p.right<b.left,'left/right layout changed');
        check(d.getElementById('finish').getBoundingClientRect().bottom<=w.innerHeight,'finish offscreen');
        document.getElementById('result').textContent='DIAGNOSTICS_PASS';
        }catch(e){document.getElementById('result').textContent='FAIL '+e.message;}};
        </script>"""
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path=='/diagnostics-browser-test':inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                elif inner.path=='/stream':inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                else:super().do_GET()
        self.web.RequestHandlerClass=BrowserHandler
        browser=subprocess.Popen(['bash','-c',
            'exec chromium --headless --no-sandbox --disable-gpu --disable-extensions --disable-background-networking --no-first-run --no-proxy-server --password-store=basic --use-mock-keychain --user-data-dir="$1" --remote-debugging-pipe 3<&0 4>&1',
            'diagnostics-browser',str(self.root/'browser')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
        buffer=b'';serial=0
        def command(method,params,session=None):
            nonlocal buffer,serial
            serial+=1;msg=dict(id=serial,method=method,params=params)
            if session:msg['sessionId']=session
            browser.stdin.write(json.dumps(msg).encode()+b'\0');browser.stdin.flush()
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                if b'\0' in buffer:
                    raw,buffer=buffer.split(b'\0',1);answer=json.loads(raw)
                    if answer.get('id')==serial:
                        if 'error' in answer:raise AssertionError(answer['error'])
                        return answer['result']
                elif select.select([browser.stdout],[],[],.1)[0]:buffer+=os.read(browser.stdout.fileno(),65536)
            raise AssertionError('Browser command timeout')
        try:
            url='http://127.0.0.1:'+str(self.web.server_port)+'/diagnostics-browser-test'
            target=command('Target.createTarget',{'url':url})
            session=command('Target.attachToTarget',{'targetId':target['targetId'],'flatten':True})['sessionId']
            command('Page.enable',{},session)
            command('Emulation.setDeviceMetricsOverride',{'width':1366,'height':768,'deviceScaleFactor':1,'mobile':False},session)
            deadline=time.monotonic()+25;text=''
            while time.monotonic()<deadline:
                result=command('Runtime.evaluate',{'expression':"document.getElementById('result')?.textContent",'returnByValue':True},session)
                text=result.get('result',{}).get('value','')
                if text=='DIAGNOSTICS_PASS' or text.startswith('FAIL'):break
                time.sleep(.1)
            self.assertEqual(text,'DIAGNOSTICS_PASS')
            self.assertEqual(self.mock.requests,4)
        finally:
            os.killpg(browser.pid,signal.SIGTERM);browser.communicate(timeout=10)


if __name__=='__main__':unittest.main(verbosity=2)
