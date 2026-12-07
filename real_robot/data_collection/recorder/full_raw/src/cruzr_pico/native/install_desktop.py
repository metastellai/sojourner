"""Install the reviewed vendor-only user UI while raw teleop is idle; leave factory archive unchanged."""
import asyncio,gzip,hashlib,json,os,select,signal,shutil,subprocess,time
from pathlib import Path
import websockets
ROOT=Path('/home/ubuntu/miaoyi/cruzr_native_manipulation');OPS=Path('/home/ubuntu/miaoyi/runs/native_manipulation_20261112');OLD=Path('/home/ubuntu/miaoyi/ubt-remote-control-own-ik');NEW=Path('/home/ubuntu/miaoyi/ubt-remote-control-vendor-so');desktop=Path.home()/'.local/share/applications/ubt-remote-control.desktop'
EXPECTED='2048557e8ac0029d1183d886bde053bff6e08fbcd19494f2870435bc3d800f28'
async def detect():
 async with websockets.connect('ws://127.0.0.1:8082',open_timeout=3) as ws:
  await ws.send(json.dumps({'type':'detect','content':{}}))
  for _ in range(6):
   v=json.loads(await asyncio.wait_for(ws.recv(),2))
   if v.get('type')=='detect':
    if v.get('content',{}).get('operation_type')!=1:raise RuntimeError('raw teleoperation active; leave user UI untouched')
    return v
 raise RuntimeError('input state unavailable')
async def await_backend():
 deadline=time.monotonic()+15
 while True:
  try:return await detect()
  except (OSError,asyncio.TimeoutError):
   if time.monotonic()>=deadline:raise
   await asyncio.sleep(.25)
before=asyncio.run(await_backend());ROOT.mkdir(exist_ok=True)
state=subprocess.check_output(['ssh','-n','walker@192.168.11.2','systemctl','show','cruzr-vendor-teleop.service','--property=ActiveState','--value'],text=True).strip()
if state not in ('inactive','failed'):raise RuntimeError('SDK session active; leave the operator UI untouched')
raw=gzip.decompress((OPS/'app.native.asar.gz').read_bytes());assert hashlib.sha256(raw).hexdigest()==EXPECTED
factory=Path('/opt/ubt-remote-control/resources/app.asar');factory_sha=hashlib.sha256(factory.read_bytes()).hexdigest()
if OLD.exists() and NEW.exists():raise RuntimeError('two desktop runtime directories; resolve explicitly')
subprocess.run(['systemctl','--user','stop','cruzr-sdk-desktop-validation.service'],capture_output=True)
subprocess.run(['systemctl','--user','stop','cruzr-vendor-so-desktop.service'],capture_output=True)
# A Desktop launcher is not necessarily owned by either transient systemd unit.
# Close only the matching main process, never renderer children or another app.
for proc in Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  args=(proc/'cmdline').read_bytes().split(bytes([0]));target=args[0].decode(errors='replace')
  if target not in [str(NEW/'ubt-remote-control'),str(OLD/'ubt-remote-control')] or any(a.startswith(b'--type=') for a in args):continue
  fd=os.pidfd_open(int(proc.name))
  try:
   if (proc/'cmdline').read_bytes().split(bytes([0]))!=args:continue
   poll=select.poll();poll.register(fd,select.POLLIN);signal.pidfd_send_signal(fd,signal.SIGTERM)
   if not poll.poll(2000):signal.pidfd_send_signal(fd,signal.SIGKILL)
   if not poll.poll(1000):raise RuntimeError('Desktop main process did not exit')
  finally:os.close(fd)
 except (FileNotFoundError,ProcessLookupError):pass
if OLD.exists():
 shutil.copy2(OLD/'resources/app.asar',OPS/'app.asar.before_vendor_so');OLD.rename(NEW)
else:assert NEW.is_dir()
archive=NEW/'resources/app.asar';shutil.copy2(archive,OPS/('app.asar.before_input_guard_'+str(time.time_ns())));pending=archive.with_name('app.asar.pending');pending.write_bytes(raw);pending.replace(archive)
launcher=ROOT/'start_desktop.bash';launcher.write_text('#!/bin/bash\nexport CHROME_DEVEL_SANDBOX=/opt/ubt-remote-control/chrome-sandbox\nexec /home/ubuntu/miaoyi/ubt-remote-control-vendor-so/ubt-remote-control --disable-gpu "$@"\n');launcher.chmod(0o755)
shutil.copy2(desktop,OPS/'desktop.before_vendor_so');text=desktop.read_text().replace(str(OLD),str(NEW))
lines=[('Name=ubt-remote-control（原生 manipulation）' if l.startswith('Name=') else 'Exec='+str(launcher)+' %U' if l.startswith('Exec=') else l) for l in text.splitlines()];desktop.write_text('\n'.join(lines)+'\n')
subprocess.run(['systemd-run','--user','--unit=cruzr-vendor-so-desktop','--collect',str(launcher),'--remote-debugging-port=9222','--remote-debugging-address=127.0.0.1'],check=True)
assert hashlib.sha256(factory.read_bytes()).hexdigest()==factory_sha
out={'active_archive_sha256':EXPECTED,'factory_archive_sha256':factory_sha,'user_runtime':str(NEW),'raw_state_before':before,'joint_commands_sent':0,'controller_switches':0,'legacy_desktop_entry_removed':not OLD.exists()};(ROOT/'desktop_installation.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n');print(json.dumps(out,ensure_ascii=False))
