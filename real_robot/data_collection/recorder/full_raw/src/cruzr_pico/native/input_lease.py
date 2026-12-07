"""Local input permission issued only after remote Native manipulation-session readiness, never by status polling."""
import json,re,time
from pathlib import Path
def atomic_json(path,value):
 path=Path(path);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(value)+'\n');tmp.chmod(0o600);tmp.replace(path)
MODEL='06083544f182b9336ad6f40040a5a79955c19897cb0b78d9f597888dce0c2fa0'
TOKEN=re.compile(r'^[0-9a-f]{32}$');TTL_NS=2_000_000_000
DEFAULT=Path('/home/ubuntu/miaoyi/cruzr_native_manipulation/input_lease.json')
def boot_id():return Path('/proc/sys/kernel/random/boot_id').read_text().strip()
def read_lease(path=DEFAULT,*,now_ns=None,boot=None):
 try:
  value=json.loads(Path(path).read_text());age=(time.monotonic_ns() if now_ns is None else now_ns)-value['issued_monotonic_ns']
  if value.get('schema')!='cruzr_native_input_lease_v1' or value.get('model_sha256')!=MODEL or value.get('boot_id')!=(boot_id() if boot is None else boot) or not TOKEN.fullmatch(value.get('session','')) or not 0<=age<TTL_NS:return None
  return value
 except (OSError,ValueError,TypeError,KeyError):return None

def revoke(session=None,path=DEFAULT):
 path=Path(path)
 try:value=json.loads(path.read_text())
 except (OSError,ValueError):return
 if session is None or value.get('session')==session:path.unlink(missing_ok=True)

def confirm(reply,operation,requested=None,path=DEFAULT,*,now_ns=None,boot=None):
 if operation not in ('start','enable','heartbeat'):return
 session=reply.get('session','');valid=reply.get('ready') is True and reply.get('backend')=='native_manipulation' and reply.get('controller')=='manipulation_controller' and TOKEN.fullmatch(session or '')
 if requested and session!=requested:valid=False
 if not valid:
  if requested:revoke(requested,path)
  elif isinstance(session,str) and TOKEN.fullmatch(session):revoke(session,path)
  raise RuntimeError('Native manipulation input permission denied: session not ready')
 now=time.monotonic_ns() if now_ns is None else now_ns;boot=boot_id() if boot is None else boot
 old=read_lease(path,now_ns=now,boot=boot)
 if operation!='start' and (not old or old['session']!=session):raise RuntimeError('Native manipulation input permission expired or changed; restart teleoperation')
 if old and old['session']!=session:raise RuntimeError('Another Native manipulation input session is active')
 atomic_json(path,{'schema':'cruzr_native_input_lease_v1','session':session,'issued_monotonic_ns':now,'boot_id':boot,'model_sha256':MODEL})
