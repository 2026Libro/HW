"""Session indicator and transfer gating; isolated Mock and actual Chromium."""
import json
import os
import select
import shutil
import signal
import subprocess
import time
import unittest
from unittest.mock import patch

from upload.client import UploadError
from upload.preview import Handler
import test_preview_upload


class SessionUITests(unittest.TestCase):
    setUp=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown
    request=test_preview_upload.PreviewTests.request

    def test_status_probe_is_read_only_and_independent_of_upload_lock(self):
        initial=self.mock.session_creates
        self.web.jobs.lock.acquire()
        try:
            code,raw=self.request('GET','/session-state')
        finally:self.web.jobs.lock.release()
        result=json.loads(raw)
        self.assertEqual(code,200);self.assertTrue(result['connection']['available'])
        self.assertTrue(result['session_confirmed']);self.assertEqual(result['session']['id'],self.session)
        self.assertEqual(self.mock.session_creates,initial)

    def test_uncertain_creation_and_backend_failure_are_never_confirmed(self):
        self.web.jobs.session['uncertain']=True
        _,raw=self.request('GET','/session-state')
        self.assertFalse(json.loads(raw)['session_confirmed'])
        self.web.jobs.session['uncertain']=False
        with patch.object(self.web.session_connection.probe,'_request',side_effect=UploadError('HTTP 401',401)):
            for failure in range(1,4):
                self.web.session_connection.checked=0
                _,raw=self.request('GET','/session-state')
                self.assertEqual(json.loads(raw)['connection']['available'],failure<3)
        result=json.loads(raw)
        self.assertFalse(result['connection']['available']);self.assertEqual(result['connection']['http_status'],401)
        self.assertNotIn(self.client.key.encode(),raw)

    @unittest.skipUnless(shutil.which('chromium'),'Chromium required')
    def test_browser_no_session_creation_failure_success_disconnect_and_end(self):
        self.web.jobs.session=dict(session=None,uncertain=False)
        self.web.jobs.save_session()
        initial=self.mock.session_creates
        flags=dict(fail_create=True,health_down=False,status_down=False)
        actual_probe=self.web.session_connection.probe._request
        def probe(*args,**kwargs):
            if flags['health_down']:raise UploadError('HTTP 503',503)
            return actual_probe(*args,**kwargs)
        harness='''<!doctype html><meta charset="utf-8"><style>html,body{margin:0}iframe{border:0;width:100vw;height:100vh}#result{position:fixed;z-index:50;top:0;left:0}</style><span id="result">RUNNING</span><iframe id="ui" src="/legacy"></iframe><script>
        const f=document.getElementById('ui');f.onload=async()=>{const w=f.contentWindow,d=f.contentDocument;
        const pause=ms=>new Promise(r=>setTimeout(r,ms));const check=(v,m)=>{if(!v)throw Error(m);};
        async function wait(test){for(let i=0;i<250;i++){if(test())return;await pause(80);}throw Error('Timeout '+d.getElementById('sessionBannerText').textContent);}
        const state=()=>d.getElementById('sessionBanner').dataset.state;
        try{
        await wait(()=>state()==='idle'&&!d.getElementById('sessionStartTop').disabled);
        check(d.getElementById('upload').disabled,'upload before session');
        check(d.getElementById('sessionStartTop').classList.contains('start-required'),'start not emphasized');
        check(d.getElementById('sessionBannerId').textContent==='—','invented initial ID');
        d.getElementById('sessionStartTop').click();await pause(120);
        check(state()==='checking'&&d.getElementById('upload').disabled,'optimistic creation success');
        await wait(()=>state()==='idle'&&!d.getElementById('sessionStartTop').disabled);
        check(d.getElementById('sessionBannerId').textContent==='—','failed creation marked active');
        await fetch('/session-ui-test/create-ok');d.getElementById('sessionStartTop').click();
        await wait(()=>state()==='active'&&!d.getElementById('upload').disabled);
        const id=d.getElementById('sessionBannerId').textContent;
        check(id.startsWith('SCAN-'),'server ID missing');
        check(d.getElementById('sessionBannerStarted').textContent!=='—','start time missing');
        await fetch('/session-ui-test/health-down');
        await wait(()=>state()==='checking'&&d.getElementById('upload').disabled);
        check(d.getElementById('sessionBannerId').textContent===id,'lost last known ID');
        await fetch('/session-ui-test/health-up');await wait(()=>state()==='active'&&!d.getElementById('upload').disabled);
        await fetch('/session-ui-test/status-down');await wait(()=>state()==='checking'&&d.getElementById('upload').disabled);
        await fetch('/session-ui-test/status-up');await wait(()=>state()==='active'&&!d.getElementById('upload').disabled);
        // Simulate a black-holed tunnel: camera fetch never resolves until aborted.
        const originalFetch=w.fetch.bind(w);let held=0,maxHeld=0;
        w.fetch=(url,options={})=>{
          if(url==='/camera-status')return new Promise((resolve,reject)=>{
            held++;maxHeld=Math.max(maxHeld,held);
            options.signal.addEventListener('abort',()=>{held--;reject(new w.DOMException('aborted','AbortError'));},{once:true});
          });
          if(url==='/session-state'||url==='/session-status')return Promise.reject(new TypeError('Failed to fetch'));
          return originalFetch(url,options);
        };
        await wait(()=>state()==='checking'&&d.getElementById('upload').disabled);
        await pause(6500);check(maxHeld===1,'overlapping hung camera requests');
        check(d.getElementById('cameraState').textContent.includes('복구'),'camera outage not shown');
        w.fetch=originalFetch;
        await wait(()=>state()==='active'&&!d.getElementById('upload').disabled&&d.getElementById('cameraState').textContent.includes('실시간'));
        check(d.getElementById('sessionBannerId').textContent===id,'session changed after tunnel recovery');
        d.getElementById('finish').click();await wait(()=>state()==='ended'&&!d.getElementById('sessionStartTop').disabled);
        check(d.getElementById('upload').disabled&&d.getElementById('manualSend').disabled,'ended transfer enabled');
        check(d.getElementById('sessionStartTop').classList.contains('start-required'),'ended start not emphasized');
        check(d.getElementById('sessionBannerId').textContent===id,'ended ID lost');
        const banner=d.getElementById('sessionBanner').getBoundingClientRect();
        check(banner.top>=0&&banner.bottom<=w.innerHeight,'banner offscreen');
        check(d.getElementById('finish').getBoundingClientRect().bottom<=w.innerHeight,'finish offscreen');
        document.getElementById('result').textContent='SESSION_UI_PASS';
        }catch(e){document.getElementById('result').textContent='FAIL '+e.message;}};</script>'''
        class BrowserHandler(Handler):
            def do_GET(inner):
                route=inner.path
                if route=='/session-ui-test':return inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                if route=='/stream':return inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                actions={'/session-ui-test/create-ok':('fail_create',False),'/session-ui-test/health-down':('health_down',True),'/session-ui-test/health-up':('health_down',False),'/session-ui-test/status-down':('status_down',True),'/session-ui-test/status-up':('status_down',False)}
                if route in actions:
                    name,value=actions[route];flags[name]=value;inner.server.session_connection.checked=0
                    return inner.send_bytes(200,'application/json',b'{}')
                # Accelerate the health cache clock in this browser workflow only.
                # The production 10-second cache is verified in ConnectionTests.
                if route=='/session-state':inner.server.session_connection.checked=0
                if route=='/session-state' and flags['status_down']:
                    return inner.send_bytes(503,'application/json',b'{}')
                return super().do_GET()
            def do_POST(inner):
                if inner.path=='/session-start':
                    time.sleep(.6)
                    if flags['fail_create']:
                        return inner.send_bytes(502,'application/json',json.dumps({'error':'Session creation rejected'}).encode())
                return super().do_POST()
        self.web.RequestHandlerClass=BrowserHandler
        with patch.object(self.web.session_connection.probe,'_request',side_effect=probe):
            self.run_browser(harness)
        self.assertEqual(self.mock.session_creates,initial+1)
        self.assertEqual(self.mock.requests,0)

    def run_browser(self,harness):
        browser=subprocess.Popen(['bash','-c',
            'exec chromium --headless --no-sandbox --disable-gpu --disable-extensions --disable-background-networking --no-first-run --no-proxy-server --password-store=basic --use-mock-keychain --user-data-dir="$1" --remote-debugging-pipe 3<&0 4>&1',
            'session-ui',str(self.root/'browser')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
        buffer=b'';serial=0
        def command(method,params,session=None):
            nonlocal buffer,serial
            serial+=1;msg=dict(id=serial,method=method,params=params)
            if session:msg['sessionId']=session
            browser.stdin.write(json.dumps(msg).encode()+b'\0');browser.stdin.flush();deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                if b'\0' in buffer:
                    raw,buffer=buffer.split(b'\0',1);answer=json.loads(raw)
                    if answer.get('id')==serial:
                        if 'error' in answer:raise AssertionError(answer['error'])
                        return answer['result']
                elif select.select([browser.stdout],[],[],.1)[0]:buffer+=os.read(browser.stdout.fileno(),65536)
            raise AssertionError('Browser command timeout')
        try:
            url='http://127.0.0.1:'+str(self.web.server_port)+'/session-ui-test'
            target=command('Target.createTarget',{'url':url})
            session=command('Target.attachToTarget',{'targetId':target['targetId'],'flatten':True})['sessionId']
            command('Page.enable',{},session)
            command('Emulation.setDeviceMetricsOverride',{'width':1366,'height':768,'deviceScaleFactor':1,'mobile':False},session)
            deadline=time.monotonic()+40;text=''
            while time.monotonic()<deadline:
                result=command('Runtime.evaluate',{'expression':"document.getElementById('result')?.textContent",'returnByValue':True},session)
                text=result.get('result',{}).get('value','')
                if text=='SESSION_UI_PASS' or text.startswith('FAIL'):break
                time.sleep(.1)
            self.assertEqual(text,'SESSION_UI_PASS')
        finally:
            os.killpg(browser.pid,signal.SIGTERM);browser.communicate(timeout=10)


if __name__=='__main__':unittest.main(verbosity=2)
