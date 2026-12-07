"""Temporary camera lease from our detached supervisor; preserve PID/lock/key/session.
Only used by explicit integration tests. Never kills an unknown camera owner.
"""
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import camera_launcher


class CameraLease:
    def __init__(self, allowed=False):
        self.allowed=allowed;self.state=None;self.watchdog=None;self.restored=None

    @staticmethod
    def owners():
        r=subprocess.run(['fuser','/dev/video0'],capture_output=True,text=True)
        return {int(v) for v in r.stdout.split() if v.isdigit()}

    def acquire(self):
        if not self.owners():return
        if not self.allowed:raise RuntimeError('Camera in use; pass --borrow-managed-camera only for an idle managed server')
        state=camera_launcher.read_state()
        if not state or state.get('mode')!='ai':raise RuntimeError('Camera owner is not a managed AI server')
        cmd=Path(f"/proc/{state['pid']}/cmdline").read_bytes().split(b'\0')
        if b'--daemon-child' not in cmd:raise RuntimeError('Existing supervisor cannot resume independently')
        children=[]
        for p in Path('/proc').iterdir():
            if not p.name.isdigit():continue
            try:
                status=(p/'status').read_text();parent=int(next(s.split()[1] for s in status.splitlines() if s.startswith('PPid:')))
                command=(p/'cmdline').read_bytes().split(b'\0')
                if parent==state['pid'] and b'upload.preview' in command and b'--camera' in command:children.append(int(p.name))
            except (OSError,StopIteration):continue
        if len(children)!=1:raise RuntimeError('Cannot identify exactly one managed camera app')
        # Refuse a transfer in progress before briefly suspending the supervisor.
        c=http.client.HTTPConnection('127.0.0.1',8765,timeout=3)
        try:
            c.request('GET','/jobs');r=c.getresponse();records=json.loads(r.read())
            if r.status!=200 or any(j.get('transfer_state')=='uploading' for j in records):raise RuntimeError('Transfer in progress; camera left unchanged')
        finally:c.close()
        self.state=state
        # Independent fallback resumes the same supervisor even if the test is interrupted.
        watchdog="""import os,signal,sys,time,subprocess
from pathlib import Path
pid=int(sys.argv[1]);stamp=sys.argv[2];time.sleep(120)
try:
 actual=Path('/proc/'+str(pid)+'/stat').read_text().rsplit(')',1)[1].split()[19]
 if actual==stamp and subprocess.run(['fuser','/dev/video0'],capture_output=True).returncode!=0:os.kill(pid,signal.SIGCONT)
except OSError:pass
"""
        self.watchdog=subprocess.Popen([sys.executable,'-c',watchdog,str(state['pid']),state['stamp']],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env={'PATH':os.environ.get('PATH','/usr/bin:/bin')},start_new_session=True)
        os.kill(state['pid'],signal.SIGSTOP)
        os.kill(children[0],signal.SIGINT)
        deadline=time.monotonic()+18
        while self.owners() and time.monotonic()<deadline:time.sleep(.2)
        if self.owners():self.restore();raise RuntimeError('Managed camera has not released; test cancelled')
        print('Managed camera app paused for isolated test; supervisor/key/session retained',flush=True)

    def restore(self):
        if not self.state:return
        state=self.state;self.state=None
        if camera_launcher.process_stamp(state['pid'])==state['stamp']:
            os.kill(state['pid'],signal.SIGCONT)
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                try:
                    c=http.client.HTTPConnection('127.0.0.1',8765,timeout=2)
                    c.request('GET','/camera-status');r=c.getresponse();data=json.loads(r.read());c.close()
                    if r.status==200 and data.get('available'):self.restored=True;break
                except (OSError,ValueError,http.client.HTTPException):pass
                time.sleep(.4)
            else:self.restored=False
        else:self.restored=False
        if self.watchdog:
            self.watchdog.terminate();self.watchdog.wait(timeout=3);self.watchdog=None
        print('Original managed camera restored:',self.restored,flush=True)
