"""Launcher lifecycle tests: fake camera child, no AI network calls or real credentials."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools' / 'camera_launcher.py'
spec = importlib.util.spec_from_file_location('libro_launcher', SCRIPT)
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

BOOTSTRAP = r'''
import importlib.util, os, subprocess, sys
from pathlib import Path
script, runtime, action = sys.argv[1:4]
spec=importlib.util.spec_from_file_location('launcher',script)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
m.RUNTIME=Path(runtime);m.LOCK=m.RUNTIME/'camera.lock';m.STATE=m.RUNTIME/'state.json'
# Isolate the port availability probe from the user's existing real camera server.
import socket
from types import SimpleNamespace
class IsolatedProbe:
 def __enter__(self):
  self.sock=socket.socket();return self
 def bind(self,address):self.sock.bind(('127.0.0.1',0))
 def __exit__(self,*args):self.sock.close()
m.socket=SimpleNamespace(socket=IsolatedProbe)
sys.path.insert(0,str(m.ROOT))
if action=='start':
 from upload.client import Client
 def health(*a, **kw):
  if os.environ.get('LIBRO_TEST_OFFLINE'):
   from upload.client import UploadError
   raise UploadError('offline', 404)
  return 200, {'status':'ok'}, 1
 Client._request=health
 real_popen=subprocess.Popen
 def fake_child(command, **kw):
  if command[0]=='vcgencmd':
   return real_popen([sys.executable,'-c',"print('throttled=0x0')"], **kw)
  if '--daemon-child' in command and '--camera' not in command:
   return real_popen([sys.executable,'-u','-c',__import__('os').environ['LIBRO_TEST_BOOTSTRAP'],script,runtime,'start','--mode','backend','--daemon-child'],**kw)
  assert '--camera' in command and '--start-session' not in command
  assert kw['env']['HW_API_KEY']=='launcher-test-not-a-real-key'
  assert kw['env']['HW_BACKEND_URL']==__import__('upload.client',fromlist=['APPROVED_ORIGIN']).APPROVED_ORIGIN
  marker=m.RUNTIME/'fake-child-count'
  count=int(marker.read_text())+1 if marker.exists() else 1
  marker.write_text(str(count))
  lifetime='.3' if os.environ.get('LIBRO_TEST_RESTART') and count==1 else '60'
  return real_popen([sys.executable,'-u','-c',"import time; print('Preview: http://127.0.0.1:8765',flush=True); time.sleep("+lifetime+")"], **kw)
 subprocess.Popen=fake_child
sys.argv=[script]+sys.argv[3:]
raise SystemExit(m.main())
'''


class LauncherTests(unittest.TestCase):
    def test_mode_configuration_does_not_change_parent_environment(self):
        sys.path.insert(0, str(ROOT))
        with patch.dict(os.environ, {'HW_API_KEY':'dummy'}):
            backend = launcher.backend_env('backend')
            self.assertEqual(backend['HW_BACKEND_URL'], __import__('upload.client',fromlist=['APPROVED_ORIGIN']).APPROVED_ORIGIN)
            with self.assertRaises(ValueError):launcher.backend_env('removed-mode')

    def test_stale_pid_state_is_never_trusted(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'state.json'
            state.write_text(json.dumps(dict(pid=os.getpid(),stamp='wrong')))
            with patch.object(launcher, 'STATE', state):
                self.assertIsNone(launcher.read_state())
                self.assertEqual(launcher.stop_server(), 0)

    def run_lifecycle(self, disconnect):
        with tempfile.TemporaryDirectory() as directory:
            def command(*args):
                return [sys.executable,'-u','-c',BOOTSTRAP,str(SCRIPT),directory,*args]
            process = subprocess.Popen(command('start','--mode','backend','--key-stdin'),
                                       stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            try:
                process.stdin.write('launcher-test-not-a-real-key\n');process.stdin.flush()
                deadline=time.monotonic()+8
                state=None
                while time.monotonic()<deadline:
                    result=subprocess.run(command('status'),capture_output=True,text=True,check=True)
                    state=json.loads(result.stdout)
                    if state.get('ready'): break
                    if process.poll() is not None: self.fail(process.stdout.read())
                    time.sleep(.05)
                self.assertTrue(state.get('ready'),state)
                self.assertEqual(state['mode'],'backend')
                duplicate=subprocess.run(command('start','--mode','backend','--key-stdin'),input='dummy\n',capture_output=True,text=True,timeout=5)
                self.assertEqual(duplicate.returncode,2)
                if disconnect:
                    process.stdin.close();process.stdin=None
                else:
                    result=subprocess.run(command('stop'),capture_output=True,text=True,timeout=16)
                    self.assertEqual(result.returncode,0,result.stdout)
                output,_=process.communicate(timeout=16)
                self.assertNotIn('launcher-test-not-a-real-key',output)
                log=(Path(directory)/'server.log').read_text()
                self.assertNotIn('launcher-test-not-a-real-key',log)
                self.assertIn('POWER throttled=0x0',log)
                self.assertIn('EXIT code=',log)
                self.assertIn('ssh-stdin-disconnected' if disconnect else 'signal-15',log)
                self.assertFalse((Path(directory)/'state.json').exists())
                self.assertEqual(json.loads(subprocess.run(command('status'),capture_output=True,text=True).stdout),dict(running=False))
            finally:
                if process.poll() is None:
                    process.terminate();process.communicate(timeout=16)

    def test_detached_control_returns_and_server_survives(self):
        with tempfile.TemporaryDirectory() as directory:
            def command(*args):return [sys.executable,'-u','-c',BOOTSTRAP,str(SCRIPT),directory,*args]
            env=os.environ.copy();env['LIBRO_TEST_BOOTSTRAP']=BOOTSTRAP
            try:
                result=subprocess.run(command('start','--mode','backend','--detach','--key-stdin'),
                    input='launcher-test-not-a-real-key\n',capture_output=True,text=True,env=env,timeout=10)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn('LIBRO_READY',result.stdout)
                state=json.loads(subprocess.run(command('status'),capture_output=True,text=True).stdout)
                self.assertTrue(state['ready'])
                os.kill(state['pid'],signal.SIGHUP)
                time.sleep(.2)
                state=json.loads(subprocess.run(command('status'),capture_output=True,text=True).stdout)
                self.assertTrue(state['ready'])
                self.assertNotIn('launcher-test-not-a-real-key',result.stdout+result.stderr)
                self.assertNotIn('launcher-test-not-a-real-key',(Path(directory)/'bootstrap.log').read_text())
            finally:
                result=subprocess.run(command('stop'),capture_output=True,text=True,timeout=16)
                self.assertEqual(result.returncode,0,result.stdout)

    def test_daemon_survives_ssh_eof_hangup_and_restarts_app(self):
        with tempfile.TemporaryDirectory() as directory:
            def command(*args):
                return [sys.executable,'-u','-c',BOOTSTRAP,str(SCRIPT),directory,*args]
            env=os.environ.copy();env['LIBRO_TEST_RESTART']='1'
            process=subprocess.Popen(command('start','--mode','backend','--key-stdin','--daemon-child'),
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,env=env)
            try:
                process.stdin.write('launcher-test-not-a-real-key\n');process.stdin.close();process.stdin=None
                deadline=time.monotonic()+8
                while time.monotonic()<deadline:
                    state=json.loads(subprocess.run(command('status'),capture_output=True,text=True).stdout)
                    marker=Path(directory)/'fake-child-count'
                    if state.get('ready') and marker.exists() and int(marker.read_text())>=2:break
                    self.assertIsNone(process.poll())
                    time.sleep(.1)
                self.assertTrue(state.get('ready'))
                self.assertGreaterEqual(int(marker.read_text()),2)
                os.kill(process.pid,signal.SIGHUP)
                time.sleep(.2)
                self.assertIsNone(process.poll())
                result=subprocess.run(command('stop'),capture_output=True,text=True,timeout=16)
                self.assertEqual(result.returncode,0,result.stdout)
                output,_=process.communicate(timeout=16)
                self.assertNotIn('launcher-test-not-a-real-key',output)
                log=(Path(directory)/'server.log').read_text()
                self.assertIn('APP_RESTART',log)
                self.assertNotIn('ssh-stdin-disconnected',log)
                self.assertNotIn('launcher-test-not-a-real-key',log)
            finally:
                if process.poll() is None:process.terminate();process.communicate(timeout=16)

    def test_offline_backend_still_starts_and_stops_local_server(self):
        with patch.dict(os.environ, LIBRO_TEST_OFFLINE="1"):
            self.run_lifecycle(disconnect=False)

    def test_start_duplicate_status_and_stop(self):
        self.run_lifecycle(disconnect=False)

    def test_ssh_stdin_disconnect_stops_child(self):
        self.run_lifecycle(disconnect=True)


if __name__=='__main__':unittest.main(verbosity=2)
