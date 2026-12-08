"""Quality calibration, bounded distinct-frame capture and preservation regression."""
import json
from multiprocessing import shared_memory
from pathlib import Path
import tempfile
from threading import Lock, Thread
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from camera.camera_focus_test import sharpness
from upload.quality import QualityConfig, evaluate, select
from upload.capture_quality import capture
from upload.camera_stream import CameraPreview
from upload.preview import Jobs
from tools.export_quality_experiment import export, accuracy
import test_preview_upload


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.config = QualityConfig(min_width=64, min_height=48)
        rng = np.random.default_rng(21)
        self.text = rng.integers(40, 216, (96,128,3), dtype=np.uint8)

    def test_focus_same_as_existing_and_blur_ranks_lower(self):
        sharp = evaluate(self.text, self.config)
        blur = evaluate(cv2.GaussianBlur(self.text,(15,15),3),self.config)
        self.assertEqual(sharp['sharpness'], sharpness(self.text))
        self.assertGreater(sharp['sharpness'],blur['sharpness'])
        self.assertEqual(select([blur,sharp]),1)
        self.assertIsNone(sharp['passed'])
        self.assertIsNone(sharp['checks']['sharpness'])

    def test_exposure_brightness_resolution_and_configured_gate(self):
        for value, check in [(0,'underexposure'),(255,'overexposure')]:
            result=evaluate(np.full((48,64,3),value,np.uint8),self.config)
            self.assertFalse(result['checks'][check]);self.assertFalse(result['checks']['brightness'])
            self.assertFalse(result['passed'])
        good=evaluate(self.text,QualityConfig(min_sharpness=1,min_width=64,min_height=48))
        self.assertTrue(good['passed'])
        self.assertFalse(evaluate(self.text)['checks']['resolution'])
        self.assertEqual(select([good,good]),0)

    def test_accuracy_requires_real_text_and_ground_truth(self):
        self.assertIsNone(accuracy({'result':{}}, {'text_path':['result','ocr_text'],'ground_truth':'책'}))
        result=accuracy({'result':{'ocr_text':'가나다'}},{'text_path':['result','ocr_text'],'ground_truth':'가나마'})
        self.assertAlmostEqual(result['character_error_rate'],1/3)
        self.assertFalse(result['exact_match'])
        self.assertIsNone(accuracy({'result':{'title_candidate':'책'}},None))

    def test_bad_config_and_input_rejected(self):
        for options in [dict(min_sharpness=-1),dict(min_sharpness=float('nan')),dict(max_dark_fraction=2),dict(min_width=0),dict(min_brightness=250)]:
            with self.assertRaises(ValueError):QualityConfig(**options)
        with self.assertRaises(ValueError):evaluate(np.zeros((0,0,3),np.uint8))

    def test_off_skips_evaluation_and_best_requires_live_source(self):
        preview=__import__('camera.camera_preview',fromlist=['Preview']).Preview(self.text)
        with patch('upload.capture_quality.evaluate',side_effect=AssertionError('Disabled')):
            _,result=capture(preview,policy='off')
        self.assertIsNone(result['quality'])
        with self.assertRaisesRegex(RuntimeError,'live managed'):capture(preview,mode='best')

    def test_shared_pixels_and_metadata_are_atomic_distinct_after_button(self):
        camera=CameraPreview()
        camera._memory=shared_memory.SharedMemory(create=True,size=self.text.nbytes)
        camera._shape=self.text.shape;camera._metadata=[0]*6;camera._frame_lock=Lock()
        def producer():
            for seq in range(1,10):
                time.sleep(.025)
                with camera.condition:
                    with camera._frame_lock:
                        np.ndarray(self.text.shape,np.uint8,buffer=camera._memory.buf)[:]=seq
                        camera._metadata[:]=[seq,time.monotonic(),time.time(),*self.text.shape]
                    camera.last_frame_at=time.monotonic();camera.condition.notify_all()
        thread=Thread(target=producer);thread.start()
        try:
            frame,result=capture(camera,mode='best',config=self.config,count=3)
            ids=[x['sequence'] for x in result['frames']]
            self.assertEqual(len(set(ids)),3)
            selected=result['frames'][result['selected_frame']]
            self.assertEqual(int(frame[0,0,0]),selected['sequence'][1])
            self.assertLess(result['capture_seconds'],2)
        finally:
            thread.join();camera._dispose_worker();camera.close()

    def test_stopped_frame_times_out_and_never_returns_partial_burst(self):
        camera=CameraPreview()
        started=time.monotonic()
        with self.assertRaisesRegex(RuntimeError,'fresh frame'):capture(camera,mode='best',timeout=.05)
        self.assertLess(time.monotonic()-started,.3)
        camera.close()


