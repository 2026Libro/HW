"""Stage layouts use existing API state and never execute hardware/transfer actions."""
import json
import shutil
import unittest
from upload.preview import Handler
import test_ai_review_live
import test_session_ui


@unittest.skipUnless(shutil.which('chromium'),'Chromium required')
class WorkflowUITests(unittest.TestCase):
    setUpBase=test_ai_review_live.LiveReviewTests.setUpBase
    setUp=test_ai_review_live.LiveReviewTests.setUp
    tearDown=test_ai_review_live.LiveReviewTests.tearDown
    request=test_ai_review_live.LiveReviewTests.request
    seed=test_ai_review_live.LiveReviewTests.seed
    tick=test_ai_review_live.LiveReviewTests.tick
    plan=test_ai_review_live.LiveReviewTests.plan
    run_browser=test_session_ui.SessionUITests.run_browser

    def test_real_api_states_manual_views_resolutions_missing_data_and_legacy(self):
        self.seed();self.tick();outer=self;before=self.mock.requests;created=self.mock.session_creates
        harness='''<!doctype html><meta charset="utf-8"><style>html,body{margin:0}iframe{border:0;width:100vw;height:100vh}</style><span id="result">RUNNING</span><iframe id="ui" src="/legacy"></iframe><script>
const f=document.getElementById('ui');let reloading=false;
f.onload=async()=>{if(reloading)return;let w=f.contentWindow,d=f.contentDocument;
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),check=(v,m)=>{if(!v)throw Error(m)};
async function wait(fn){for(let i=0;i<200;i++){if(fn())return;await sleep(60);}throw Error('wait '+d.getElementById('workflowHint')?.textContent);}
const phase=()=>d.querySelector('.camera-panel').dataset.workflowPhase;
const visible=node=>w.getComputedStyle(node).visibility==='visible'&&w.getComputedStyle(node).display!=='none';
const pane=id=>d.getElementById(id).closest('.camera-view');
async function step(name){await fetch('/workflow-test/'+name);await w.LibroReview.refresh();}
try{
 await wait(()=>w.LibroWorkflow&&d.getElementById('preview').naturalWidth>0&&!d.getElementById('upload').disabled);
 check(phase()==='initial','PENDING must show initial full view');
 check(d.getElementById('captureMode').querySelector('[value=single]')&&d.getElementById('captureMode').querySelector('[value=best]'),'capture modes lost');
 check([...d.getElementById('frameCount').options].some(o=>o.value==='3')&&[...d.getElementById('frameCount').options].some(o=>o.value==='5'),'frame choices lost');
 const views=d.querySelector('.camera-views');
 for(const [width,height] of [[1366,768],[1920,1080]]){
  f.style.width=width+'px';f.style.height=height+'px';await sleep(120);
  d.getElementById('workflowInitial').click();
  const full=pane('preview').getBoundingClientRect(),area=views.getBoundingClientRect();
  check(full.width/area.width>.96,'initial is not full width '+width);
  check(!visible(pane('firstImage'))&&!visible(pane('currentPhoto')),'empty duplicate panels visible');
  check(d.documentElement.scrollWidth<=width,'horizontal scroll '+width);
  for(const id of ['workflowInitial','workflowRecapture','workflowAnalysis','upload','partialCapture','sessionStartTop','finish']){const r=d.getElementById(id).getBoundingClientRect();check(r.top>=0&&r.bottom<=height,id+' outside '+width);}
 }
 d.getElementById('workflowAnalysis').click();check(phase()==='analysis','manual analysis view missing');
 check(d.getElementById('workflowHint').textContent.includes('미제공'),'pending data fabricated');
 await w.LibroReview.refresh();check(phase()==='analysis','poll overwrote manual view');
 d.getElementById('workflowAuto').click();check(phase()==='initial','automatic view did not resume');
 await step('recapture');await wait(()=>phase()==='recapture'&&d.getElementById('reviewOverlay').children.length===2);
 for(const [width,height] of [[1366,768],[1920,1080]]){
  f.style.width=width+'px';f.style.height=height+'px';await sleep(120);
  const left=pane('firstImage').getBoundingClientRect(),right=pane('preview').getBoundingClientRect();
  check(visible(pane('firstImage'))&&visible(pane('preview'))&&!visible(pane('currentPhoto')),'recapture visibility '+width);
  check(Math.abs(left.width-right.width)<1&&left.right<=right.left,'recapture is not 50:50 '+width);
  const image=d.getElementById('firstImage'),r=image.getBoundingClientRect(),scale=Math.min(r.width/image.naturalWidth,r.height/image.naturalHeight),box=d.getElementById('reviewOverlay').querySelector('rect').getBoundingClientRect();
  check(Math.abs(box.x-(r.left+(r.width-image.naturalWidth*scale)/2+.2*image.naturalWidth*scale))<1,'overlay alignment '+width);
 }
 d.getElementById('viewCompare').click();check(phase()==='legacy'&&views.dataset.photoView==='compare','old compare lost');
 d.getElementById('viewLatest').click();check(phase()==='legacy'&&views.dataset.photoView==='latest','old latest lost');
 d.getElementById('workflowAuto').click();check(phase()==='recapture','auto lost rescan requests');
 await step('child');await w.refreshJobs();await w.LibroReview.refresh();
 const child=(await (await w.fetch('/jobs')).json()).find(j=>j.review_link)?.image_id;
 check(!!child,'fixture child missing');
 d.getElementById('realRescanRequest').value=JSON.stringify([child,'CHILD-1']);d.getElementById('realRescanRequest').dispatchEvent(new Event('change'));
 await wait(()=>d.querySelector('.camera-panel').dataset.workflowReference==='current'&&d.getElementById('captureRoundView').value===child&&d.getElementById('currentPhoto').naturalWidth>0);
 check(phase()==='recapture'&&visible(pane('currentPhoto'))&&!visible(pane('firstImage')),'child rescan displayed wrong original');
 check(d.getElementById('currentRescanOverlay').children.length>0,'child rescan overlay missing');
 await step('done');await wait(()=>phase()==='analysis');
 check(d.getElementById('workflowHint').textContent.includes('최종 통합 검수는 미확인'),'invented final verification');
 check(d.getElementById('bookList').textContent.includes('실제 필드 테스트 후보'),'server result disappeared');
 for(const [width,height] of [[1366,768],[1920,1080]]){
  f.style.width=width+'px';f.style.height=height+'px';await sleep(120);
  check(!visible(pane('preview'))&&visible(pane('currentPhoto')),'analysis must not retain live split');
  const photo=pane('currentPhoto').getBoundingClientRect(),list=d.getElementById('bookList').closest('.results-view').getBoundingClientRect();
  check(list.left>=photo.right&&list.bottom<=views.getBoundingClientRect().bottom+1,'analysis layout overlaps '+width);
  check(parseFloat(w.getComputedStyle(d.getElementById('bookList').querySelector('strong')).fontSize)>=17,'result title too small');
 }
 await step('missing');await wait(()=>d.getElementById('workflowHint').textContent.includes('미제공'));
 check(!d.getElementById('bookList').textContent.includes('실제 필드 테스트 후보'),'stale result retained');
 d.getElementById('slot').value='R-01-02';d.getElementById('slot').dispatchEvent(new Event('input'));
 check(phase()==='initial'&&d.getElementById('firstImage').hidden,'slot change leaked result');
 reloading=true;const loaded=new Promise(resolve=>f.addEventListener('load',resolve,{once:true}));
 d.getElementById('workflowLegacy').click();await loaded;w=f.contentWindow;d=f.contentDocument;
 await wait(()=>w.LibroReview&&d.getElementById('viewCompare'));
 check(!d.getElementById('workflowInitial')&&!d.getElementById('workflowStyles'),'legacy rollback failed');
 d.getElementById('viewCompare').click();check(d.querySelector('.camera-views').dataset.photoView==='compare','legacy compare broken');
 document.getElementById('result').textContent='SESSION_UI_PASS';
}catch(e){document.getElementById('result').textContent='FAIL '+e.message;}};</script>'''
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path=='/session-ui-test':return inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                if inner.path=='/stream':return inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                if inner.path.startswith('/workflow-test/'):
                    action=inner.path.rsplit('/',1)[1]
                    if action=='recapture':outer.plan();outer.tick()
                    elif action=='child':
                        outer.web.jobs.execute(dict(image_id='IMG-workflow-child',scan_session_id=outer.session,slot_id='R-01-01'),rescan=('IMG-live-root','RESCAN-001'))
                        outer.plan('IMG-workflow-child',ids=('CHILD-1',));outer.tick()
                    elif action=='done':
                        outer.review.latest_only=False
                        for job in outer.web.jobs.records():outer.plan(job['image_id'],ids=())
                        outer.review.refresh();outer.tick()
                    elif action=='missing':
                        with outer.review.lock:
                            row=outer.review.state['images']['IMG-workflow-child'];row['analysis']['result']=None
                    return inner.send_bytes(200,'application/json',b'{}')
                return super().do_GET()
        self.web.RequestHandlerClass=BrowserHandler
        self.run_browser(harness)
        self.assertEqual(self.mock.requests,before+1,'view-only controls transmitted an image beyond the deliberate child fixture')
        self.assertEqual(self.mock.session_creates,created,'view-only controls created a session')
        self.assertEqual(self.web.jobs.session['session']['status'],'IN_PROGRESS')


if __name__=='__main__':unittest.main()
