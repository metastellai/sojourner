"""Read-only remote bootstrap. Native definitions accompany unmodified CDR."""
BOOTSTRAP = r'''
import hashlib,json,os,tempfile,resource,threading,time
# Metadata loading is also an auxiliary: do not allow a stuck Python bootstrap
# to grow forever before it execs the bounded native reader.
os.environ.update(OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
_, hard = resource.getrlimit(resource.RLIMIT_AS)
cap = 2048*1024**2 if hard == resource.RLIM_INFINITY else min(hard, 2048*1024**2)
resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
from pathlib import Path
def _bootstrap_values(path):
 result={}
 for line in Path(path).read_text().splitlines():
  fields=line.split()
  if len(fields)>1 and fields[1].isdigit():result[fields[0]]=int(fields[1])
 return result
mem=_bootstrap_values('/proc/meminfo')
swap_budget=max(1024*1024,min(mem.get('SwapTotal:',0)//4,mem.get('MemTotal:',0)//8))
if MOTION_PROJECT and os.environ.get('CRUZR_MOTION_AUX_SCOPE')!='project-v1':
 raise RuntimeError('CRUZR_AUX_RESOURCE_DENIED: motion watchdog required')
if mem.get('MemAvailable:',0)<1536*1024 or (not MOTION_PROJECT and mem.get('SwapTotal:',0)-mem.get('SwapFree:',0)>swap_budget):
 raise RuntimeError('CRUZR_AUX_RESOURCE_DENIED: bootstrap host memory headroom')
def _bootstrap_watch():
 born=time.monotonic();budget=(768 if any(t.startswith('/sensor/camera/') for t in TOPICS) else 384)*1024
 while True:
  usage=_bootstrap_values('/proc/self/status')
  if usage.get('VmRSS:',0)+usage.get('VmSwap:',0)>budget or time.monotonic()-born>30:
   os._exit(75)
  time.sleep(.25)
threading.Thread(target=_bootstrap_watch,daemon=True).start()
from pathlib import Path
from rosidl_runtime_py.utilities import get_message
from ament_index_python.packages import get_package_share_directory
binary=Path(NATIVE_BINARY)
if hashlib.sha256(binary.read_bytes()).hexdigest()!=EXPECTED_BINARY_SHA:
 raise RuntimeError('Native raw reader fingerprint mismatch')
catalog={};definitions={}
for topic,typ in TOPICS.items():
 cls=get_message(typ)
 catalog[topic]={'type':typ,'fields':cls.get_fields_and_field_types()}
for package in {t.split('/')[0] for t in TOPICS.values()}:
 share=Path(get_package_share_directory(package))
 for kind in ('msg','action'):
  for file in (share/kind).glob('*'):
   if file.suffix in ('.msg','.idl','.action'):definitions[package+'/'+kind+'/'+file.name]=file.read_text()
fd,path=tempfile.mkstemp(prefix='cruzr_native_reader_',suffix='.json',dir='/tmp')
with os.fdopen(fd,'w') as f:
 json.dump({'topics':TOPICS,'catalog':catalog,'definitions':definitions,'camera_stream':any(t.startswith('/sensor/camera/') for t in TOPICS),'stream_id':STREAM_ID},f)
os.execv(str(binary),[str(binary),path])
'''
