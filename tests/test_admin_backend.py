"""Admin backend proxy and browser connection tolerance."""
import json
import shutil
import unittest
from upload.preview import Handler
import test_preview_upload
import test_session_ui


class AdminBackendTests(unittest.TestCase):
    setUp=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown
    request=test_preview_upload.PreviewTests.request
    run_browser=test_session_ui.SessionUITests.run_browser

    def test_admin_page_and_allowlisted_backend_proxy(self):
        code,page=self.request('GET','/admin')
        self.assertEqual(code,200);self.assertNotIn(self.client.key.encode(),page)
        code,raw=self.request('GET','/admin-api/health')
        self.assertEqual(code,200);self.assertEqual(json.loads(raw)['status'],'ok')
        self.assertEqual(self.request('GET','/admin-api/private')[0],404)
        self.assertEqual(self.request('GET','/admin-api/health?x=%2F')[0],404)

    @unittest.skipUnless(shutil.which('chromium'),'Chromium required')
    def test_admin_session_failure_streak_timeout_and_recovery(self):
        harness='''<!doctype html><span id="result">RUNNING</span><iframe id="ui" src="/admin"></iframe><script>
const f=document.getElementById('ui');f.onload=async()=>{
 const w=f.contentWindow,check=(ok,msg)=>{if(!ok)throw Error(msg)};
 try{
  for(let i=0;i<100&&w.eval('sessionPolling');i++)await new Promise(r=>setTimeout(r,30));
  w.eval('HW.connection={available:true};sessionFailures=0');
  let timeout=0;const timer=w.setTimeout.bind(w);w.setTimeout=(fn,ms,...args)=>{if(ms===30000)timeout=ms;return timer(fn,ms,...args)};
  w.fetch=async()=>{throw Error('temporary timeout')};
  for(let i=1;i<=3;i++){await w.pollSession();check(w.eval('HW.connection.available')===(i<3),'failure streak '+i)}
  check(timeout===30000,'session timeout');
  w.fetch=async()=>({ok:true,json:async()=>({session:null,session_confirmed:false,connection:{available:true}})});
  await w.pollSession();check(w.eval('sessionFailures')===0&&w.eval('HW.connection.available'),'recovery');
  let release;w.fetch=()=>new Promise(r=>{release=r});const pending=w.pollSession();
  await w.pollSession();check(w.eval('sessionFailures')===0,'overlapping poll');
  release({ok:true,json:async()=>({session:null,connection:{available:true}})});await pending;
  document.getElementById('result').textContent='SESSION_UI_PASS';
 }catch(e){document.getElementById('result').textContent='FAIL '+e.message}
};</script>'''
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path=='/session-ui-test':return inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                return super().do_GET()
        self.web.RequestHandlerClass=BrowserHandler
        self.run_browser(harness)
