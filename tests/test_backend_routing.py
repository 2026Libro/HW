"""Backend origin, existing analysis reuse, safe restart and deployed-source provenance."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from urllib.parse import urlsplit

import test_launcher
import test_ai_review_live
from upload.ai_review import server_timing
from upload.client import Client, APPROVED_ORIGIN, AI_DEMO_ORIGIN
from upload.preview import make_server

launcher=test_launcher.launcher


class BackendRoutingTests(unittest.TestCase):
    def test_existing_mode_origins_direct_backend_and_quality_environment_preserved(self):
        with patch.dict(os.environ,{'HW_QUALITY_CONFIG':'/local/calibration.json','HW_AI_ANALYSIS':'0'}):
            backend=launcher.backend_env('backend');ai=launcher.backend_env('ai')
        self.assertEqual(backend['HW_BACKEND_URL'],APPROVED_ORIGIN)
        self.assertEqual(backend['HW_AI_DEMO'],'0')
        self.assertEqual(ai['HW_BACKEND_URL'],AI_DEMO_ORIGIN)
        self.assertEqual(ai['HW_AI_DEMO'],'1')
        self.assertEqual(backend['HW_QUALITY_CONFIG'],'/local/calibration.json')
        self.assertEqual(backend['HW_AI_ANALYSIS'],'0')
        self.assertEqual(backend['HW_AUTH_HEADER'],'X-API-Key')

    def test_backend_analysis_reuses_review_factory_and_opt_out_is_respected(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ,{'HW_AI_DEMO':'0','HW_AI_ANALYSIS':'1'}):
                client=Client(APPROVED_ORIGIN,'test-only',Path(directory)/'ledger',allow_remote=True)
                for disabled in (False,True):
                    with patch.dict(os.environ,{'HW_AI_ANALYSIS':'0' if disabled else '1'}),patch('upload.ai_review.Review.start'):
                        server=make_server(None,client,Path(directory)/str(disabled),port=0)
                        try:
                            self.assertEqual(server.review.enabled,not disabled)
                            self.assertFalse(client.demo_mode)
                            self.assertIs(server.jobs.review,server.review)
                        finally:server.server_close()

    def test_server_timings_use_only_measured_fields(self):
        result=server_timing(dict(analysis_started_at='2026-12-07T00:00:00Z',ocr_completed_at='2026-12-07T00:00:07Z',analysis_elapsed_seconds=7),'2026-12-07T00:00:08+00:00')
        self.assertEqual(result['analysis_seconds'],7)
        self.assertEqual(result['result_detection_delay_seconds'],1)
        self.assertEqual(server_timing({},'2026-12-07T00:00:08+00:00'),{})
        self.assertNotIn('analysis_seconds',server_timing({'analysis_elapsed_seconds':True},'bad'))
        result=server_timing(dict(ocr_completed_at='2026-12-07T00:00:09Z'),'2026-12-07T00:00:08+00:00')
        self.assertNotIn('result_detection_delay_seconds',result)
        self.assertIn('clock_warning',result)

    def test_source_revision_tracks_code_without_data_or_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'tools').mkdir();(root/'upload').mkdir();(root/'camera').mkdir()
            script=root/'tools/camera_launcher.py';script.write_text('launcher')
            source=root/'upload/quality.py';source.write_text('v1')
            with patch.object(launcher,'ROOT',root),patch.object(launcher,'__file__',str(script)):
                first=launcher.source_revision()
                (root/'upload/session.json').write_text('private session data')
                self.assertEqual(launcher.source_revision(),first)
                source.write_text('v2');self.assertNotEqual(launcher.source_revision(),first)

    def test_source_missing_does_not_hide_a_verified_server_from_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory)/'state.json'
            state.write_text(json.dumps(dict(pid=123,stamp='verified',source_revision='old',ready=True)))
            command=str(test_launcher.SCRIPT.resolve()).encode()+b'\0'
            with patch.object(launcher,'STATE',state),patch.object(launcher,'process_stamp',return_value='verified'),patch.object(Path,'read_bytes',return_value=command),patch.object(launcher,'source_revision',side_effect=OSError('source unavailable')):
                result=launcher.read_state()
            self.assertIsNotNone(result)
            self.assertFalse(result['source_current']);self.assertEqual(result['pid'],123)

    def test_restart_without_valid_key_never_stops_existing_server(self):
        with patch.object(launcher,'read_api_key',return_value=None),patch.object(launcher,'stop_server') as stop:
            self.assertEqual(launcher.restart_server(SimpleNamespace(mode='backend',key_stdin=False)),1)
            stop.assert_not_called()

    def test_restart_does_not_start_when_graceful_shutdown_is_pending(self):
        with patch.dict(os.environ,{'HW_API_KEY':'previous'}),patch.object(launcher,'read_api_key',return_value='replacement'),patch.object(launcher,'stop_server',return_value=1),patch.object(launcher,'detached_start') as start:
            self.assertEqual(launcher.restart_server(SimpleNamespace(mode='backend',key_stdin=False)),1)
            start.assert_not_called();self.assertEqual(os.environ['HW_API_KEY'],'previous')

    def test_restart_orders_stop_before_start_and_restores_key_environment(self):
        order=[]
        def stop():order.append('stop');return 0
        def start(args):
            self.assertEqual(os.environ['HW_API_KEY'],'replacement')
            self.assertFalse(args.key_stdin);order.append('start');return 0
        with patch.dict(os.environ,{'HW_API_KEY':'previous'}),patch.object(launcher,'read_api_key',return_value='replacement'),patch.object(launcher,'stop_server',side_effect=stop),patch.object(launcher,'detached_start',side_effect=start):
            self.assertEqual(launcher.restart_server(SimpleNamespace(mode='backend',key_stdin=True)),0)
            self.assertEqual(os.environ['HW_API_KEY'],'previous')
        self.assertEqual(order,['stop','start'])

    def test_backend_detached_restart_and_original_stop_lifecycle(self):
        bootstrap=test_launcher.BOOTSTRAP.replace("if action=='start':","if action in ('start','restart'):").replace("assert kw['env']['HW_AI_DEMO']=='1'", "assert kw['env']['HW_AI_DEMO']=='0'\n  from upload.client import APPROVED_ORIGIN\n  assert kw['env']['HW_BACKEND_URL']==APPROVED_ORIGIN").replace("'--mode','ai','--daemon-child'", "'--mode','backend','--daemon-child'")
        with tempfile.TemporaryDirectory() as directory:
            def command(*args):return [sys.executable,'-u','-c',bootstrap,str(test_launcher.SCRIPT),directory,*args]
            env=os.environ.copy();env['LIBRO_TEST_BOOTSTRAP']=bootstrap
            data=Path(directory)/'preserved-session.json';data.write_text('{"session":"preserve-me"}')
            before=data.read_bytes()
            try:
                for action in ('start','restart'):
                    result=subprocess.run(command(action,'--mode','backend','--detach','--key-stdin'),input='launcher-test-not-a-real-key\n',capture_output=True,text=True,env=env,timeout=20)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    state=json.loads(subprocess.run(command('status'),capture_output=True,text=True,check=True).stdout)
                    self.assertTrue(state['ready']);self.assertTrue(state['source_current'])
                    self.assertEqual(state['mode'],'backend');self.assertEqual(state['backend_origin'],APPROVED_ORIGIN)
                    self.assertEqual(Path(state['root']),test_launcher.ROOT)
                    self.assertTrue(state['data_directory'].endswith('outputs/openapi-preview'))
                    if action=='start':old=state['pid']
                    else:self.assertNotEqual(old,state['pid'])
                    self.assertEqual(data.read_bytes(),before)
                    self.assertNotIn('launcher-test-not-a-real-key',result.stdout+result.stderr)
            finally:
                stopped=subprocess.run(command('stop'),capture_output=True,text=True,timeout=20)
                self.assertEqual(stopped.returncode,0,stopped.stdout)
            self.assertEqual(data.read_bytes(),before)
            self.assertNotIn('launcher-test-not-a-real-key',(Path(directory)/'server.log').read_text())


class BackendAnalysisTests(unittest.TestCase):
    setUpBase=test_ai_review_live.LiveReviewTests.setUpBase
    setUp=test_ai_review_live.LiveReviewTests.setUp
    tearDown=test_ai_review_live.LiveReviewTests.tearDown
    seed=test_ai_review_live.LiveReviewTests.seed
    tick=test_ai_review_live.LiveReviewTests.tick
    plan=test_ai_review_live.LiveReviewTests.plan
    request=test_ai_review_live.LiveReviewTests.request

    def test_backend_photography_can_finish_while_analysis_is_pending(self):
        self.client.demo_mode=False
        self.seed();state=self.tick()
        self.assertEqual(state['images'][0]['ocr_status'],'PENDING')
        self.assertFalse(state['finish_requires_analysis'])
        self.assertTrue(state['can_finish_capture'])
        result=self.web.jobs.session_action('finish',dict(status='COMPLETED'))
        self.assertEqual(result['session']['status'],'COMPLETED')

    def test_backend_upload_and_result_queries_keep_existing_wire_contract(self):
        self.client.demo_mode=False
        job=self.seed();self.assertEqual(job['http_status'],202)
        self.plan(ids=());state=self.tick()
        self.assertEqual(state['images'][0]['ocr_status'],'DONE')
        self.assertTrue(state['images'][0]['analysis']['result']['books'])
        self.assertEqual(self.calls,['/scan-images/IMG-live-root/analysis','/scan-images/IMG-live-root/rescan'])
        self.tick();self.assertEqual(len(self.calls),2)
        self.assertEqual(self.web.jobs.session_action('finish',dict(status='COMPLETED'))['session']['status'],'COMPLETED')


if __name__=='__main__':unittest.main()
