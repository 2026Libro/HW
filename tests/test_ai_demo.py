import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from threading import Thread
import numpy as np
from upload.client import Client, AI_DEMO_ORIGIN, APPROVED_ORIGIN
from upload.mock_server import MockServer, Handler
from upload.preview import Jobs
from camera.camera_preview import Preview

class DemoTests(unittest.TestCase):
 def test_post_only_lifecycle(self):
  with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'HW_AI_DEMO':'1'}):
   root=Path(directory)
   with MockServer(('127.0.0.1',0),'dummy') as server:
    thread=Thread(target=server.serve_forever);thread.start()
    try:
     client=Client('http://127.0.0.1:'+str(server.server_port),'dummy',root/'ledger.sqlite3')
     jobs=Jobs(Preview(np.zeros((48,64,3),dtype=np.uint8)),client,root/'jobs')
     with patch.object(Handler,'do_GET',side_effect=AssertionError('GET not supported')):
      result=jobs.session_action('start',dict(robot_id='R001',shelf_id='R-01'))
      self.assertTrue(result['lookup_unavailable'])
      job=jobs.execute(dict(image_id='IMG-demo',scan_session_id=result['session']['id'],slot_id='R-01-01'))
      self.assertEqual(job['state'],'uploaded')
      self.assertEqual(jobs.session_action('status',{})['images'][0]['id'],'IMG-demo')
      jobs=Jobs(jobs.preview,client,root/'jobs')
      self.assertEqual(jobs.session_action('finish',dict(status='COMPLETED'))['session']['status'],'COMPLETED')
      self.assertEqual(jobs.session_action('finish',dict(status='COMPLETED'))['session']['status'],'COMPLETED')
    finally:server.shutdown();thread.join()
 def test_demo_header_and_original_origin(self):
  with tempfile.TemporaryDirectory() as directory:
   with patch.dict(os.environ, {'HW_AI_DEMO':'1'}):
    client=Client(AI_DEMO_ORIGIN,'dummy',Path(directory)/'ledger',allow_remote=True)
    with patch('upload.client.http.client.HTTPSConnection') as connection:
     response=connection.return_value.getresponse.return_value
     response.status=200;response.read.return_value=b'{}'
     client._request('GET','/health')
     self.assertEqual(connection.return_value.request.call_args.kwargs['headers']['ngrok-skip-browser-warning'],'true')
   with patch.dict(os.environ, {'HW_AI_DEMO':'0'}):
    self.assertFalse(Client(APPROVED_ORIGIN,'dummy',Path(directory)/'ledger',allow_remote=True).demo_mode)
 def test_lost_finish_cannot_be_repeated(self):
  from upload.client import UploadError
  with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'HW_AI_DEMO':'1'}):
   client=Client('http://127.0.0.1:1','dummy',Path(directory)/'ledger')
   jobs=Jobs(None,client,Path(directory)/'jobs')
   jobs.session=dict(session=dict(id='SCAN-demo',status='IN_PROGRESS'),uncertain=False)
   with patch.object(client,'finish_session',side_effect=UploadError('timeout')) as finish:
    with self.assertRaises(UploadError):jobs.session_action('finish',dict(status='COMPLETED'))
    with self.assertRaises(ValueError):jobs.session_action('finish',dict(status='COMPLETED'))
    self.assertEqual(finish.call_count,1)

if __name__=='__main__':unittest.main(verbosity=2)
