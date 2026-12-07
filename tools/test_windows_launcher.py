#!/usr/bin/env python3
"""Linux PowerShell integration harness. Fake SSH/key/HTTP only, never contacts the Pi/AI.
Usage: python3 tools/test_windows_launcher.py --pwsh /path/to/pwsh
Does not validate Windows OpenSSH, DPAPI, actual sleep/Wi-Fi or desktop shortcuts.
"""
import argparse
import http.server, threading, tempfile, pathlib, os, json, subprocess, time
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--pwsh',required=True)
parser.add_argument('--prompt',action='store_true',help='Test first-run key input before SSH startup')
args=parser.parse_args()
pwsh=str(pathlib.Path(args.pwsh).resolve())
root=pathlib.Path(tempfile.mkdtemp(prefix='libro-windows-test-',dir='/tmp'));print(root,flush=True)
source=(pathlib.Path(__file__).resolve().parent/'windows'/'LIBRO-Camera.ps1').read_text()
assert '[Console]::ReadKey' not in source and '[Console]::KeyAvailable' not in source, 'Enter must never trigger remote stop'
# Accelerate only periodic status polling; reconnect delays remain unchanged.
(root/'LIBRO-Camera.ps1').write_text(source.replace('.AddSeconds(15)','.AddSeconds(1)'))
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(b'LIBRO <button id="upload">capture</button>')
 def log_message(self,*args):pass
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
(root/'config.json').write_text(json.dumps(dict(SshHost='test-pi',RemoteRoot='/home/pi/HW',LocalPort=server.server_port)))
# Script validates port reservation; fake HTTP starts only after tunnel starts.
server.server_close()
(root/'ssh.exe').write_text('''#!/usr/bin/python3
import sys,os,json,time,pathlib
r=pathlib.Path(os.environ['LIBRO_FAKE_ROOT'])
args=sys.argv[1:]
if '-N' in args:
 assert any(a.startswith('SetEnv=LIBRO_TUNNEL=') for a in args), 'missing owner marker'
 forward=args[args.index('-L')+1]
 config=json.loads((r/'config.json').read_text())
 assert forward=='127.0.0.1:'+str(config['LocalPort'])+':127.0.0.1:8765',forward
 n=int((r/'tunnels').read_text())+1 if (r/'tunnels').exists() else 1
 (r/'tunnels').write_text(str(n))
 if n==1:time.sleep(2);print('simulated network interruption',file=sys.stderr);sys.exit(255)
 time.sleep(120);sys.exit(0)
cmd=args[-1]
if cmd.endswith('status'):
 n=int((r/'checks').read_text())+1 if (r/'checks').exists() else 1
 (r/'checks').write_text(str(n))
 if n==1:print('simulated initial offline',file=sys.stderr);sys.exit(255)
 print(json.dumps(dict(pid=123,mode='backend',ready=True) if (r/'started').exists() else dict(running=False)))
elif 'start --mode backend --detach --key-stdin' in cmd:
 (r/'start-ssh-spawned').write_text('yes')
 assert sys.stdin.readline().strip()=='mock-only-key'
 n=int((r/'started').read_text())+1 if (r/'started').exists() else 1
 (r/'started').write_text(str(n));print('LIBRO_READY')
elif cmd.endswith('stop'):
 (r/'stopped').write_text('yes');print('Camera server stopped.')
else:sys.exit(2)
''');(root/'ssh.exe').chmod(0o700)
# Mock only browser launch. Actual production script is otherwise executed.
(root/'driver.ps1').write_text(r'''$id='test-pi|/home/pi/HW|backend'
$cred=New-Object System.Management.Automation.PSCredential($id, (ConvertTo-SecureString 'mock-only-key' -AsPlainText -Force))
if ($env:LIBRO_TEST_PROMPT -eq '1') {
 function Read-Host {
  param($Prompt,[switch]$AsSecureString)
  # The former launcher started SSH before asking for the key.
  Start-Sleep -Seconds 2
  if (Test-Path (Join-Path $env:LIBRO_FAKE_ROOT 'start-ssh-spawned')) { throw 'SSH started before key input finished' }
  Add-Content (Join-Path $env:LIBRO_FAKE_ROOT 'prompted') 'once'
  return (ConvertTo-SecureString 'mock-only-key' -AsPlainText -Force)
 }
} else { $cred | Export-Clixml (Join-Path $env:LIBRO_FAKE_ROOT 'credential-backend.clixml') }
function Start-Process { param($FilePath) Add-Content (Join-Path $env:LIBRO_FAKE_ROOT 'browser') $FilePath }
& (Join-Path $env:LIBRO_FAKE_ROOT 'LIBRO-Camera.ps1')
''')
env=os.environ.copy();env.update(PATH=str(root)+':'+env['PATH'],LIBRO_FAKE_ROOT=str(root),LIBRO_TEST_PROMPT='1' if args.prompt else '0',XDG_CACHE_HOME=str(root/'cache'),XDG_CONFIG_HOME=str(root/'psconfig'),XDG_DATA_HOME=str(root/'data'))
with (root/'console.log').open('w') as log:
 p=subprocess.Popen([pwsh,'-NoProfile','-File',str(root/'driver.ps1')],stdout=log,stderr=subprocess.STDOUT,env=env)
 try:
  deadline=time.monotonic()+40;http_started=False
  while time.monotonic()<deadline:
   if p.poll() is not None:raise AssertionError((root/'console.log').read_text())
   if (root/'tunnels').exists() and not http_started:
    server=http.server.ThreadingHTTPServer(('127.0.0.1',server.server_port),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start();http_started=True
   tunnels=int((root/'tunnels').read_text()) if (root/'tunnels').exists() else 0
   if tunnels>=2 and (root/'browser').exists():break
   time.sleep(.2)
  assert tunnels>=2,'no reconnect'
  assert (root/'started').read_text()=='1','server started more than once'
  config=json.loads((root/'config.json').read_text());changed=dict(config);changed['LocalPort']+=1
  (root/'config.json').write_text(json.dumps(changed))
  duplicate=subprocess.run([pwsh,'-NoProfile','-File',str(root/'driver.ps1')],capture_output=True,text=True,env=env,timeout=10)
  (root/'config.json').write_text(json.dumps(config))
  assert duplicate.returncode==0,duplicate.stderr
  assert 'already connecting/running' in duplicate.stdout,duplicate.stdout
  assert (root/'started').read_text()=='1','duplicate started a server'
  stop=subprocess.run([pwsh,'-NoProfile','-File',str(root/'LIBRO-Camera.ps1'),'-Action','Stop'],capture_output=True,text=True,env=env,timeout=20)
  assert stop.returncode==0,stop.stdout+stop.stderr
  p.wait(timeout=15)
  assert p.returncode==0,(root/'console.log').read_text()
  assert (root/'stopped').exists(),'explicit stop not delivered'
  assert len((root/'browser').read_text().splitlines())==1,'browser opened repeatedly'
  assert not (root/'runtime.json').exists(),'runtime not cleaned'
  assert 'mock-only-key' not in (root/'connection.log').read_text(),'key leaked'
  if args.prompt:
   assert (root/'prompted').read_text().splitlines()==['once'],'prompt repeated during reconnect'
   assert not (root/'credential-backend.clixml').exists(),'unsolicited key persistence'
   assert 'CREDENTIAL_SOURCE prompt' in (root/'connection.log').read_text()
  else:
   assert 'CREDENTIAL_SOURCE saved' in (root/'connection.log').read_text()
  print('PASS: key source '+('prompt-before-SSH' if args.prompt else 'saved automatic load')+'; Enter has no shutdown handler; initial SSH outage, detached key stdin, one server start, tunnel reconnect, one browser open, duplicate manager across different local ports rejected, tagged local-to-8765 mapping, Stop action coordination, secret-free log',flush=True)
  print((root/'connection.log').read_text(),flush=True)
 finally:
  if p.poll() is None:p.terminate();p.wait(timeout=10)
  if http_started:server.shutdown()
  server.server_close()
