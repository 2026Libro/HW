"""Offline capture, explicit binding, health recovery and browser controls."""
import hashlib
import json
import shutil
import unittest
from unittest.mock import patch
from upload.client import UploadError
from upload.preview import Handler
import test_preview_upload
import test_session_ui


class OfflineTests(unittest.TestCase):
    setUp = test_preview_upload.PreviewTests.setUp
    tearDown = test_preview_upload.PreviewTests.tearDown
    request = test_preview_upload.PreviewTests.request
    run_browser = test_session_ui.SessionUITests.run_browser

    def capture(self, identity='IMG-offline'):
        code, raw = self.request('POST', '/capture', dict(image_id=identity, quality_policy='observe'))
        self.assertEqual(code, 200, raw)
        return json.loads(raw)

    def test_offline_capture_history_recovery_and_explicit_idempotent_send(self):
        self.web.jobs.session = dict(session=None, uncertain=False)
        with patch.object(self.client, '_request', side_effect=AssertionError('capture must be local')):
            first = self.capture()
            second = self.capture('IMG-offline2')
            again = self.capture()
        self.assertEqual(first, again)
        self.assertEqual(first['state'], 'saved')
        self.assertIsNone(first['scan_session_id'])
        self.assertIn('quality', first['measurement'])
        with patch.object(self.web.session_connection.probe, '_request', side_effect=UploadError('offline', 404)):
            for _ in range(3):
                self.web.session_connection.checked = 0
                code, raw = self.request('GET', '/session-state')
            self.assertEqual(json.loads(raw)['connection']['state'], 'offline')
        self.assertEqual(self.request('GET', '/')[0], 200)
        self.assertEqual(self.request('GET', '/jobs')[0], 200)
        code, image = self.request('GET', '/jobs/IMG-offline/original')
        self.assertEqual(code, 200)
        self.assertEqual(hashlib.sha256(image).hexdigest(), first['sha256'])
        self.web.session_connection.checked = 0
        self.assertEqual(json.loads(self.request('GET', '/session-state')[1])['connection']['state'], 'online')
        self.assertEqual(json.loads(self.request('GET', '/jobs')[1])[0]['state'], 'saved')
        self.assertEqual(self.mock.db.execute('SELECT count(*) FROM images').fetchone()[0], 0)
        # A send requires explicit, confirmed session metadata.
        payload = dict(image_id=first['image_id'], scan_session_id=self.session, slot_id='R-01-01')
        self.assertEqual(self.request('POST', '/send-saved', payload)[0], 400)
        self.web.jobs.session_action('resume', dict(session_id=self.session, robot_id='R001', shelf_id='R-01'))
        wrong = dict(payload, slot_id='X-01-01')
        self.assertEqual(self.request('POST', '/send-saved', wrong)[0], 400)
        with patch('upload.preview.quality_capture', side_effect=AssertionError('must not recapture')):
            code, raw = self.request('POST', '/send-saved', payload)
            self.assertEqual(code, 200, raw)
            job = json.loads(raw)
            self.assertEqual(job['state'], 'uploaded')
            self.assertEqual(self.request('POST', '/send-saved', payload)[0], 200)
            self.assertEqual(self.request('POST', '/send-saved', dict(payload, image_id='IMG-missing'))[0], 400)
        self.assertEqual(self.mock.db.execute('SELECT count(*) FROM images').fetchone()[0], 1)
        remote = self.mock.db.execute('SELECT raw FROM images').fetchone()[0]
        self.assertEqual(hashlib.sha256(remote).hexdigest(), first['sha256'])
        self.assertEqual(json.loads((self.web.jobs.directory / (second['image_id']+'.json')).read_text())['state'], 'saved')

    def test_failed_send_keeps_binding_and_original_for_retry(self):
        first = self.capture()
        payload = dict(image_id=first['image_id'], scan_session_id=self.session, slot_id='R-01-01')
        with patch.object(self.client, 'upload', side_effect=UploadError('offline', 503)):
            job = json.loads(self.request('POST', '/send-saved', payload)[1])
        self.assertEqual(job['state'], 'failed')
        self.assertEqual(job['sha256'], first['sha256'])
        self.assertEqual(self.request('POST', '/send-saved', dict(payload, slot_id='R-01-02'))[0], 400)
        job = json.loads(self.request('POST', '/send-saved', payload)[1])
        self.assertEqual(job['state'], 'uploaded')
        self.assertEqual(job['sha256'], first['sha256'])

    @unittest.skipUnless(shutil.which('chromium'), 'Chromium required')
    def test_browser_offline_capture_compare_zoom_and_recovery(self):
        harness = '''<!doctype html><span id="result">RUNNING</span><iframe id="ui" src="/"></iframe><script>
const f=document.getElementById('ui'); f.onload=async()=>{
 const w=f.contentWindow,d=f.contentDocument,check=(ok,msg)=>{if(!ok)throw Error(msg)};
 try {
  for(let n=0;n<200&&w.eval('sessionPolling');n++)await new Promise(r=>setTimeout(r,20));
  w.eval('HW.connection={available:false,state:"offline"};syncControls()');
  check(d.getElementById('conn').classList.contains('down'),'red offline');
  check(!d.getElementById('btnLocal').disabled&&d.getElementById('btnShoot').disabled,'local enabled/server disabled');
  await w.captureLocal(); await w.captureLocal();
  check(d.getElementById('localA').options.length===2,'continuous local saves');
  check(d.getElementById('localPhotoA').src!==d.getElementById('localPhotoB').src,'compare different photos');
  d.getElementById('localPhotoA').click();check(d.getElementById('localZoom').open,'zoom');d.getElementById('closeLocalZoom').click();
  check(d.getElementById('btnSendLocal').disabled,'offline send disabled');
  w.eval('HW.connection={available:false,state:"checking"};syncControls()');
  check(d.getElementById('conn').classList.contains('slow'),'yellow checking');
  await w.pollSession();
  check(d.getElementById('connText').textContent==='연결 정상','green recovered');
  check(!d.getElementById('btnSendLocal').disabled,'explicit send ready');
  w.confirm=()=>true;await w.sendLocal();
  check(d.getElementById('btnSendLocal').disabled,'accepted image cannot be resent from gallery');
  check(w.eval('localJobs.filter(j=>j.state==="saved").length')===1,'other image stays local');
  document.getElementById('result').textContent='SESSION_UI_PASS';
 } catch(e){document.getElementById('result').textContent='FAIL '+e.message}
};</script>'''
        class BrowserHandler(Handler):
            def do_GET(inner):
                if inner.path == '/session-ui-test':
                    return inner.send_bytes(200, 'text/html; charset=utf-8', harness.encode())
                return super().do_GET()
        self.web.RequestHandlerClass = BrowserHandler
        self.run_browser(harness)
