"""Documented AI contract tests. Local authenticated server, no external API/key."""
import copy
import json
import time
import unittest
from unittest.mock import patch
from urllib.parse import unquote,urlsplit

from upload.ai_review import Review,bbox,capture_root
from upload.client import UploadError
from upload.mock_server import Handler as MockHandler
from upload.preview import Jobs
import test_preview_upload


class LiveReviewTests(unittest.TestCase):
    setUpBase=test_preview_upload.PreviewTests.setUp
    tearDown=test_preview_upload.PreviewTests.tearDown
    request=test_preview_upload.PreviewTests.request

    def setUp(self):
        self.setUpBase()
        self.statuses={};self.plans={};self.errors={};self.calls=[];self.bad_identity=False
        outer=self
        class AIHandler(MockHandler):
            def do_GET(inner):
                path=unquote(urlsplit(inner.path).path)
                if path.endswith('/file'):
                    if inner.headers.get('X-API-Key')!=inner.server.key:return inner.reply(401,{})
                    if getattr(outer,'file_error',False):return inner.reply(401,{'detail':inner.server.key})
                    row=inner.server.db.execute('SELECT raw FROM images WHERE id=?',(path.split('/')[2],)).fetchone()
                    if not row:return inner.reply(404,{})
                    data=getattr(outer,'file_override',None) or row[0]
                    inner.send_response(200);inner.send_header('Content-Type','image/jpeg');inner.send_header('Content-Length',str(len(data)));inner.end_headers();inner.wfile.write(data);return
                if path.endswith('/analysis') or path.endswith('/rescan'):
                    if inner.headers.get('X-API-Key')!=inner.server.key:return inner.reply(401,{})
                    outer.calls.append(path)
                    if path in outer.errors:return inner.reply(outer.errors.pop(path),{'unrecognized_error_schema':True})
                    image_id=path.split('/')[2]
                    row=inner.server.db.execute('SELECT payload FROM images WHERE id=?',(image_id,)).fetchone()
                    if not row:return inner.reply(404,{})
                    image=json.loads(row[0]);status=outer.statuses.get(image_id,'PENDING')
                    result=dict(image_id='IMG-wrong' if outer.bad_identity else image_id,scan_session_id=image['scan_session_id'],slot_id=image['slot_id'],ocr_status=status,ocr_error='analysis failed' if status=='FAILED' else None)
                    if path.endswith('/analysis'):
                        result.update(result={'image_width':2592,'image_height':1944,'book_count':2,'not_found_count':1,'books':[dict(anchor_id='A001',bbox=[259,588,140,1089],bbox_format='xywh',title_candidate='실제 필드 테스트 후보',call_number_candidate='811.86 테스트',score=.68,identification_status='SUGGESTED')]} if status=='DONE' else None,rescan=None)
                    else:result['rescan']=outer.plans.get(image_id,dict(version='rescan-planner-v2',source_image_id=image_id,required=False,request_count=0,requests=[]))
                    return inner.reply(200,result)
                return super().do_GET()
        self.mock.RequestHandlerClass=AIHandler
        self.client.demo_mode=True
        self.review=self.web.review
        self.review.enabled=True

    def seed(self,image_id='IMG-live-root',slot='R-01-01'):
        return self.web.jobs.execute(dict(image_id=image_id,scan_session_id=self.session,slot_id=slot))

    def tick(self):
        self.review.due.clear();self.review.poll_once()
        return self.review.snapshot(self.session)

    def plan(self,image_id='IMG-live-root',ids=('RESCAN-001','RESCAN-002')):
        self.statuses[image_id]='DONE'
        self.plans[image_id]=dict(version='rescan-planner-v2',source_image_id=image_id,required=bool(ids),request_count=len(ids),target_book_count=len(ids)*2,coverage_verified=False,requests=[dict(request_id=r,normalized_bbox=[.2,.1,.25,.6],position='CENTER_LEFT',target_book_count=2,priority='NORMAL',reason='LOW_IDENTIFICATION_SCORE',instruction='실제 응답용 테스트 안내') for r in ids])

    def test_statuses_interval_identity_errors_and_finish(self):
        self.seed();s=self.tick();self.assertEqual(s['images'][0]['ocr_status'],'PENDING')
        n=len(self.calls);self.review.poll_once();self.assertEqual(len(self.calls),n)
        self.statuses['IMG-live-root']='PROCESSING';self.assertEqual(self.tick()['images'][0]['ocr_status'],'PROCESSING')
        self.assertEqual(self.request('POST','/session-finish',dict(status='COMPLETED'))[0],400)
        self.plan(ids=());s=self.tick();self.assertTrue(s['can_finish_capture']);self.assertFalse(s['final_review_supported']);self.assertEqual(s['final_review_status'],'UNSUPPORTED')
        self.review.refresh();self.bad_identity=True;s=self.tick();self.assertEqual(s['images'][0]['connection'],'unknown');self.assertFalse(s['can_finish_capture'])
        self.bad_identity=False;s=self.tick();self.assertTrue(s['can_finish_capture'])
        self.assertEqual(self.request('POST','/session-finish',dict(status='COMPLETED'))[0],200)
        before=len(self.calls);self.review.poll_once();self.assertEqual(len(self.calls),before)

    def test_failed_analysis_no_fake_rescan_and_incomplete(self):
        self.seed();self.statuses['IMG-live-root']='FAILED';s=self.tick()
        self.assertEqual(s['images'][0]['ocr_status'],'FAILED');self.assertFalse(s['can_finish_capture'])
        self.assertFalse(any(p.endswith('/rescan') for p in self.calls))
        self.assertEqual(self.request('POST','/session-finish',dict(status='INCOMPLETE'))[0],200)

    def test_partial_new_photo_retry_preserves_id_time_and_link(self):
        self.seed();self.plan();s=self.tick();self.assertEqual(s['remaining_requests'],2)
        self.mock.failures=[503]*3
        payload=dict(image_id='IMG-live-partial',scan_session_id=self.session,slot_id='R-01-01',source_image_id='IMG-live-root',request_id='RESCAN-001')
        status,raw=self.request('POST','/recapture',payload);job=json.loads(raw)
        self.assertEqual(status,200);self.assertEqual(job['state'],'failed');self.assertEqual(job['review_link']['capture_round'],2)
        self.assertEqual(job['review_link']['initial_image_id'],'IMG-live-root');self.assertEqual(job['review_link']['previous_image_id'],'IMG-live-root')
        original=(self.root/'images'/job['file']).read_bytes();stamp=job['captured_at']
        s=self.tick();r=next(r for r in s['requests'] if r['request_id']=='RESCAN-001');self.assertEqual(r['capture_state'],'CAPTURED');self.assertEqual(r['upload_state'],'FAILED_OR_PENDING');self.assertIsNone(r['resolved'])
        duplicate={**payload,'image_id':'IMG-other-photo'}
        self.assertEqual(self.request('POST','/recapture',duplicate)[0],400)
        with patch.object(self.web.jobs.preview,'snapshot',side_effect=AssertionError('Retry must not recapture'),create=True):
            code,raw=self.request('POST','/upload',dict(image_id='IMG-live-partial'))
        sent=json.loads(raw);self.assertEqual(sent['state'],'uploaded');self.assertEqual(sent['captured_at'],stamp)
        self.assertEqual((self.root/'images'/sent['file']).read_bytes(),original)
        self.assertEqual(sent['image_id'],payload['image_id']);self.assertEqual(sent['scan_session_id'],self.session);self.assertEqual(sent['slot_id'],'R-01-01')
        s=self.tick();self.assertEqual(s['remaining_requests'],1)
        row=self.mock.db.execute('SELECT payload,raw FROM images WHERE id=?',('IMG-live-partial',)).fetchone();self.assertEqual(row[1],original)
        self.assertNotIn('parent_image_id',row[0]);self.assertNotIn('capture_round',row[0]);self.assertNotIn('rescan_request_id',row[0])
        self.plan('IMG-live-partial',ids=());s=self.tick();r=next(r for r in s['requests'] if r['request_id']=='RESCAN-001')
        self.assertEqual(r['analysis_state'],'DONE');self.assertIsNone(r['resolved']);self.assertFalse(s['can_finish_capture'])

    def test_multiple_source_keys_persistence_and_no_resolution_inference(self):
        self.seed();self.plan(ids=('RESCAN-001',));self.tick()
        for image_id,source in [('IMG-part2','IMG-live-root'),('IMG-part3','IMG-part2')]:
            payload=dict(image_id=image_id,scan_session_id=self.session,slot_id='R-01-01',source_image_id=source,request_id='RESCAN-001')
            code,raw=self.request('POST','/recapture',payload);self.assertEqual(code,200,raw)
            self.plan(image_id,ids=('RESCAN-001',) if image_id=='IMG-part2' else ());self.tick()
        s=self.review.snapshot(self.session);self.assertEqual(len(s['requests']),2);self.assertEqual(s['remaining_requests'],0)
        self.assertTrue(s['can_finish_capture']);self.assertTrue(all(r['resolved'] is None for r in s['requests']))
        job=json.loads((self.root/'images/IMG-part3.json').read_text());self.assertEqual(job['review_link']['capture_round'],3);self.assertEqual(job['review_link']['initial_image_id'],'IMG-live-root');self.assertEqual(job['review_link']['previous_image_id'],'IMG-part2')
        restored=Review(self.web.jobs,enabled=True);s2=restored.snapshot(self.session)
        self.assertEqual(s2['remaining_requests'],0);self.assertFalse(s2['can_finish_capture']) # must revalidate after restart
        restored.due.clear();restored.poll_once();self.assertTrue(restored.snapshot(self.session)['can_finish_capture'])

    def test_independent_normal_roots_rounds_slots_sessions_and_poll_dedup(self):
        self.seed();self.plan(ids=('RESCAN-001',));self.tick()
        self.seed('IMG-new-root');self.plan('IMG-new-root',ids=('RESCAN-001',));self.tick()
        before=self.review.snapshot(self.session)
        self.assertEqual(before['remaining_requests'],2)
        for _ in range(3):self.review.refresh();self.tick()
        self.assertEqual(self.review.snapshot(self.session)['remaining_requests'],2)
        payload=dict(image_id='IMG-new-part',scan_session_id=self.session,slot_id='R-01-01',source_image_id='IMG-new-root',request_id='RESCAN-001')
        status,raw=self.request('POST','/recapture',payload);self.assertEqual(status,200,raw)
        link=json.loads(raw)['review_link']
        self.assertEqual(link['initial_image_id'],'IMG-new-root');self.assertEqual(link['previous_image_id'],'IMG-new-root');self.assertEqual(link['capture_round'],2)
        self.plan('IMG-new-part',ids=());self.tick()
        self.assertEqual(self.review.snapshot(self.session)['remaining_requests'],1)
        self.seed('IMG-other-slot','R-01-02');self.plan('IMG-other-slot',ids=('RESCAN-001',));self.tick()
        self.assertEqual(self.review.snapshot(self.session,'R-01-02')['remaining_requests'],1)
        self.assertTrue(all(r['slot_id']=='R-01-02' for r in self.review.snapshot(self.session,'R-01-02')['requests']))
        self.assertEqual(self.review.snapshot('different-session')['requests'],[])
        self.assertEqual(self.review.snapshot('different-session')['images'],[])
        records=[dict(image_id='IMG-old',scan_session_id='s',slot_id='R-01-01'),dict(image_id='IMG-new',scan_session_id='s',slot_id='R-01-01'),dict(image_id='IMG-child',scan_session_id='s',slot_id='R-01-01',review_link=dict(initial_image_id='IMG-old',source_image_id='IMG-new',capture_round=9))]
        self.assertEqual(capture_root(records[-1],records),'IMG-new')
        self.assertTrue(all(r['resolved'] is None for r in self.review.snapshot(self.session)['requests']))

    def test_authenticated_file_proxy_matches_rejects_mismatch_and_redacts(self):
        job=self.seed();self.tick()
        code,data=self.request('GET','/jobs/IMG-live-root/server-original')
        self.assertEqual(code,200);self.assertEqual(data,(self.root/'images'/job['file']).read_bytes())
        self.file_override=b'\xff\xd8\xffchanged\xff\xd9'
        code,data=self.request('GET','/jobs/IMG-live-root/server-original');self.assertEqual(code,502)
        self.file_override=None;self.file_error=True
        code,data=self.request('GET','/jobs/IMG-live-root/server-original');self.assertEqual(code,502);self.assertNotIn(self.client.key.encode(),data)
        self.file_error=False
        self.web.jobs.session['session']['id']='different'
        self.assertEqual(self.request('GET','/jobs/IMG-live-root/server-original')[0],409)

    def test_latest_only_stops_old_poll_and_discards_late_old_result(self):
        self.seed();self.review.latest_only=True;actual=self.review.client.get_analysis
        def captured_during_old_request(*args):
            data=actual(*args);self.seed('IMG-newest');return data
        with patch.object(self.review.client,'get_analysis',side_effect=captured_during_old_request):self.tick()
        self.assertIsNone(self.review.state['images']['IMG-live-root']['ocr_status'])
        old_count=self.calls.count('/scan-images/IMG-live-root/analysis')
        for _ in range(3):self.tick()
        self.assertEqual(self.calls.count('/scan-images/IMG-live-root/analysis'),old_count)
        self.assertEqual(self.review.state['images']['IMG-newest']['ocr_status'],'PENDING')

    def test_unknown_old_missing_bbox_and_network_recovery(self):
        self.seed();self.plan();self.plans['IMG-live-root'].pop('version');self.plans['IMG-live-root']['requests'][0].pop('normalized_bbox')
        s=self.tick();self.assertIsNone(s['requests'][0]['region']);self.assertTrue(s['images'][0]['warnings'])
        self.review.refresh();self.errors['/scan-images/IMG-live-root/rescan']=503;s=self.tick()
        self.assertEqual(s['images'][0]['ocr_status'],'DONE');self.assertEqual(s['images'][0]['error']['http_status'],503)
        self.assertFalse(s['can_finish_capture']);self.assertEqual(self.tick()['images'][0]['connection'],'ok')
        self.review.refresh();self.plans['IMG-live-root']={'previous_format_is_unknown':[]};s=self.tick();self.assertFalse(s['images'][0]['plan_valid']);self.assertFalse(s['can_finish_capture'])
        self.assertIsNone(bbox([0,0,2,1]));self.assertIsNone(bbox([True,0,.2,.4]));self.assertIsNone(bbox([0,0,float('nan'),.5]));self.assertEqual(bbox([.2,.1,.3,.4])['width'],.3)

    def test_session_changes_cancel_late_reply_and_redact(self):
        self.seed();actual=self.review.client.get_analysis
        def switched(*args):
            data=actual(*args);self.web.jobs.session['session']['status']='INCOMPLETE';return data
        with patch.object(self.review.client,'get_analysis',side_effect=switched):self.tick()
        self.assertIsNone(self.review.state['images']['IMG-live-root']['ocr_status'])
        self.assertNotIn(self.client.key,self.review.file.read_text())