class QualityIntegrationTests(unittest.TestCase):
    setUp=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown

    def payload(self, image='IMG-quality'):
        return dict(image_id=image,scan_session_id=self.session,slot_id='R-01-01',quality_policy='enforce')

    def test_gate_preserves_photo_and_manual_override_never_recaptures(self):
        job=self.web.jobs.execute(self.payload())
        self.assertEqual(job['state'],'quality_blocked')
        raw=(self.web.jobs.directory/job['file']).read_bytes()
        self.assertEqual(self.mock.db.execute('SELECT count(*) FROM images').fetchone()[0],0)
        with patch.object(self.web.jobs.preview,'frame',new=None):
            job=self.web.jobs.execute(dict(image_id=job['image_id'],quality_override=True))
        self.assertEqual(job['state'],'uploaded');self.assertTrue(job['quality_override'])
        self.assertEqual((self.web.jobs.directory/job['file']).read_bytes(),raw)
        self.assertGreaterEqual(job['measurement']['transfer_seconds'],0)
        self.assertEqual(len(job['measurement']['transfer_attempts']),1)

    def test_retake_allowed_and_failure_record_session_preserved(self):
        first=self.web.jobs.execute(self.payload())
        second=self.web.jobs.execute({**self.payload('IMG-quality-retake'),'quality_retry_of':first['image_id']})
        self.assertEqual(second['measurement']['recapture_count'],1)
        self.assertNotEqual(first['file'],second['file'])
        with self.assertRaises(RuntimeError):
            self.web.jobs.execute({**self.payload('IMG-burst-failed'),'capture_mode':'best'})
        failures=self.web.jobs.directory/'measurements'/'failures.jsonl'
        self.assertFalse(json.loads(failures.read_text())['capture_success'])
        self.assertEqual(self.web.jobs.session['session']['id'],self.session)
        self.assertTrue((self.web.jobs.directory/first['file']).exists())

    def test_export_real_metrics_unknown_accuracy_and_legacy_support(self):
        self.web.jobs.execute(self.payload())
        result=export(self.web.jobs.directory)
        self.assertEqual(len(result['records']),1)
        row=result['records'][0]
        self.assertIsNone(row['ocr_accuracy']);self.assertIsNone(row['ai_timing'])
        self.assertEqual(row['measurement']['quality']['brightness'],160)
        self.assertFalse(row['transfer_success'])



import test_ai_review_live as live_tests


class QualityPollingTests(unittest.TestCase):
    setUpBase=live_tests.LiveReviewTests.setUpBase
    setUp=live_tests.LiveReviewTests.setUp
    tearDown=live_tests.LiveReviewTests.tearDown
    request=live_tests.LiveReviewTests.request
    seed=live_tests.LiveReviewTests.seed
    tick=live_tests.LiveReviewTests.tick
    plan=live_tests.LiveReviewTests.plan

    def test_completed_analysis_not_repeated_on_plan_retry_or_after_terminal(self):
        self.seed();self.plan(ids=())
        self.errors['/scan-images/IMG-live-root/rescan']=503
        self.tick()
        self.assertEqual(self.calls.count('/scan-images/IMG-live-root/analysis'),1)
        self.tick();self.tick()
        self.assertEqual(self.calls.count('/scan-images/IMG-live-root/analysis'),1)
        self.assertEqual(self.calls.count('/scan-images/IMG-live-root/rescan'),2)
        timing=self.review.state['images']['IMG-live-root']['timing']
        self.assertIsNone(timing['analysis_seconds']);self.assertIsNone(timing['result_detection_delay_seconds'])
        self.assertGreaterEqual(timing['receipt_to_terminal_observed_seconds'],0)

    def test_concurrent_poll_has_one_network_request(self):
        from threading import Event
        self.seed();entered=Event();release=Event()
        actual=self.review.client.get_analysis
        def blocked(*args):
            entered.set();release.wait(2);return actual(*args)
        with patch.object(self.review.client,'get_analysis',side_effect=blocked):
            thread=Thread(target=self.review.poll_once);thread.start()
            try:
                self.assertTrue(entered.wait(2));self.review.poll_once()
            finally:release.set();thread.join(3)
        self.assertEqual(self.calls.count('/scan-images/IMG-live-root/analysis'),1)



