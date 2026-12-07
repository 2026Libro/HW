#!/usr/bin/env python3
"""Opt-in real camera / isolated Mock verification; never touches production sessions."""
import argparse
from datetime import datetime
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--camera',action='store_true',required=True)
    parser.add_argument('--launcher-root',type=Path,default=ROOT)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    from upload.camera_stream import CameraPreview
    from upload.client import Client,new_image_id
    from upload.preview import make_server
    from upload.mock_server import MockServer
    import cv2
    # Share the real launcher's device ownership guard, even from a review checkout.
    lockpath=args.launcher_root/'outputs/launcher/camera.lock'
    with lockpath.open('r') as ownership:
        fcntl.flock(ownership,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if subprocess.run(['fuser','/dev/video0'],capture_output=True).returncode==0:
            parser.exit(1,'Camera already owned; no process was stopped.\n')
        args.output.mkdir(parents=True,exist_ok=False)
        report=dict(target='local Mock; not real backend/AI',started_at=datetime.now().astimezone().isoformat(),photos=[],passed=False)
        camera=None;web=None;mock=None;wt=None;mt=None;reader=None
        stop=Event();stream_sequences=[];stream_errors=[]
        try:
            report['power_before']=subprocess.run(['vcgencmd','get_throttled'],capture_output=True,text=True).stdout.strip()
            mock=MockServer(('127.0.0.1',0),'local-camera-test-key',str(args.output/'mock.sqlite3'))
            mt=Thread(target=mock.serve_forever);mt.start()
            client=Client('http://127.0.0.1:'+str(mock.server_port),'local-camera-test-key',args.output/'ledger.sqlite3')
            client.demo_mode=False
            camera=CameraPreview().start()
            if not camera.status()['available']:raise RuntimeError('No fresh real frame')
            web=make_server(None,client,args.output/'photos',port=0,mode='실제 카메라 / 로컬 Mock 검증',preview=camera)
            wt=Thread(target=web.serve_forever);wt.start()
            session=web.jobs.session_action('start',dict(robot_id='R001',shelf_id='R-01'))['session']
            def stream():
                connection=http.client.HTTPConnection('127.0.0.1',web.server_port,timeout=5)
                try:
                    connection.request('GET','/stream');response=connection.getresponse()
                    if response.status!=200:raise RuntimeError('Stream HTTP error')
                    while not stop.is_set():
                        if response.readline()!=b'--frame\r\n':raise RuntimeError('Bad MJPEG boundary')
                        headers={}
                        while True:
                            line=response.readline()
                            if line==b'\r\n':break
                            if not line:raise RuntimeError('Stream disconnected')
                            key,value=line.decode().split(':',1);headers[key.lower()]=value.strip()
                        raw=response.read(int(headers['content-length']))
                        if not raw.startswith(b'\xff\xd8') or response.read(2)!=b'\r\n':raise RuntimeError('Bad JPEG')
                        stream_sequences.append(int(headers['x-sequence']))
                except Exception as error:
                    if not stop.is_set():stream_errors.append(type(error).__name__)
                finally:connection.close()
            reader=Thread(target=stream,daemon=True);reader.start()
            for mode,count in [('single',3),('best',3),('best',5)]:
                before=camera.sequence
                job=web.jobs.execute(dict(image_id=new_image_id(),scan_session_id=session['id'],slot_id='R-01-01',capture_mode=mode,frame_count=count,quality_policy='observe'))
                image=args.output/'photos'/job['file'];saved=cv2.imread(str(image))
                ids=[tuple(r['sequence']) for r in job['measurement']['frames']]
                assert job['state']=='uploaded' and job['http_status']==202
                assert saved.shape[:2]==(1944,2592)
                assert len(ids)==len(set(ids))==(count if mode=='best' else 1)
                remote=mock.db.execute('SELECT raw FROM images WHERE id=?',(job['image_id'],)).fetchone()[0]
                assert hashlib.sha256(remote).hexdigest()==job['sha256']
                report['photos'].append(dict(image_id=job['image_id'],resolution=[job['width'],job['height']],measurement=job['measurement'],http_status=job['http_status'],stream_sequence_before=before,stream_sequence_after=camera.sequence,raw_bytes_match=True))
            web.jobs.session_action('finish',dict(status='COMPLETED'))
            assert not stream_errors and len(set(stream_sequences))>=3
            assert camera.sequence>report['photos'][0]['stream_sequence_before']
            report.update(passed=True,camera_status=camera.status(),stream_frames=len(stream_sequences),stream_unique_sequences=len(set(stream_sequences)),stream_errors=stream_errors,session_finished=True)
        except Exception as error:
            report['failure_type']=type(error).__name__
            raise
        finally:
            stop.set()
            if camera:camera.close()
            if reader:reader.join(timeout=6)
            if web:web.shutdown();wt.join();web.server_close()
            if mock:mock.shutdown();mt.join();mock.server_close()
            report['power_after']=subprocess.run(['vcgencmd','get_throttled'],capture_output=True,text=True).stdout.strip()
            (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps(dict(passed=report['passed'],photos=len(report['photos']),stream_frames=report.get('stream_frames'),output=str(args.output))))


if __name__=='__main__':main()
