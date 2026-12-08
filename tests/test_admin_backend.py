"""Admin backend proxy and browser connection tolerance."""
import json
import shutil
import unittest
from upload.preview import Handler
import test_preview_upload
import test_session_ui
import test_ai_review_live
from urllib.parse import urlsplit


class AdminBackendTests(unittest.TestCase):
    setUp=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown
    request=test_preview_upload.PreviewTests.request
    run_browser=test_session_ui.SessionUITests.run_browser

    def test_admin_page_and_allowlisted_backend_proxy(self):
        code,page=self.request('GET','/admin')
        self.assertEqual(code,200);self.assertNotIn(self.client.key.encode(),page)
        self.assertEqual(self.request('GET','/')[1],page)
        self.assertEqual(self.request('GET','/?from=launcher')[1],page)
        code,legacy=self.request('GET','/legacy')
        self.assertEqual(code,200);self.assertIn(b'id="sessionBanner"',legacy)
        self.assertNotEqual(legacy,page)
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


@unittest.skipUnless(shutil.which('chromium'),'Chromium required')
class AdminWorkflowTests(unittest.TestCase):
    setUpBase=test_ai_review_live.LiveReviewTests.setUpBase
    setUp=test_ai_review_live.LiveReviewTests.setUp
    tearDown=test_ai_review_live.LiveReviewTests.tearDown
    run_browser=test_session_ui.SessionUITests.run_browser
    plan=test_ai_review_live.LiveReviewTests.plan

    def test_default_admin_capture_analysis_recapture_retry_and_finish(self):
        outer=self
        backend=self.mock.RequestHandlerClass
        class AdminMock(backend):
            def do_GET(inner):
                path=urlsplit(inner.path).path
                if path.endswith('/rescan-requests'):
                    rows=inner.server.db.execute('SELECT payload FROM images').fetchall()
                    requests=[]
                    for row in rows:
                        image=json.loads(row[0])
                        if image['id'] in outer.plans:
                            requests.append(dict(id=1,request_id='RESCAN-001',slot_id='R-01-01',
                                source_image_id=image['id'],status='REQUESTED',attempt=1,
                                raw=dict(normalized_bbox=[.2,.1,.25,.6],target_anchors=['A001'])))
                    return inner.reply(200,requests)
                if path.endswith('/merge-results'):return inner.reply(200,[])
                if path in ('/tasks','/verifications'):return inner.reply(200,dict(items=[],total=0))
                return super().do_GET()
        self.mock.RequestHandlerClass=AdminMock
        harness='''<!doctype html><span id="result">RUNNING</span><iframe id="ui" src="/"></iframe><script>
const f=document.getElementById('ui');f.onload=async()=>{
 const w=f.contentWindow,d=f.contentDocument,pause=ms=>new Promise(r=>setTimeout(r,ms));
 const check=(ok,msg)=>{if(!ok)throw Error(msg)};
 async function wait(fn){for(let i=0;i<250;i++){if(fn())return;await pause(60)}throw Error('wait '+d.getElementById('jobLine').textContent)}
 try{
  await wait(()=>!d.getElementById('btnShoot').disabled);
  check(d.title==='Libro 촬영 관리자','default page');
  await wait(()=>d.querySelector('.cam')?.naturalWidth>0);
  check(d.getElementById('tabRet').hidden,'retrieval must stay hidden');
  await fetch('/admin-test/fail-next');await w.shoot();
  check(w.eval('!!HW.pending'),'failed upload lost pending ID');
  await w.retry();check(w.eval('!HW.pending'),'retry not accepted');
  await fetch('/admin-test/analyze');
  // Refresh through the actual polling path, including backend proxy and analysis cache.
  w.refreshNow();await wait(()=>d.getElementById('list').textContent.includes('실제 필드 테스트 후보'));
  w.setTab('rescan');await wait(()=>!!d.querySelector('[data-recap]'));
  await w.recapture(1);check(w.eval('!HW.pending'),'recapture not accepted');
  w.confirm=()=>true;d.getElementById('btnFinish').click();
  await wait(()=>d.getElementById('sessBadge').textContent==='세션 종료됨');
  check(d.getElementById('btnShoot').disabled,'ended session allows shoot');
  document.getElementById('result').textContent='SESSION_UI_PASS';
 }catch(e){document.getElementById('result').textContent='FAIL '+e.message}
};</script>'''
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path=='/session-ui-test':return inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                if inner.path=='/stream':return inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                if inner.path=='/admin-test/fail-next':
                    outer.mock.failures=[503]*3
                    return inner.send_bytes(200,'application/json',b'{}')
                if inner.path=='/admin-test/analyze':
                    root=outer.web.jobs.records()[0]['image_id']
                    outer.plan(root,ids=('RESCAN-001',))
                    outer.mock.set_ocr_status(root,'DONE')
                    with outer.mock.lock:
                        row=outer.mock.db.execute('SELECT payload FROM images WHERE id=?',(root,)).fetchone()
                        image=json.loads(row[0]);image.update(capture_round=1,parent_image_id=None)
                        outer.mock.db.execute('UPDATE images SET payload=? WHERE id=?',(json.dumps(image),root))
                        outer.mock.db.commit()
                    outer.review.due.clear();outer.review.poll_once()
                    return inner.send_bytes(200,'application/json',b'{}')
                return super().do_GET()
        self.web.RequestHandlerClass=BrowserHandler
        self.run_browser(harness)
        self.assertEqual(self.mock.requests,5)  # Three failed attempts, retry, new recapture.
        jobs=self.web.jobs.records()
        self.assertEqual(len(jobs),2)
        self.assertTrue(all(j['state']=='uploaded' for j in jobs))
        child=next(j for j in jobs if j.get('review_link'))
        self.assertEqual(child['review_link']['capture_round'],2)
        self.assertEqual(self.web.jobs.session['session']['status'],'COMPLETED')
