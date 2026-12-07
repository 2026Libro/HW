#!/usr/bin/env python3
"""Isolated real-camera analysis/rescan test. API key: hidden input or process environment only."""
import hashlib
import argparse
from datetime import datetime
import getpass
import http.client
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time
from urllib.parse import urlsplit
import uuid

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from upload.client import Client,AI_DEMO_ORIGIN,new_image_id,UploadError
from upload.camera_stream import CameraPreview
from upload.preview import make_server
from upload.mock_server import MockServer,Handler as MockHandler


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target',choices=('mock','ai'),default='mock')
    parser.add_argument('--borrow-managed-camera',action='store_true',help='Briefly lease an idle managed camera app and restore its supervisor')
    parser.add_argument('--camera',action='store_true',required=True)
    parser.add_argument('--wait-seconds',type=int,default=45)
    parser.add_argument('--max-rescans',type=int,default=2)
    args=parser.parse_args()
    if not 1<=args.wait_seconds<=300 or not 0<=args.max_rescans<=10:parser.error('Invalid test limits')
    if not args.borrow_managed_camera and subprocess.run(['fuser','/dev/video0'],capture_output=True).returncode==0:
        parser.exit(1,'Camera is in use; existing owner was not stopped. Stop via its launcher before this isolated test.\n')
    def interrupted(*_):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupted)
    run_id=datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:4]
    out=ROOT/'outputs/ai-api-tests'/run_id;out.mkdir(parents=True)
    report=dict(test=True,run_id=run_id,target=args.target,actual_camera=True,images=[],partial_images=[],actual_ai_verified=False,passed=False,camera_frame_checks=[])
    from managed_camera_test import CameraLease
    lease=CameraLease(args.borrow_managed_camera)
    mock=None;server=None;camera=None;sid=None;client=None;finished=False
    key=os.environ.get('HW_API_KEY') or (getpass.getpass('AI API key (hidden): ') if args.target=='ai' else 'isolated-test-key')
    os.environ['HW_API_KEY']=key;os.environ['HW_AI_DEMO']='1';os.environ['HW_AI_ANALYSIS']='1'
    if args.target=='mock':
        checks={}
        class AIHandler(MockHandler):
            def do_GET(inner):
                path=urlsplit(inner.path).path
                if path.endswith('/analysis') or path.endswith('/rescan'):
                    if inner.headers.get('X-API-Key')!=inner.server.key:return inner.reply(401,{})
                    image_id=path.split('/')[2]
                    row=inner.server.db.execute('SELECT payload FROM images WHERE id=?',(image_id,)).fetchone()
                    if not row:return inner.reply(404,{})
                    image=json.loads(row[0]);checks[image_id]=checks.get(image_id,0)+(1 if path.endswith('/analysis') else 0)
                    status='PROCESSING' if checks[image_id]<2 else 'DONE'
                    data=dict(image_id=image_id,scan_session_id=image['scan_session_id'],slot_id=image['slot_id'],ocr_status=status,ocr_error=None)
                    first=inner.server.db.execute('SELECT id FROM images ORDER BY rowid LIMIT 1').fetchone()[0]
                    if path.endswith('/analysis'):data.update(result={'book_count':2,'books':[]} if status=='DONE' else None,rescan=None)
                    else:
                        reqs=[dict(request_id='RESCAN-'+str(i),normalized_bbox=r,position='CENTER',target_book_count=1,reason='LOW_IDENTIFICATION_SCORE',priority='NORMAL',instruction='로컬 테스트 대상') for i,r in enumerate([[.18,.18,.2,.6],[.62,.2,.25,.6]],1)] if image_id==first else []
                        data['rescan']=dict(version='rescan-planner-v2',source_image_id=image_id,required=bool(reqs),request_count=len(reqs),requests=reqs)
                    return inner.reply(200,data)
                return super().do_GET()
        mock=MockServer(('127.0.0.1',0),key,str(out/'mock.sqlite3'));mock.RequestHandlerClass=AIHandler
        Thread(target=mock.serve_forever,daemon=True).start();origin='http://127.0.0.1:'+str(mock.server_port)
    else:origin=AI_DEMO_ORIGIN
    def api(path,body):
        c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=30)
        try:
            c.request('POST',path,json.dumps(body).encode(),{'Content-Type':'application/json','X-Camera-Capture':'1'})
            r=c.getresponse();data=json.loads(r.read());
            if r.status!=200:raise RuntimeError('HW '+path+' HTTP '+str(r.status))
            return data
        finally:c.close()
    def wait_analysis(image_id,limit):
        deadline=time.monotonic()+limit;last=None
        while time.monotonic()<deadline:
            state=server.review.snapshot(sid)
            row=next((r for r in state['images'] if r['image_id']==image_id),None)
            progress=(row or {}).get('ocr_status'),(row or {}).get('connection')
            if progress!=last:print('ANALYSIS',image_id,progress,flush=True);last=progress
            if row and row.get('connection')=='ok' and (row['ocr_status']=='FAILED' or (row['ocr_status']=='DONE' and row.get('plan_valid'))):return row
            time.sleep(.3)
        return next((r for r in server.review.snapshot(sid)['images'] if r['image_id']==image_id),None)
    try:
        client=Client(origin,key,out/'ledger.sqlite3',allow_remote=args.target=='ai')
        code,health,_=client._request('GET','/health');report['health_http_status']=code
        report['health']=server_health={k:v for k,v in (health or {}).items() if k in ('status','database','mode','analysis_enabled')}
        print('HEALTH HTTP',code,json.dumps(server_health),flush=True)
        lease.acquire()
        camera=CameraPreview().start()
        if not camera.status()['available']:raise RuntimeError('No fresh camera frame')
        server=make_server(None,client,out/'photos',port=0,mode='분리된 실제 카메라/AI API 검증',preview=camera)
        Thread(target=server.serve_forever,daemon=True).start()
        result=api('/session-start',dict(robot_id='R001',shelf_id='R-01'));sid=result['session']['id'];report['test_session_id']=sid
        before=camera.sequence
        root=api('/upload',dict(image_id=new_image_id(),scan_session_id=sid,slot_id='R-01-01'))
        if root['state']!='uploaded':raise RuntimeError('First image not accepted: '+str(root.get('error',{}).get('http_status')))
        report['images'].append(dict(image_id=root['image_id'],http_status=root['http_status'],captured_at=root['captured_at'],sha256=root['sha256']))
        print('CAPTURE/UPLOAD HTTP',root['http_status'],root['image_id'],flush=True)
        time.sleep(.3);report['camera_frame_checks'].append(camera.sequence>before)
        if args.borrow_managed_camera:
            camera.close();lease.restore()
        if args.target=='ai':
            raw,mime=client.get_image_file(root['image_id'])
            report['root_server_file']=dict(http_status=200,mime=mime,sha256_matches=hashlib.sha256(raw).hexdigest()==root['sha256'])
        analysis=wait_analysis(root['image_id'],args.wait_seconds)
        if args.target=='ai':report['actual_analysis_response_validated']=bool(analysis and analysis.get('analysis'))
        requests=server.review.snapshot(sid)['requests']
        report['rescan_response_validated']=bool(analysis and analysis.get('plan_valid'))
        for req in [r for r in requests if r.get('active') and r['source_image_id']==root['image_id']][:args.max_rescans]:
            if args.borrow_managed_camera:
                lease.acquire();camera=CameraPreview().start()
                if not camera.status()['available']:raise RuntimeError('No fresh recapture frame')
                server.preview=camera;server.jobs.preview=camera
            before_partial=camera.sequence
            job=api('/recapture',dict(image_id=new_image_id(),scan_session_id=sid,slot_id='R-01-01',source_image_id=req['source_image_id'],request_id=req['request_id']))
            if job['state']!='uploaded':raise RuntimeError('Partial image not accepted')
            time.sleep(.3);report['camera_frame_checks'].append(camera.sequence>before_partial)
            if args.borrow_managed_camera:
                camera.close();lease.restore()
            if args.target=='ai':
                raw,mime=client.get_image_file(job['image_id'])
                report.setdefault('partial_server_files',[]).append(dict(image_id=job['image_id'],http_status=200,sha256_matches=hashlib.sha256(raw).hexdigest()==job['sha256']))
            child=wait_analysis(job['image_id'],args.wait_seconds)
            report['partial_images'].append(dict(image_id=job['image_id'],http_status=job['http_status'],captured_at=job['captured_at'],review_link=job['review_link'],ocr_status=(child or {}).get('ocr_status')))
            print('PARTIAL HTTP',job['http_status'],job['image_id'],'status',(child or {}).get('ocr_status'),flush=True)
        state=server.review.snapshot(sid);report['review']=state
        report['camera_sequence_before']=before;report['camera_sequence_after']=camera.sequence
        report['passed']=bool(root['state']=='uploaded' and all(report['camera_frame_checks']) and (args.target=='ai' or (len(report['partial_images'])==2 and state['can_finish_capture'])))
        report['actual_ai_verified']=args.target=='ai' and bool(analysis and analysis.get('ocr_status')=='DONE' and analysis.get('plan_valid'))
        report['actual_partial_analysis_verified']=args.target=='ai' and bool(report['partial_images']) and all(r['ocr_status']=='DONE' for r in report['partial_images'])
        if args.target=='ai' and not report['actual_ai_verified']:
            report['limitation']='촬영/접수 및 실제 응답 형식은 확인했으나 실제 AI 분석 완료·재촬영 계획은 확인되지 않음'
        finish='COMPLETED' if args.target=='mock' and state['can_finish_capture'] else 'INCOMPLETE'
        api('/session-finish',dict(status=finish));report['session_status']=finish;finished=True
    except Exception as error:
        report['error']=client.safe_detail(str(error)) if client else str(type(error).__name__)
        if isinstance(error,UploadError):report['http_status']=error.http_status;report['response']=error.detail
        print('TEST_ERROR',report['error'],flush=True)
    finally:
        if client and sid and not finished:
            try:client.finish_session(sid,'INCOMPLETE');report['session_status']='INCOMPLETE'
            except Exception:report['finish_uncertain']=True
        if server:server.shutdown();server.server_close()
        if camera:camera.close()
        if mock:mock.shutdown();mock.server_close()
        lease.restore();report['managed_camera_restored']=lease.restored
        if client:
            safe=json.loads(json.dumps(report).replace(key,'[REDACTED]'))
        else:safe=report
        (out/'report.json').write_text(json.dumps(safe,ensure_ascii=False,indent=2))
        os.environ.pop('HW_API_KEY',None);print('TEST_REPORT',out/'report.json',flush=True)
    return 0 if report['passed'] else 1

if __name__=='__main__':raise SystemExit(main())
