"""Regression: enabled backend poller must not race automatic session initialization."""
import json
import os
from pathlib import Path
from unittest.mock import patch
import unittest

from upload.ai_review import Review
from upload.preview import main, make_server
import test_preview_upload


class StartupOrderTests(unittest.TestCase):
    setUp=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown

    def run_entry(self, directory, key='test-key'):
        url='http://127.0.0.1:'+str(self.mock.server_port)
        with patch.dict(os.environ,HW_BACKEND_URL=url,HW_API_KEY=key,HW_AI_DEMO='0',HW_AI_ANALYSIS='1'),patch('upload.preview.APPROVED_ORIGIN',url),patch('sys.argv',['preview','--manual','--start-session','--port','0','--directory',str(directory)]),patch('upload.preview.time.sleep',side_effect=KeyboardInterrupt):
            main()

    def test_factory_can_defer_poller_without_changing_default(self):
        with patch.object(Review,'start') as start:
            server=make_server(None,self.client,self.root/'deferred',port=0,start_review=False)
            try:
                start.assert_not_called()
                server.review.start();start.assert_called_once()
            finally:server.server_close()
        with patch.object(Review,'start') as start:
            server=make_server(None,self.client,self.root/'default',port=0)
            try:start.assert_called_once()
            finally:server.server_close()

    def test_enabled_backend_poller_starts_only_after_session_is_persisted_and_unlocked(self):
        calls=[];created=self.mock.session_creates;directory=self.root/'entry'
        def start(review):
            self.assertTrue(review.enabled)
            self.assertEqual(review.jobs.session['session']['status'],'IN_PROGRESS')
            self.assertTrue(review.jobs.session_file.exists())
            self.assertTrue(review.jobs.lock.acquire(blocking=False))
            review.jobs.lock.release();calls.append('poller-after-session')
            return review
        with patch.object(Review,'start',autospec=True,side_effect=start):self.run_entry(directory)
        self.assertEqual(calls,['poller-after-session'])
        self.assertEqual(self.mock.session_creates,created+1)
        self.assertFalse(json.loads((directory/'sessions/state.json').read_text())['uncertain'])

    def test_failed_session_auth_never_starts_poller_or_creates_session(self):
        created=self.mock.session_creates
        with patch.object(Review,'start') as start,self.assertRaises(SystemExit) as failure:
            self.run_entry(self.root/'bad-auth',key='invalid-test-key')
        self.assertEqual(failure.exception.code,1)
        start.assert_not_called();self.assertEqual(self.mock.session_creates,created)

    def test_uncertain_existing_session_is_preserved_without_duplicate_post(self):
        directory=self.root/'uncertain';(directory/'sessions').mkdir(parents=True)
        saved=dict(session=None,uncertain=True,robot_id='R001',shelf_id='R-01')
        path=directory/'sessions/state.json';path.write_text(json.dumps(saved));before=path.read_bytes()
        created=self.mock.session_creates
        with patch.object(Review,'start') as start:self.run_entry(directory)
        start.assert_called_once();self.assertEqual(self.mock.session_creates,created)
        self.assertEqual(path.read_bytes(),before)


if __name__=='__main__':unittest.main()
