import json
import shutil
import unittest
from upload.preview import Handler
import test_ai_review_live
import test_session_ui

@unittest.skipUnless(shutil.which('chromium'),'Chromium required')
class ActualReviewBrowserTests(unittest.TestCase):
    setUp=test_ai_review_live.LiveReviewTests.setUp
    tearDown=test_ai_review_live.LiveReviewTests.tearDown
    setUpBase=test_ai_review_live.LiveReviewTests.setUpBase
    request=test_ai_review_live.LiveReviewTests.request
    seed=test_ai_review_live.LiveReviewTests.seed
    tick=test_ai_review_live.LiveReviewTests.tick
    plan=test_ai_review_live.LiveReviewTests.plan
    # Reuse setup/teardown, but avoid inheriting and repeating the six contract tests.
    def test_actual_ui_poll_partial_error_recovery_finish_guard(self):
        self.seed();self.tick();outer=self;flags={'down':False}
        harness='''<!doctype html><meta charset="utf-8"><style>html,body{margin:0}iframe{border:0;width:100vw;height:100vh}</style><span id="result">RUNNING</span><iframe id="ui" src="/legacy"></iframe><script>
const f=document.getElementById('ui');f.onload=async()=>{const w=f.contentWindow,d=f.contentDocument;
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),check=(v,m)=>{if(!v)throw Error(m)};
async function wait(fn){for(let i=0;i<180;i++){if(fn())return;await sleep(70);}throw Error('wait '+d.getElementById('reviewStateText').textContent);}
async function step(name){await fetch('/actual-ai-test/'+name);await w.LibroReview.refresh();}
try{
 await wait(()=>w.LibroReview?.liveSnapshot().enabled&&d.getElementById('firstImage').naturalWidth>0&&!d.getElementById('upload').disabled);
 check(d.getElementById('reviewStateText').textContent.includes('분석 대기'),'no real PENDING');check(!d.getElementById('finish').disabled,'backend pending finish blocked');
 await step('processing');check(d.getElementById('reviewStateText').textContent.includes('AI 분석 중'),'no PROCESSING');check(!d.getElementById('analysisElapsed').textContent.includes('%'),'invented percentage');
 await step('done');await wait(()=>d.getElementById('reviewOverlay').children.length===2);
 check(d.getElementById('reviewBadge').textContent==='실제 AI 응답','not real badge');
 await wait(()=>w.LibroResults&&d.getElementById('bookList').textContent.includes('실제 필드 테스트 후보'));
 check(d.getElementById('currentBookOverlay').children.length===1,'book pixel box missing');
 check(d.getElementById('currentBookOverlay').querySelector('rect').getAttribute('x')==='259','book xywh pixels incorrect');
 check(d.getElementById('bookSummary').textContent.includes('확인 불가'),'invented uncertainty threshold');
 check(d.getElementById('reviewOverlay').querySelector('[data-selected=true]'),'selected rescan not emphasized');
 check(w.LibroResults.formatScore(.613333333)==='61.3점','score scaling/rounding');
 check(w.LibroResults.formatScore(0)==='0.0점'&&w.LibroResults.formatScore(1)==='100.0점','score bounds');
 check(w.LibroResults.formatScore(null)==='미제공'&&w.LibroResults.formatScore(undefined)==='미제공','missing score');
 check(d.getElementById('bookList').textContent.includes('68.0점'),'raw score still displayed');
 check(w.LibroReview.liveSnapshot().images[0].analysis.result.books[0].score===.68,'raw server score changed');
 check(d.getElementById('recaptureProgress').max===2&&d.getElementById('recaptureProgress').value===0,'initial request progress');
 for(const [width,height] of [[1366,768],[1920,1080]]){
  f.style.width=width+'px';f.style.height=height+'px';await sleep(150);
  const image=d.getElementById('firstImage'),area=image.getBoundingClientRect(),scale=Math.min(area.width/image.naturalWidth,area.height/image.naturalHeight);
  check(image.naturalHeight*scale>280&&image.naturalWidth*scale>373,'initial image was not enlarged '+width);
  await wait(()=>d.getElementById('preview').naturalWidth>0&&d.getElementById('currentPhoto').naturalWidth>0);
  function fitted(img){const r=img.getBoundingClientRect(),s=Math.min(r.width/img.naturalWidth,r.height/img.naturalHeight);return [img.naturalWidth*s,img.naturalHeight*s];}
  const liveSize=fitted(d.getElementById('preview')),photoSize=fitted(d.getElementById('currentPhoto'));
  check(liveSize[0]>373&&liveSize[1]>280&&photoSize[0]>373&&photoSize[1]>280,'live/photo too small '+width+' '+JSON.stringify([liveSize,photoSize]));
  check(Math.abs(liveSize[0]-photoSize[0])<5&&Math.abs(liveSize[1]-photoSize[1])<5,'live/photo unequal '+width);
  d.getElementById('viewFirst').click();check(d.querySelector('.camera-views').dataset.photoView==='first','first tab failed');
  check(w.getComputedStyle(d.getElementById('firstImage').closest('.camera-view')).visibility==='visible','first original not visible');
  const stage=d.getElementById('firstImage').parentElement,parent=stage.parentElement;
  d.getElementById('firstImage').click();check(d.getElementById('imageZoom').open,'click enlargement missing');
  check(d.querySelectorAll('#firstImage').length===1&&d.getElementById('zoomContent').contains(stage),'zoom cloned/lost image');
  function zoomAlignment(){const im=d.getElementById('firstImage'),a=im.getBoundingClientRect(),scale=Math.min(a.width/im.naturalWidth,a.height/im.naturalHeight),box=d.getElementById('reviewOverlay').querySelector('rect').getBoundingClientRect();check(Math.abs(box.x-(a.left+(a.width-im.naturalWidth*scale)/2+.2*im.naturalWidth*scale))<1&&Math.abs(box.y-(a.top+(a.height-im.naturalHeight*scale)/2+.1*im.naturalHeight*scale))<1,'zoom bbox alignment');return box.width;}
  const small=zoomAlignment();d.getElementById('zoomIn').click();await sleep(40);check(zoomAlignment()>small*1.4,'zoom did not magnify boxes');
  d.getElementById('zoomClose').click();await wait(()=>stage.parentElement===parent);check(!d.getElementById('imageZoom').open,'zoom close failed');
  d.getElementById('viewCompare').click();check(d.querySelector('.camera-views').dataset.photoView==='compare','compare view missing');
  check(d.getElementById('firstImage').closest('.camera-view').getBoundingClientRect().right<=d.getElementById('currentPhoto').closest('.camera-view').getBoundingClientRect().left,'comparison overlaps');
  d.getElementById('viewLatest').click();check(d.querySelector('.camera-views').dataset.photoView==='latest','latest tab failed');
  const preview=d.getElementById('preview'),cameraStage=preview.parentElement,cameraParent=cameraStage.parentElement;
  preview.click();check(d.getElementById('imageZoom').open&&d.querySelectorAll('#preview').length===1,'camera zoom duplicated stream element');d.getElementById('zoomClose').click();await wait(()=>cameraStage.parentElement===cameraParent);

  check(parseFloat(w.getComputedStyle(d.getElementById('reviewInstruction')).fontSize)>=18,'instruction too small');
  for(const id of ['upload','partialCapture','sessionStartTop','sessionFinishTop','finish']){const r=d.getElementById(id).getBoundingClientRect();check(r.top>=0&&r.bottom<=height,id+' outside viewport '+width);}
  check(d.documentElement.scrollWidth<=width,'page horizontal scroll '+width);
  for(const selector of ['.image-details','.photo-debug','.session-options','.banner-details','.transfer-details','.review-tools'])check([...d.querySelectorAll(selector)].every(e=>!e.open),'technical details open '+selector);
 }
 f.style.width='1366px';f.style.height='768px';await sleep(150);check(d.getElementById('remainingRequests').textContent==='2건','remaining not 2');
 check(d.getElementById('realRescanRequest').options.length===2,'multiple requests missing');check(d.getElementById('reviewNote').textContent.includes('낮은 식별 점수'),'reason absent');
 check(d.getElementById('reviewOverlay').querySelector('rect').getAttribute('x')===String(.2*2592),'normalized bbox not used');
 d.getElementById('partialCapture').click();await wait(()=>d.getElementById('acceptedCount').textContent==='2'&&!d.getElementById('upload').disabled);
 check(d.getElementById('captureRound').textContent==='2차','not round 2');
 check(d.getElementById('currentPhotoMeta').textContent.includes('2차'),'latest partial image not shown');
 check(d.getElementById('firstImage').getAttribute('src').includes('IMG-live-root'),'partial replaced first original');
 d.getElementById('captureRoundView').value='IMG-live-root';d.getElementById('captureRoundView').dispatchEvent(new Event('change'));
 check(d.getElementById('viewRoundLabel').textContent.includes('이전 기록'),'round comparison unavailable');
 await step('child-done');check(d.getElementById('remainingRequests').textContent==='1건','remaining not local');
 check(d.getElementById('recaptureProgress').value===1&&d.getElementById('recaptureProgressText').textContent.includes('1/2건'),'accepted capture progress');
 check(d.getElementById('recaptureAnalysisText').textContent.includes('재분석 완료 1건'),'analysis progress not separate');
 await w.refreshJobs();await w.LibroReview.refresh();check(d.getElementById('recaptureProgress').value===1,'duplicate counted after refresh');check(!d.getElementById('finish').disabled,'backend photography finish blocked');
 check(d.getElementById('finishPolicy').textContent.includes('최종 검수: 서버 미지원'),'pretend final review');
 await step('down');check(d.getElementById('reviewBadge').textContent.includes('확인 불가'),'connection loss not shown');
 await step('up');check(d.getElementById('reviewBadge').textContent==='실제 AI 응답','connection not recovered');
 await step('failed');check(d.getElementById('reviewStateText').textContent.includes('분석 실패'),'no FAILED');check(!d.getElementById('reviewError').hidden,'error folded away');check(!d.getElementById('finish').disabled,'backend failed analysis finish blocked');
 d.getElementById('new').click();check(d.getElementById('firstImage').hidden,'new capture kept old root');check(d.getElementById('remainingRequests').textContent==='0건','new capture kept old requests');
 d.getElementById('captureGroup').value='IMG-live-root';d.getElementById('captureGroup').dispatchEvent(new Event('change'));check(!d.getElementById('firstImage').hidden,'restore lost first image');
 d.getElementById('upload').click();await wait(()=>d.getElementById('acceptedCount').textContent==='3'&&!d.getElementById('upload').disabled);
 await w.LibroReview.refresh();check(d.getElementById('captureRound').textContent==='1차','normal capture accumulated rounds');check(d.getElementById('remainingRequests').textContent==='0건','old roots mixed with new root');
 const newRoot=w.LibroReview.snapshot().root_image_id;check(newRoot!=='IMG-live-root','normal capture reused initial image');
 check(d.getElementById('currentBookOverlay').children.length===0,'new capture kept old OCR boxes');
 check(!d.getElementById('bookList').textContent.includes('실제 필드 테스트 후보'),'new capture kept old OCR result');
 d.getElementById('slot').value='R-01-02';d.getElementById('slot').dispatchEvent(new Event('input'));check(d.getElementById('firstImage').hidden,'slot kept previous image');check(d.getElementById('reviewOverlay').children.length===0,'slot kept boxes');
 d.getElementById('slot').value='R-01-01';d.getElementById('slot').dispatchEvent(new Event('input'));check(w.LibroReview.snapshot().root_image_id===newRoot,'slot restore lost latest root');
 check(!d.getElementById('sessionStartTop').hidden,'session start hidden');check(!d.getElementById('sessionFinishTop').disabled,'finish navigation disabled');
 d.getElementById('finishStatus').value='INCOMPLETE';d.getElementById('finishStatus').dispatchEvent(new Event('change'));check(!d.getElementById('finish').disabled,'INCOMPLETE blocked');
 check(d.getElementById('finish').getBoundingClientRect().bottom<=w.innerHeight,'finish offscreen');
 d.getElementById('finish').click();await wait(()=>d.getElementById('sessionState').textContent==='INCOMPLETE');
 document.getElementById('result').textContent='SESSION_UI_PASS';
}catch(e){document.getElementById('result').textContent='FAIL '+e.message;}};</script>'''
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path=='/session-ui-test':return inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                if inner.path=='/stream':return inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                if inner.path.startswith('/review-state') and flags['down']:return inner.send_bytes(503,'application/json',b'{}')
                if inner.path.startswith('/actual-ai-test/'):
                    action=inner.path.rsplit('/',1)[1]
                    if action=='processing':outer.statuses['IMG-live-root']='PROCESSING';outer.tick()
                    elif action=='done':outer.plan();outer.tick()
                    elif action in ('child-done','failed'):
                        child=sorted(outer.web.jobs.records(),key=lambda j:j['saved_at'])[-1]['image_id']
                        outer.plan(child,ids=())
                        if action=='failed':outer.statuses[child]='FAILED';outer.review.refresh()
                        outer.tick()
                    elif action=='down':flags['down']=True
                    elif action=='up':flags['down']=False
                    return inner.send_bytes(200,'application/json',b'{}')
                return super().do_GET()
        self.web.RequestHandlerClass=BrowserHandler
        test_session_ui.SessionUITests.run_browser(self,harness)
        self.assertEqual(len(self.web.jobs.records()),3)
        self.assertEqual(self.mock.requests,3)
        self.assertEqual(self.web.jobs.session['session']['status'],'INCOMPLETE')
