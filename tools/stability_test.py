#!/usr/bin/env python3
"""Five real-camera captures with continuous MJPEG, using a distinct test session."""
import argparse
from datetime import datetime
import getpass
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def power_status():
    try:
        return subprocess.run(['vcgencmd','get_throttled'], capture_output=True,text=True,timeout=3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 'unavailable'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target',choices=('mock','ai'),default='mock')
    parser.add_argument('--inject-worker-exit',action='store_true',help='Exercise USB reader recovery after third capture')
    parser.add_argument('--soak-seconds',type=int,default=0,help='Idle duration before retrying a preserved failed real photo (Mock only)')
    args=parser.parse_args()
    if args.soak_seconds and args.target!='mock':parser.error('Long idle fault-injection test uses an isolated Mock')
    os.chdir(ROOT)
    occupied=subprocess.run(['fuser','/dev/video0'],capture_output=True)
    if occupied.returncode==0:
        parser.exit(1,'Camera is in use. Stop the existing camera via its launcher before this isolated test.\n')
    from upload.camera_stream import CameraPreview
    from upload.client import Client, AI_DEMO_ORIGIN
    from upload.preview import make_server
    from upload.mock_server import MockServer
    import cv2
    run_id=datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:4]
    directory=ROOT/'outputs'/'stability-tests'/run_id
    directory.mkdir(parents=True,exist_ok=False)
    os.environ['HW_AI_DEMO']='1'
    os.environ['HW_AI_ANALYSIS']='0'  # camera/transport-only test; AI workflow has its own verifier
    mock=None;mock_thread=None;camera=None;server=None;web_thread=None
    if args.target=='mock':
        key='local-stability-test-key'
        mock=MockServer(('127.0.0.1',0),key,str(directory/'mock.sqlite3'))
        base_handler=mock.RequestHandlerClass
        class HealthFlapHandler(base_handler):
            def do_GET(inner):
                if inner.path=='/health' and getattr(inner.server,'health_down',False):return inner.reply(503,{})
                return super().do_GET()
        mock.RequestHandlerClass=HealthFlapHandler
        mock_thread=Thread(target=mock.serve_forever);mock_thread.start()
        origin='http://127.0.0.1:'+str(mock.server_port)
    else:
        origin=AI_DEMO_ORIGIN
        key=os.environ.get('HW_API_KEY') or getpass.getpass('AI test API key (hidden): ')
    report=dict(test=True,run_id=run_id,target=args.target,origin=origin,power_before=power_status(),photos=[],passed=False)
    stop_reader=Event();stream_errors=[];stream_frames=[];reader=None
    def api(method,path,data=None):
        connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=30)
        try:
            body=json.dumps(data).encode() if data is not None else None
            connection.request(method,path,body,{'Content-Type':'application/json','X-Camera-Capture':'1'})
            response=connection.getresponse();raw=response.read()
            payload=json.loads(raw) if raw else None
            if response.status!=200:raise RuntimeError('Local API HTTP '+str(response.status)+': '+str(payload))
            return payload
        finally:connection.close()
    def stream_reader():
        connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
        try:
            connection.request('GET','/stream');response=connection.getresponse()
            if response.status!=200:raise RuntimeError('Stream HTTP '+str(response.status))
            while not stop_reader.is_set():
                if response.readline()!=b'--frame\r\n':raise RuntimeError('MJPEG boundary lost')
                headers={}
                while True:
                    line=response.readline()
                    if line==b'\r\n':break
                    if not line:raise RuntimeError('MJPEG disconnected')
                    name,value=line.decode().split(':',1);headers[name.lower()]=value.strip()
                image=response.read(int(headers['content-length']))
                if not image.startswith(b'\xff\xd8') or response.read(2)!=b'\r\n':raise RuntimeError('Invalid MJPEG image')
                stream_frames.append((time.monotonic(),int(headers['x-sequence'])))
        except Exception as error:
            if not stop_reader.is_set():stream_errors.append(str(error))
        finally:connection.close()
    try:
        client=Client(origin,key,directory/'ledger.sqlite3',allow_remote=args.target=='ai')
        code,_,_=client._request('GET','/health')
        report['health_http_status']=code
        camera=CameraPreview().start()
        if not camera.status()['available']:raise RuntimeError('Camera did not provide a fresh frame')
        server=make_server(None,client,directory/'photos',port=0,mode='실제 카메라 연속 촬영 테스트',preview=camera)
        web_thread=Thread(target=server.serve_forever);web_thread.start()
        session=api('POST','/session-start',dict(robot_id='R001',shelf_id='R-01'))['session']
        report['test_session_id']=session['id'];report['session_creations']=1
        print('TEST_SESSION '+session['id'],flush=True)
        reader=Thread(target=stream_reader,daemon=True);reader.start()
        deadline=time.monotonic()+5
        while len(stream_frames)<3 and time.monotonic()<deadline:time.sleep(.1)
        if len(stream_frames)<3:raise RuntimeError('Stream failed to start')
        for number in range(1,6):
            if mock:mock.delay_after_store=1
            before=time.monotonic();sequence_before=camera.sequence
            payload=dict(image_id='IMG-stability-'+run_id+'-'+str(number),scan_session_id=session['id'],slot_id='R-01-01')
            if number==2 and args.soak_seconds:
                mock.failures=[503]*3
                failed=api('POST','/upload',payload)
                if failed['state']!='failed':raise RuntimeError('Failed upload injection did not fail')
                preserved=(directory/'photos'/failed['file']).read_bytes()
                stop_reader.set();reader.join(timeout=3)
                idle_started=time.monotonic();samples=[];outage_checked=False;recovery_checked=False;worker_checked=False
                previous_cpu={};next_sample=0
                while time.monotonic()-idle_started<args.soak_seconds:
                    elapsed=time.monotonic()-idle_started
                    if 30<=elapsed<45:mock.health_down=True
                    elif elapsed>=45:mock.health_down=False
                    if elapsed>=75 and not worker_checked:
                        prior=camera.status()['worker_pid'];camera._worker.terminate()
                        deadline=time.monotonic()+20
                        while time.monotonic()<deadline:
                            state=camera.status()
                            if state['available'] and state['worker_pid']!=prior:break
                            time.sleep(.2)
                        else:raise RuntimeError('Idle camera recovery failed')
                        worker_checked=True
                    state=api('GET','/session-state')
                    if state['session']['id']!=session['id']:raise RuntimeError('Session changed during idle')
                    if 33<=elapsed<45:
                        if state['connection']['available']:raise RuntimeError('Backend outage was not detected')
                        outage_checked=True
                    if elapsed>=50 and not recovery_checked:
                        if not state['connection']['available']:raise RuntimeError('Backend connection did not recover')
                        recovery_checked=True
                    if elapsed>=next_sample:
                        sample=dict(elapsed_seconds=round(elapsed,2),camera=camera.status(),power=power_status(),processes=[])
                        for pid in [os.getpid(),camera.status()['worker_pid']]:
                            if pid is None:continue
                            status=Path(f'/proc/{pid}/status').read_text()
                            rss=int(next(line.split()[1] for line in status.splitlines() if line.startswith('VmRSS:')))
                            stat=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split();ticks=int(stat[11])+int(stat[12]);now=time.monotonic()
                            prev=previous_cpu.get(pid);cpu=None if not prev else round((ticks-prev[0])/os.sysconf('SC_CLK_TCK')/(now-prev[1])*100,2)
                            previous_cpu[pid]=(ticks,now)
                            sample['processes'].append(dict(pid=pid,rss_kib=rss,cpu_percent=cpu,fd_count=len(list(Path(f'/proc/{pid}/fd').iterdir()))))
                        samples.append(sample)
                        (directory/'soak-progress.json').write_text(json.dumps(dict(elapsed_seconds=elapsed,required_seconds=args.soak_seconds,samples=samples),ensure_ascii=False))
                        print('SOAK '+json.dumps(sample),flush=True);next_sample=elapsed+15
                    time.sleep(2)
                report['idle_seconds']=round(time.monotonic()-idle_started,3)
                report['resource_samples']=samples
                report['backend_outage_detected']=outage_checked
                report['backend_recovered']=recovery_checked
                report['idle_worker_recovered']=worker_checked
                stop_reader.clear();reader=Thread(target=stream_reader,daemon=True);reader.start()
                count=len(stream_frames);deadline=time.monotonic()+5
                while len(stream_frames)<count+3 and time.monotonic()<deadline:time.sleep(.1)
                if len(stream_frames)<count+3:raise RuntimeError('Stream failed to reconnect after idle')
                # A stored image whose response is lost must reconcile with 200, not duplicate storage.
                mock.delay_after_store=6
                job=api('POST','/upload',dict(image_id=failed['image_id']))
                if (directory/'photos'/job['file']).read_bytes()!=preserved or job['captured_at']!=failed['captured_at']:
                    raise RuntimeError('Pending image changed during reconnect')
                report['pending_photo_preserved']=True
                report['idle_mjpeg_reconnected']=True
            else:
                job=api('POST','/upload',payload)
            ended=time.monotonic()
            if job['state']!='uploaded' or job.get('http_status') not in (200,202):raise RuntimeError('Upload not acknowledged: '+str(job.get('error')))
            photo=directory/'photos'/job['file'];decoded=cv2.imread(str(photo))
            if decoded is None or decoded.shape[:2]!=(1944,2592):raise RuntimeError('Original resolution changed')
            if hashlib.sha256(photo.read_bytes()).hexdigest()!=job['sha256']:raise RuntimeError('Saved photo checksum mismatch')
            time.sleep(.5)
            if camera.sequence<=sequence_before:raise RuntimeError('Preview stopped during upload')
            if stream_errors:raise RuntimeError(stream_errors[0])
            api('GET','/camera-status')
            connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            connection.request('GET','/');page=connection.getresponse()
            if page.status!=200 or b'LIBRO' not in page.read():raise RuntimeError('Web page became unavailable')
            connection.close()
            record=dict(number=number,image_id=job['image_id'],http_status=job['http_status'],bytes=photo.stat().st_size,
                        sequence_before=sequence_before,sequence_after=camera.sequence,
                        mjpeg_frames_during_request=sum(before<=at<=ended for at,_ in stream_frames),elapsed_seconds=round(ended-before,3))
            report['photos'].append(record);print(json.dumps(record),flush=True)
            if number==3 and args.inject_worker_exit:
                old=camera._worker.pid;camera._worker.terminate()
                deadline=time.monotonic()+20
                while time.monotonic()<deadline:
                    state=camera.status()
                    if state['available'] and state['worker_pid']!=old:break
                    time.sleep(.2)
                else:raise RuntimeError('Camera worker did not recover')
                report['injected_worker_exit_recovered']=True
        api('POST','/session-finish',dict(status='COMPLETED'))
        report['session_status']='COMPLETED'
        report['camera']=camera.status()
        report['mjpeg_frames']=len(stream_frames)
        report['stream_errors']=stream_errors
        if mock:
            report['session_creations']=mock.session_creates
            report['received_images']=mock.db.execute('SELECT COUNT(*) FROM images').fetchone()[0]
            if mock.session_creates!=1:raise RuntimeError('Session created more than once')
        report['passed']=True
    except Exception as error:
        report['error']=str(error).replace(key,'[REDACTED]')
        print('TEST_FAILED '+report['error'],flush=True)
        if report.get('test_session_id') and not report.get('session_status') and server is not None:
            try:
                api('POST','/session-finish',dict(status='INCOMPLETE'))
                report['session_status']='INCOMPLETE'
            except Exception as finish_error:
                report['finish_error']=str(finish_error).replace(key,'[REDACTED]')
    finally:
        stop_reader.set()
        if camera:camera.close()
        if reader:reader.join(timeout=3)
        if server:server.shutdown();web_thread.join();server.server_close()
        if mock:mock.shutdown();mock_thread.join();mock.server_close()
        report['power_after']=power_status()
        (directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print('TEST_REPORT '+str(directory/'report.json'),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
