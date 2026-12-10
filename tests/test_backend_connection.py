"""Slow backend tolerance and failure streaks without network timing sleeps."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from upload.client import Client, UploadError
from upload.preview import SessionConnection, make_server
import test_ai_review_live


class ConnectionTests(unittest.TestCase):
    def test_probe_three_failures_recovery_and_inflight_preserves_state(self):
        with tempfile.TemporaryDirectory() as directory:
            client=Client('http://127.0.0.1:8766','test-key',Path(directory)/'ledger')
            connection=SessionConnection(client)
            self.assertEqual(connection.probe.timeout,20)
            with patch.object(connection.probe,'_request',return_value=(200,{},1)):
                self.assertTrue(connection.check()['available'])
            for failure in range(1,4):
                connection.checked=0
                with patch.object(connection.probe,'_request',side_effect=UploadError('timeout')):
                    self.assertEqual(connection.check()['available'],failure<3)
            connection.checked=0
            with patch.object(connection.probe,'_request',return_value=(200,{},1)):
                self.assertTrue(connection.check()['available'])
            self.assertEqual(connection.failures,0)
            connection.checked=0;connection.lock.acquire()
            try:self.assertTrue(connection.check()['available'])
            finally:connection.lock.release()

    def test_health_cache_limits_requests_without_locking_camera(self):
        with tempfile.TemporaryDirectory() as directory:
            client = Client('http://127.0.0.1:8766', 'test-key', Path(directory)/'ledger')
            connection = SessionConnection(client)
            with patch('upload.preview.time.monotonic', return_value=100), patch.object(connection.probe, '_request', return_value=(200, {}, 1)) as request:
                self.assertTrue(connection.check()['available'])
                for _ in range(100): connection.check()
                self.assertEqual(request.call_count, 1)
                with patch('upload.preview.time.monotonic', return_value=110):connection.check()
                self.assertEqual(request.call_count, 2)

    def test_loopback_analysis_defaults_on_and_explicit_opt_out(self):
        with tempfile.TemporaryDirectory() as directory:
            client=Client('http://127.0.0.1:8766','test-key',Path(directory)/'ledger')
            for flag in ('1','0'):
                with patch.dict('os.environ',{'HW_AI_ANALYSIS':flag}):
                    server=make_server(None,client,Path(directory)/flag,port=0,start_review=False)
                try:self.assertEqual(server.review.enabled,flag=='1')
                finally:server.server_close()


class AnalysisConnectionTests(unittest.TestCase):
    setUp=test_ai_review_live.LiveReviewTests.setUp
    tearDown=test_ai_review_live.LiveReviewTests.tearDown
    setUpBase=test_ai_review_live.LiveReviewTests.setUpBase
    seed=test_ai_review_live.LiveReviewTests.seed
    tick=test_ai_review_live.LiveReviewTests.tick
    request=test_ai_review_live.LiveReviewTests.request
    def test_analysis_three_failures_and_recovery(self):
        self.seed()
        self.assertEqual(self.review.client.timeout,20)
        for failure in range(1,4):
            with patch.object(self.review.client,'get_analysis',side_effect=UploadError('timeout')):
                state=self.tick()['images'][0]
            self.assertEqual(state['failures'],failure)
            self.assertEqual(state['connection'],'unknown' if failure==3 else 'checking')
        state=self.tick()['images'][0]
        self.assertEqual(state['connection'],'ok');self.assertEqual(state['failures'],0)
