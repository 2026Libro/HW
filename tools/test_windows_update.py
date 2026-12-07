#!/usr/bin/env python3
"""Linux PowerShell test of the Windows updater, with fake scp/control processes only."""
import argparse,json,os,pathlib,subprocess,tempfile
parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--pwsh',required=True);args=parser.parse_args()
pwsh=str(pathlib.Path(args.pwsh).resolve());repo=pathlib.Path(__file__).resolve().parent
root=pathlib.Path(tempfile.mkdtemp(prefix='libro-update-test-',dir='/tmp'));app=root/'app';dest=app/'LIBROCamera';dest.mkdir(parents=True)
config={'SshHost':'test-pi','RemoteRoot':'/home/pi/HW','LocalPort':8765,'Preserved':{'Value':17}}
config_path=dest/'config.json';config_path.write_text(json.dumps(config));before_config=config_path.read_bytes()
installed=dest/'LIBRO-Camera.ps1';installed.write_text("param($Action)\nif($Action -ne 'Stop'){throw 'Expected Stop'}\nSet-Content (Join-Path $env:LOCALAPPDATA 'stop-called') 'yes'\n")
before_script=installed.read_bytes()
keys={name:os.urandom(64) for name in ['credential-ai.clixml','credential-backend.clixml']}
for name,value in keys.items():(dest/name).write_bytes(value)
shortcuts={name:os.urandom(32) for name in ['AI.lnk','Backend.lnk','Stop.lnk']}
for name,value in shortcuts.items():(root/name).write_bytes(value)
(root/'ssh.exe').write_text('#!/usr/bin/python3\nraise SystemExit(2)\n');(root/'ssh.exe').chmod(0o700)
(root/'powershell.exe').write_text('#!/usr/bin/python3\nimport os,sys\nos.execv(os.environ["LIBRO_TEST_PWSH"],[os.environ["LIBRO_TEST_PWSH"]]+sys.argv[1:])\n');(root/'powershell.exe').chmod(0o700)
(root/'scp.exe').write_text('''#!/usr/bin/python3
import os,sys,shutil
if os.environ.get('LIBRO_TEST_DOWNLOAD_FAIL'):sys.exit(25)
assert sys.argv[1]=='test-pi:/home/pi/HW/tools/windows/LIBRO-Camera.ps1'
shutil.copyfile(os.environ['LIBRO_UPDATE_SOURCE'],sys.argv[2])
''');(root/'scp.exe').chmod(0o700)
env=os.environ.copy();env.update(PATH=str(root)+':'+env['PATH'],LOCALAPPDATA=str(app),LIBRO_TEST_PWSH=pwsh,LIBRO_UPDATE_SOURCE=str(repo/'windows/LIBRO-Camera.ps1'),XDG_CACHE_HOME=str(root/'cache'),XDG_CONFIG_HOME=str(root/'psconfig'),XDG_DATA_HOME=str(root/'data'))
command=[pwsh,'-NoProfile','-File',str(repo/'windows/Update-LIBRO.ps1')]
failed=subprocess.run(command,env={**env,'LIBRO_TEST_DOWNLOAD_FAIL':'1'},capture_output=True,text=True,timeout=15)
assert failed.returncode!=0
assert installed.read_bytes()==before_script and config_path.read_bytes()==before_config
assert not (app/'stop-called').exists(),'failed download interrupted the launcher'
result=subprocess.run(command,env=env,capture_output=True,text=True,timeout=20)
assert result.returncode==0,result.stdout+result.stderr
expected={**config,'LocalPort':8767}
assert json.loads(config_path.read_text(encoding='utf-8-sig'))==expected
assert installed.read_bytes()==(repo/'windows/LIBRO-Camera.ps1').read_bytes()
assert (app/'stop-called').exists()
assert any(p.read_bytes()==before_script for p in dest.glob('LIBRO-Camera.ps1.backup-*'))
assert any(p.read_bytes()==before_config for p in dest.glob('config.json.backup-*'))
for name,value in keys.items():assert (dest/name).read_bytes()==value
for name,value in shortcuts.items():assert (root/name).read_bytes()==value
print(result.stdout)
print('PASS: failed download leaves running launcher untouched; latest script installed; 8765 -> 8767; host/path/extra config/keys/shortcuts preserved; original backups match')
print('Artifacts:',root)
