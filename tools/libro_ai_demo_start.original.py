import getpass, os, sys
os.chdir('/home/pi/HW')
sys.path.insert(0,os.getcwd())
os.environ.update(HW_BACKEND_URL='https://0138-14-42-86-31.ngrok-free.app',HW_AUTH_HEADER='X-API-Key',HW_MAX_IMAGE_BYTES='20971520',HW_ALLOW_REMOTE='1',HW_AI_DEMO='1')
if not os.environ.get('HW_API_KEY'):
 os.environ['HW_API_KEY']=getpass.getpass('Temporary AI API key (hidden): ')
from upload.client import Client, UploadError
client=Client.from_env('outputs/ai-demo/upload-ledger.sqlite3')
try:
 status,body,_=client._request('GET','/health')
 print('AI health HTTP',status,flush=True)
except UploadError as exc:
 print('AI health failed; HTTP status:',exc.http_status,flush=True)
 sys.exit(1)
os.execv(sys.executable,[sys.executable,'-m','upload.preview','--camera','--start-session','--directory','outputs/ai-demo'])