import shutil
import test_session_ui
from upload.preview import Handler


class QualityBrowserTests(unittest.TestCase):
    setUp=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown

    @unittest.skipUnless(shutil.which('chromium'), 'Chromium required')
    def test_quality_gate_retake_manual_override_in_existing_ui(self):
        harness="""<!doctype html><meta charset="utf-8"><span id="result">RUNNING</span><iframe id="ui" src="/legacy"></iframe><script>
const f=document.getElementById('ui');f.onload=async()=>{const w=f.contentWindow,d=f.contentDocument;
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),check=(x,m)=>{if(!x)throw Error(m)};
async function wait(fn){for(let i=0;i<180;i++){if(fn())return;await sleep(80);}throw Error('timeout '+d.getElementById('status').textContent);}
try{
await wait(()=>!d.getElementById('upload').disabled);
d.getElementById('qualityPolicy').value='enforce';d.getElementById('upload').click();
await wait(()=>d.getElementById('status').textContent.includes('품질 부적합')&&!d.getElementById('upload').disabled);
check(d.getElementById('qualityResult').textContent.includes('미교정'),'calibration state missing');
let jobs=await (await w.fetch('/jobs')).json();check(jobs.length===1&&jobs[0].state==='quality_blocked','gate did not preserve');
d.getElementById('upload').click();
await wait(()=>d.getElementById('status').textContent.includes('품질 부적합')&&!d.getElementById('upload').disabled);
jobs=await (await w.fetch('/jobs')).json();check(jobs.length===2,'retake missing');check(jobs.some(j=>j.measurement.recapture_count===1),'retake count missing');
d.getElementById('qualityOverride').checked=true;
await w.refreshJobs();d.getElementById('jobs').querySelector('button').click();
await wait(()=>d.getElementById('status').textContent.includes('사진 저장 및 전송 성공'));
document.getElementById('result').textContent='SESSION_UI_PASS';
}catch(e){document.getElementById('result').textContent='FAIL '+e.message;}};</script>"""
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path=='/session-ui-test':return inner.send_bytes(200,'text/html; charset=utf-8',harness.encode())
                if inner.path=='/stream':return inner.send_bytes(200,'image/jpeg',inner.server.preview.jpeg)
                return super().do_GET()
        self.web.RequestHandlerClass=BrowserHandler
        test_session_ui.SessionUITests.run_browser(self,harness)
        self.assertEqual(self.mock.requests,1)
        self.assertEqual(len(self.web.jobs.records()),2)




class CameraFailureTests(unittest.TestCase):
    def test_open_failure_and_repeated_read_failure_release_owner(self):
        from unittest.mock import Mock
        from upload.camera_stream import camera_worker, BUFFER_BYTES
        for opens in (False,True):
            with self.subTest(opens=opens):
                memory=shared_memory.SharedMemory(create=True,size=BUFFER_BYTES)
                camera=Mock();camera.open.return_value=opens
                connection=Mock();stop=Mock();stop.is_set.return_value=False
                try:
                    with patch('upload.camera_stream.cv2.VideoCapture',return_value=camera),patch('upload.camera_stream.original.configure_camera',return_value=np.zeros((48,64,3),np.uint8)),patch('upload.camera_stream.original.read_frame',side_effect=RuntimeError('Disconnected')) as read:
                        camera_worker(connection,memory.name,Lock(),stop,'/dev/fake')
                    camera.release.assert_called_once()
                    self.assertEqual(connection.send.call_args.args[0]['kind'],'error')
                    self.assertEqual(read.call_count,3 if opens else 0)
                finally:memory.close();memory.unlink()


if __name__=='__main__':unittest.main()
