"""New contract/session tests, alongside the retained 22 regression cases."""
import json
from pathlib import Path
import os
import sqlite3
import unittest
from unittest.mock import patch
import test_upload
from upload.client import Client, UploadError, new_image_id
from upload.preview import Jobs
from camera.camera_preview import Preview
import numpy as np


class ApiTests(unittest.TestCase):
    setUp = test_upload.UploadTests.setUp
    tearDown = test_upload.UploadTests.tearDown
    make_client = test_upload.UploadTests.make_client
    send = test_upload.UploadTests.send

    def test_session_lifecycle_and_server_id(self):
        created=self.client.create_session('R001','R-02')
        self.assertEqual(self.client.get_session(created['id']),created)
        self.assertEqual(self.client.list_sessions('R-02')['items'][0]['id'],created['id'])
        finished=self.client.finish_session(created['id'])
        self.assertEqual(finished['status'],'COMPLETED')
        self.assertIsNotNone(finished['finished_at'])

    def test_incomplete_and_upload_to_finished(self):
        self.assertEqual(self.client.finish_session(self.session,'INCOMPLETE')['status'],'INCOMPLETE')
        with self.assertRaisesRegex(UploadError,'409'):self.send()

    def test_robot_binding_and_formats(self):
        with self.assertRaisesRegex(UploadError,'403'):self.client.create_session('R002','R-01')
        for robot,shelf in (('robot','R-01'),('R001','shelf-A')):
            with self.assertRaises(ValueError):self.client.create_session(robot,shelf)
        for image_id,slot in (('plain-uuid','R-01-01'),('img-1','R-01-01'),('IMG-'+'x'*41,'R-01-01'),('IMG-good','slot-R-01')):
            with self.assertRaises(ValueError):self.send(image_id=image_id,slot=slot)
        self.assertEqual(self.server.requests,0)

    def test_202_acceptance_is_not_ocr_done(self):
        result=self.send()
        self.assertEqual(result['http_status'],202)
        self.assertEqual(result['image']['ocr_status'],'PENDING')
        self.assertEqual(self.client.list_images(self.session)[0]['id'],'IMG-1')
        self.assertEqual(self.client.get_image('IMG-1')['ocr_status'],'PENDING')

    def test_200_duplicate_and_unspecified_body(self):
        self.send();self.server.duplicate_body=False
        c=Client(self.url,'local-test-key',self.root/'new.sqlite3')
        result=self.send(c)
        self.assertEqual(result['http_status'],200)
        self.assertEqual(result['image']['id'],'IMG-1')
        self.assertEqual(self.server.db.execute('SELECT COUNT(*) FROM images').fetchone()[0],1)

    def test_200_unspecified_json_body_is_reconciled(self):
        self.send();self.server.duplicate_body={'message':'already accepted'}
        c=Client(self.url,'local-test-key',self.root/'new.sqlite3')
        self.assertEqual(self.send(c)['image']['id'],'IMG-1')

    def test_rejected_creation_does_not_leave_uncertainty(self):
        p=Preview(np.zeros((16,16,3),np.uint8));jobs=Jobs(p,self.client,self.root/'jobs')
        with self.assertRaises(UploadError):jobs.session_action('start',dict(robot_id='R002',shelf_id='R-01'))
        self.assertFalse(jobs.session['uncertain'])
        self.assertEqual(jobs.session_action('start',dict(robot_id='R001',shelf_id='R-01'))['session']['status'],'IN_PROGRESS')
        p.close()

    def test_all_ocr_states_and_failed_is_still_accepted(self):
        self.send()
        for status in ('PROCESSING','FAILED','DONE'):
            self.server.set_ocr_status('IMG-1',status)
            self.assertEqual(self.client.get_image('IMG-1')['ocr_status'],status)
            self.assertEqual(self.send()['status'],'already_uploaded')
        self.assertEqual(self.server.requests,1)

    def test_confirmed_authentication_header(self):
        self.assertEqual(self.client.auth_header, 'X-API-Key')
        with patch.dict(os.environ,dict(HW_BACKEND_URL=self.url,HW_API_KEY='local-test-key',HW_AUTH_HEADER='X-Admin-Token')):
            with self.assertRaises(ValueError):Client.from_env(self.root/'configured.sqlite3')

    def test_configurable_local_and_mock_size_limits(self):
        c=self.make_client(max_bytes=self.image.stat().st_size-1)
        with self.assertRaises(ValueError):self.send(c)
        self.server.max_bytes=self.image.stat().st_size-1
        with self.assertRaisesRegex(UploadError,'413'):self.send()
        self.assertEqual(self.server.requests,0)

    def test_same_slot_changed_content_returns_existing(self):
        self.send();self.image.write_bytes(self.image.read_bytes().replace(b'IDAT',b'IDBX'))
        c=Client(self.url,'local-test-key',self.root/'different-ledger.sqlite3')
        self.assertEqual(self.send(c)['http_status'],200)
        self.assertEqual(self.server.db.execute('SELECT COUNT(*) FROM images').fetchone()[0],1)

    def test_confirmed_limit(self):
        from upload.client import MAX_BYTES
        self.assertEqual(MAX_BYTES,20_971_520)
        with self.assertRaises(ValueError):self.make_client(max_bytes=MAX_BYTES+1)

    def test_server_returns_original_despite_changed_content_and_time(self):
        first=self.send()['image']
        raw=self.image.read_bytes()
        self.image.write_bytes(raw.replace(b'IDAT',b'IDBX'))
        c=Client(self.url,'local-test-key',self.root/'fresh.sqlite3')
        result=c.upload(self.image,self.session,'R-01-01','2026-12-02T01:00:00+09:00','IMG-1')
        self.assertEqual(result['http_status'],200)
        self.assertEqual(result['image'],first)
        self.assertEqual(self.server.db.execute('SELECT raw FROM images').fetchone()[0],raw)

    def test_server_cross_session_and_slot_conflict_code(self):
        from urllib.parse import urlencode
        self.send()
        other=self.client.create_session('R001','R-02')['id']
        for session,slot in ((other,'R-02-01'),(other,'R-01-01'),(self.session,'R-01-02')):
            import http.client
            conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
            try:
                query=urlencode(dict(image_id='IMG-1',slot_id=slot,captured_at='2026-12-01T15:00:00+09:00'))
                conn.request('POST','/scan-sessions/'+session+'/images?'+query,self.image.read_bytes(),
                             {'X-API-Key':'local-test-key','Content-Type':'image/png'})
                response=conn.getresponse()
                self.assertEqual(response.status,409)
                self.assertEqual(json.loads(response.read())['code'],'DUPLICATE_REQUEST')
            finally:conn.close()

    def test_duplicate_after_both_terminal_states(self):
        for status in ('COMPLETED','INCOMPLETE'):
            session=self.client.create_session('R001','R-01')['id']
            image_id='IMG-'+status
            first=self.client.upload(self.image,session,'R-01-01','2026-12-01T15:00:00+09:00',image_id)['image']
            self.client.finish_session(session,status)
            c=Client(self.url,'local-test-key',self.root/(status+'.sqlite3'))
            result=c.upload(self.image,session,'R-01-01','2026-12-01T15:00:00+09:00',image_id)
            self.assertEqual(result['http_status'],200)
            self.assertEqual(result['image'],first)

    def test_client_rejects_changed_content_or_time_before_network(self):
        self.send();count=self.server.requests
        with self.assertRaises(UploadError):
            self.client.upload(self.image,self.session,'R-01-01','2026-12-02T00:00:00+09:00','IMG-1')
        self.image.write_bytes(self.image.read_bytes().replace(b'IDAT',b'IDBX'))
        with self.assertRaises(UploadError):self.send()
        self.assertEqual(self.server.requests,count)

    def test_web_retry_after_response_loss_and_session_end(self):
        p=Preview(np.zeros((16,16,3),np.uint8));jobs=Jobs(p,self.client,self.root/'jobs')
        jobs.session_action('resume',dict(session_id=self.session,robot_id='R001',shelf_id='R-01'))
        data=dict(image_id='IMG-web-end',scan_session_id=self.session,slot_id='R-01-01')
        real_upload=self.client.upload
        def lost(*args):
            real_upload(*args)
            raise UploadError('response lost')
        try:
            with patch.object(self.client,'upload',side_effect=lost):
                self.assertEqual(jobs.execute(data)['state'],'failed')
            self.client.finish_session(self.session,'INCOMPLETE')
            jobs.client=Client(self.url,'local-test-key',self.root/'recovered.sqlite3')
            result=jobs.execute(dict(image_id=data['image_id']))
            self.assertEqual(result['state'],'uploaded')
            self.assertEqual(result['http_status'],200)
            with self.assertRaises(ValueError):jobs.execute(dict(data,slot_id='R-01-02'))
        finally:p.close()

    def test_session_creation_is_not_retried(self):
        with patch.object(self.client,'_request',side_effect=UploadError('unknown')) as request:
            with self.assertRaises(UploadError):self.client.create_session('R001','R-01')
            self.assertEqual(request.call_count,1)
            self.assertNotIn('retry',request.call_args.kwargs)

    def test_remote_is_blocked_for_all_operations(self):
        with patch('http.client.HTTPSConnection',side_effect=AssertionError('No remote network')):
            with self.assertRaises(ValueError):Client('https://outspoken-giggle-alienable.ngrok-free.dev','unused',self.root/'x')

    def test_captured_contract_excerpt(self):
        spec=json.loads((Path(__file__).parent/'fixtures/backend-openapi.json').read_text())
        op=spec['paths']['/scan-sessions/{session_id}/images']['post']
        self.assertEqual(set(op['requestBody']['content']),{'image/jpeg','image/png'})
        self.assertTrue({'202','200'}<=set(op['responses']))
        self.assertEqual({p['name']:p['in'] for p in op['parameters']},dict(session_id='path',slot_id='query',captured_at='query',image_id='query'))
        self.assertEqual(spec['components']['securitySchemes']['APIKeyHeader']['name'],'X-Admin-Token')

    def test_jobs_session_recovery_and_duplicate_start(self):
        p=Preview(np.zeros((16,16,3),np.uint8))
        jobs=Jobs(p,self.client,self.root/'jobs')
        record=jobs.session_action('start',dict(robot_id='R001',shelf_id='R-01'))
        with self.assertRaises(ValueError):jobs.session_action('start',dict(robot_id='R001',shelf_id='R-01'))
        recovered=Jobs(p,self.client,self.root/'jobs')
        self.assertEqual(recovered.session_action('status',{})['session']['id'],record['session']['id'])
        self.assertEqual(recovered.session_action('finish',dict(status='COMPLETED'))['session']['status'],'COMPLETED')
        p.close()

    def test_ambiguous_start_is_persisted_and_reconciled(self):
        p=Preview(np.zeros((16,16,3),np.uint8));jobs=Jobs(p,self.client,self.root/'jobs')
        with patch.object(self.client,'create_session',side_effect=UploadError('timeout')):
            with self.assertRaises(UploadError):jobs.session_action('start',dict(robot_id='R001',shelf_id='R-01'))
        recovered=Jobs(p,self.client,self.root/'jobs')
        with self.assertRaises(ValueError):recovered.session_action('start',dict(robot_id='R001',shelf_id='R-01'))
        state=recovered.session_action('status',{})
        self.assertTrue(state['uncertain']);self.assertTrue(state['candidates'])
        found=recovered.session_action('resume',dict(session_id=self.session,robot_id='R001',shelf_id='R-01'))
        self.assertFalse(found['uncertain'])
        p.close()

    def test_finish_blocked_by_unaccepted_job_and_legacy_preserved(self):
        p=Preview(np.zeros((16,16,3),np.uint8));jobs=Jobs(p,self.client,self.root/'jobs')
        jobs.session_action('resume',dict(session_id=self.session,robot_id='R001',shelf_id='R-01'))
        data=dict(image_id=new_image_id(),scan_session_id=self.session,slot_id='R-01-01')
        self.server.failures=[503]*3
        self.assertEqual(jobs.execute(data)['state'],'failed')
        with self.assertRaises(ValueError):jobs.session_action('finish',dict(status='COMPLETED'))
        with self.assertRaises(ValueError):jobs.execute(dict(data,image_id=new_image_id()))
        self.assertEqual(jobs.execute(dict(image_id=data['image_id']))['state'],'uploaded')
        self.assertEqual(jobs.session_action('finish',dict(status='COMPLETED'))['session']['status'],'COMPLETED')
        p.close()

    def test_mock_stores_exact_raw_image(self):
        self.send()
        stored=self.server.db.execute('SELECT raw FROM images WHERE id=?',('IMG-1',)).fetchone()[0]
        self.assertEqual(stored,self.image.read_bytes())


if __name__=='__main__':unittest.main()
