import contextlib
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
import test_upload
from upload import live_test
from upload.client import Client, APPROVED_ORIGIN, UploadError

class LiveTests(test_upload.UploadTests):
    # Only new tests; reuse fixtures, not inherited regression tests.
    def test_origin_opt_in(self):
        for url,allowed in ((APPROVED_ORIGIN,False),('http://outspoken-giggle-alienable.ngrok-free.dev',True),('https://example.com',True)):
            with self.assertRaises(ValueError):Client(url,'dummy',self.root/'x',allow_remote=allowed)
        c=Client(APPROVED_ORIGIN,'dummy',self.root/'x',allow_remote=True)
        self.assertEqual(c.host,'outspoken-giggle-alienable.ngrok-free.dev')

    def test_live_flow_and_resume(self):
        import cv2
        import numpy as np
        ok,jpeg=cv2.imencode(".jpg",np.zeros((16,16,3),np.uint8))
        self.assertTrue(ok)
        self.image.write_bytes(jpeg.tobytes())
        output=io.StringIO()
        with patch.object(live_test,'PHOTO',self.image),patch.object(live_test,'DIRECTORY',self.root/'live'),patch.object(Client,'from_env',return_value=self.client),patch.object(live_test.time,'sleep'),patch.dict(os.environ,HW_API_KEY='local-test-key',HW_BACKEND_URL=APPROVED_ORIGIN,HW_ALLOW_REMOTE='1'),contextlib.redirect_stdout(output):
            self.assertEqual(live_test.main(),0)
            count=self.server.session_creates
            self.assertEqual(live_test.main(),0)
            self.assertEqual(self.server.session_creates,count)
        state=json.loads((self.root/'live/state.json').read_text())
        self.assertEqual(state['upload_http_status'],202)
        self.assertEqual(state['session']['status'],'COMPLETED')
        self.assertEqual(self.server.requests,1)
        self.assertNotIn('local-test-key',output.getvalue()+json.dumps(state))

# Avoid duplicating inherited cases.
for name in list(test_upload.UploadTests.__dict__):
    if name.startswith('test_') and name not in LiveTests.__dict__:
        setattr(LiveTests,name,None)
