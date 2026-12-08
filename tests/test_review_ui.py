"""AI review UI fixtures are local simulations, never AI transport contracts."""
import json
import shutil
import unittest
from upload.preview import Handler
import test_preview_upload
import test_session_ui

class ReviewUITests(unittest.TestCase):
    setUp=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown
    request=test_preview_upload.PreviewTests.request
    run_browser=test_session_ui.SessionUITests.run_browser

    def seed(self):
        return self.web.jobs.execute(dict(image_id='IMG-review-root',scan_session_id=self.session,slot_id='R-01-01'))

    def test_original_read_only_exact_bytes_and_asset(self):
        job=self.seed();before=self.mock.requests
        code,raw=self.request('GET','/jobs/IMG-review-root/original')
        self.assertEqual(code,200);self.assertEqual(raw,(self.root/'images'/job['file']).read_bytes())
        self.assertEqual(self.mock.requests,before)
        self.assertEqual(self.request('GET','/review.js')[0],200)
        self.assertEqual(self.request('GET','/jobs/IMG-review-root/../original')[0],404)
        path=self.root/'images/IMG-review-root.json';record=json.loads(path.read_text());record['file']='../../outside.jpg';path.write_text(json.dumps(record))
        self.assertEqual(self.request('GET','/jobs/IMG-review-root/original')[0],404)

    @unittest.skipUnless(shutil.which('chromium'),'Chromium required')
    def test_mock_states_lineage_resize_reload_no_upload_or_finish(self):
        self.seed();before=self.mock.requests;created=self.mock.session_creates
        harness='''<!doctype html><meta charset="utf-8"><style>html,body{margin:0}iframe{border:0;width:100vw;height:100vh}</style><span id="result">RUNNING</span><iframe id="ui" src="/legacy"></iframe><script>
const f=document.getElementById('ui');let reloading=false;
f.onload=async()=>{if(reloading)return;let w=f.contentWindow,d=f.contentDocument;
const pause=ms=>new Promise(r=>setTimeout(r,ms));const check=(v,m)=>{if(!v)throw Error(m);};
async function wait(fn){for(let i=0;i<150;i++){if(fn())return;await pause(80);}throw Error('UI wait timeout');}
function fixture(value){d.getElementById('reviewFixture').value=value;d.getElementById('applyReviewFixture').click();}
function alignment(){
 const image=d.getElementById('firstImage'),svg=d.getElementById('reviewOverlay'),box=svg.querySelector('rect');
 const area=image.getBoundingClientRect(),scale=Math.min(area.width/image.naturalWidth,area.height/image.naturalHeight);
 const x=area.left+(area.width-image.naturalWidth*scale)/2+.16*image.naturalWidth*scale;
 const y=area.top+(area.height-image.naturalHeight*scale)/2+.17*image.naturalHeight*scale;
 const r=box.getBoundingClientRect();check(Math.abs(r.x-x)<1&&Math.abs(r.y-y)<1,'box alignment '+JSON.stringify({actual:[r.x,r.y],expected:[x,y],natural:[image.naturalWidth,image.naturalHeight],area:[area.width,area.height],viewBox:svg.getAttribute('viewBox')}));
 check(Math.abs(r.width-.25*image.naturalWidth*scale)<1,'box width');
}
try{
 await wait(()=>w.LibroReview&&d.getElementById('firstImage').naturalWidth>0&&!d.getElementById('upload').disabled);
 check(d.getElementById('partialCapture').disabled,'real partial enabled without API');
 check(d.getElementById('captureRound').textContent==='1차','wrong first round');
 await w.request('/upload',{image_id:'IMG-review-root'});await w.refreshJobs();check(d.getElementById('captureRound').textContent==='1차','retry incremented round');
 d.getElementById('reviewMock').click();
 for(const state of ['waiting','analyzing','failed','reviewed','recapture']){fixture(state);check(d.getElementById('reviewState').dataset.state===state,'state '+state);}
 check(d.getElementById('reviewBadge').textContent.includes('테스트'),'missing mock label');
 check(d.getElementById('remainingRequests').textContent==='2건','request count');
 check(d.getElementById('targetBooks').textContent==='3권','book count');
 check(!d.getElementById('finish').disabled,'production finish policy changed');
 check(d.getElementById('previewComplete').disabled,'preview finish not guarded');
 alignment();f.style.width='1000px';f.style.height='680px';await pause(150);alignment();
 f.style.width='1366px';f.style.height='768px';await pause(150);alignment();
 const originalURL=d.getElementById('firstImage').src;
 d.getElementById('firstImage').src='data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200"><rect width="400" height="200" fill="gray"/></svg>');
 await wait(()=>d.getElementById('firstImage').naturalWidth===400);alignment();
 d.getElementById('firstImage').src=originalURL;await wait(()=>d.getElementById('firstImage').naturalWidth===2592);alignment();

 const before=w.LibroReview.snapshot();d.getElementById('partialCapture').click();const second=w.LibroReview.snapshot().model;
 check(second.captures.length===2&&second.current_image_id!==before.model.current_image_id,'partial ID not new');
 check(second.captures[1].initial_image_id==='IMG-review-root'&&second.captures[1].previous_image_id==='IMG-review-root','root/previous binding');
 check(second.captures[1].recapture_request_id===before.model.analysis.requests[0].request_id,'request binding');
 check(d.getElementById('remainingRequests').textContent==='1건','remaining after capture');
 d.getElementById('partialCapture').click();const third=w.LibroReview.snapshot().model;
 check(third.captures.length===3&&third.captures[2].previous_image_id===second.current_image_id,'third lineage');
 check(d.getElementById('reviewState').dataset.state==='analyzing','post-capture analysis');
 check(d.getElementById('captureRound').textContent==='3차','third round');
 check(d.getElementById('captureCount').textContent==='1','simulated captures counted as real');
 reloading=true;const loaded=new Promise(resolve=>f.addEventListener('load',resolve,{once:true}));f.contentWindow.location.reload();await loaded;
 w=f.contentWindow;d=f.contentDocument;await wait(()=>w.LibroReview&&d.getElementById('firstImage').naturalWidth>0&&!d.getElementById('upload').disabled);
 check(!d.getElementById('reviewMock').checked,'mock enabled implicitly after reload');d.getElementById('reviewMock').click();
 check(w.LibroReview.snapshot().model.current_image_id===third.current_image_id,'lost local lineage');
 d.getElementById('slot').value='R-01-02';d.getElementById('slot').dispatchEvent(new Event('input'));check(d.getElementById('firstImage').hidden,'root leaked to different slot');
 d.getElementById('slot').value='R-01-01';d.getElementById('slot').dispatchEvent(new Event('input'));await wait(()=>d.getElementById('firstImage').naturalWidth>0);
 fixture('reviewed');check(!d.getElementById('previewComplete').disabled,'reviewed preview locked');d.getElementById('previewComplete').click();
 check(d.getElementById('reviewMockMessage').textContent.includes('보내지 않았'),'preview triggered real finish');
 fixture('recapture');d.querySelector('.review-tools').open=false;
 check(d.getElementById('partialCapture').getBoundingClientRect().bottom<=w.innerHeight,'partial offscreen');
 check(d.getElementById('finish').getBoundingClientRect().bottom<=w.innerHeight,'finish offscreen');
 d.getElementById('reviewMock').click();check(d.getElementById('reviewOverlay').children.length===0,'mock boxes leaked into real view');
 check(d.getElementById('captureRound').textContent==='1차','mock rounds leaked into real');
 document.getElementById('result').textContent='SESSION_UI_PASS';
}catch(e){document.getElementById('result').textContent='FAIL '+e.message;}};</script>'''
        class TestHandler(Handler):
            def do_GET(inner):
                if inner.path=='/session-ui-test':return inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                if inner.path=='/stream':return inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                return super().do_GET()
        self.web.RequestHandlerClass=TestHandler
        self.run_browser(harness)
        self.assertEqual(self.mock.requests,before)
        self.assertEqual(self.mock.session_creates,created)
        self.assertEqual(self.web.jobs.session['session']['status'],'IN_PROGRESS')
        self.assertEqual(len(self.web.jobs.records()),1)

if __name__=='__main__':unittest.main(verbosity=2)
