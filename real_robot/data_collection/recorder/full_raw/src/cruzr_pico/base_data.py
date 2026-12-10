"""Native actuator-interface wheel commands and odometry; no motion/IK/FK calls."""
import hashlib
import json
import math
from pathlib import Path
import shlex
import subprocess
import tempfile

ACTUATORS = '/mc/actuator_state'
ODOMETRY = '/mc/odom'
IMUS = ('/sensor/imu/x86','/sensor/imu/orin')
FORCES = ('/mc/ft_states/L_hand_ft','/mc/ft_states/R_hand_ft')
WHEELS = (('driving_wheel_left_joint','driving_wheel_left_motor',1.),
          ('driving_wheel_right_joint','driving_wheel_right_motor',-1.))
BASE_ACTION_NAMES = tuple(j+'.velocity' for j,_,_ in WHEELS)


def validate_profile(profile):
    if profile.get('schema') != 'cruzr_native_base_data_v1': raise ValueError('Missing base source profile')
    if profile.get('joint_control_mode') != 'velocity': raise ValueError('Base is not configured for velocity control')
    if profile.get('wheels') != [dict(joint=j,actuator=a,reduction=r) for j,a,r in WHEELS]:
        raise ValueError('Wheel mapping differs from the audited factory mapping')
    runtime = profile.get('controller', {})
    if runtime.get('type') != 'chassis_controllers::TwoWheelDiff' or runtime.get('state') != 'running':
        raise ValueError('Native two-wheel controller is not running')
    resources={name for entry in runtime.get('claimed_resources',[]) for name in entry.get('resources',[])}
    if resources!={j for j,_,_ in WHEELS}:raise ValueError('Unexpected native chassis command resources')
    return profile


def wheel_commands(msg, profile):
    """SimpleTransmission actuator->joint command velocity; never measured velocity."""
    return _wheel_velocities(msg, profile, 'cmd_vel')


def wheel_feedback(msg, profile):
    """Measured wheel velocity in the same joint frame/units as wheel commands."""
    return _wheel_velocities(msg, profile, 'velocity')


def _wheel_velocities(msg, profile, field):
    validate_profile(profile)
    items = {m.name:m for m in msg.act_item}
    if len(items) != len(msg.act_item): raise ValueError('Duplicate actuator names')
    result = []
    for _,name,reduction in WHEELS:
        if name not in items: raise ValueError('Missing commanded wheel: '+name)
        motor = items[name]
        if motor.type != 'cruzr_s2_wheel' or motor.control_mode != 1 or motor.error_code:
            raise ValueError('Wheel is not healthy in the audited native velocity mode: '+name)
        value = float(getattr(motor, field))/reduction
        if not math.isfinite(value): raise ValueError('Nonfinite wheel '+field)
        result.append(value)
    return result


def odometry_vectors(msg):
    p,q,t = msg.pose.pose.position,msg.pose.pose.orientation,msg.twist.twist
    pose = [p.x,p.y,p.z,q.x,q.y,q.z,q.w]
    twist = [t.linear.x,t.linear.y,t.linear.z,t.angular.x,t.angular.y,t.angular.z]
    if not all(math.isfinite(v) for v in pose+twist): raise ValueError('Nonfinite odometry')
    if abs(sum(v*v for v in pose[3:])-1)>1e-3: raise ValueError('Invalid odometry quaternion')
    return pose,twist


def sensor_vector(topic, msg):
    if topic in IMUS:
        q,w,a=msg.orientation,msg.angular_velocity,msg.linear_acceleration
        values=[q.x,q.y,q.z,q.w,w.x,w.y,w.z,a.x,a.y,a.z]
    elif topic in FORCES:
        f,t=msg.wrench.force,msg.wrench.torque
        values=[f.x,f.y,f.z,t.x,t.y,t.z]
    else:raise ValueError('Unknown sensor topic')
    if not all(math.isfinite(v) for v in values):raise ValueError('Nonfinite raw sensor observation')
    return values


def sensor_feature(topic):
    if topic in IMUS:return 'observation.imu_raw.'+topic.rsplit('/',1)[1]
    return 'observation.wrist_wrench_raw.'+('left' if topic==FORCES[0] else 'right')


REMOTE_PROFILE = r'''
import fcntl,hashlib,os,resource,signal,stat,sys,threading,time
from pathlib import Path

# The hardware container shares /tmp with the host's pinned native monitors.
# Arm their inspection policy before importing or initializing vendor libraries.
guard_dir = Path('/tmp')
guard_pins = {
    'auxiliary_guard.py': '74edcfb0b76672cf0ab23a74b0364308e0957672a84500db317f216ab2a1f825',
    'motion_aux_watchdog.py': '07ded04ec387eba2dcfbf93e99c062e083fd0b5d29f3fbc77af8292fda32819d',
    'resource_policy.py': '42853d13a7c308b03e6a3ed4334d9045111757c5d7fb1d869f65484e29289f45',
}
for name, digest in guard_pins.items():
    if hashlib.sha256((guard_dir / name).read_bytes()).hexdigest() != digest:
        raise RuntimeError('Native inspection policy fingerprint changed: ' + name)
sys.path.insert(0, str(guard_dir))
from auxiliary_guard import LIMITS, usage_kib
from resource_policy import require_headroom

require_headroom()
lock = os.open('/tmp/cruzr_native_python_inspection.lock', os.O_CREAT|os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK, 0o644)
if not stat.S_ISREG(os.fstat(lock).st_mode):
    raise RuntimeError('Inspection lock is not a regular file')
fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
rss_mib, address_mib = LIMITS['inspection']
cap = address_mib*1024**2
_, hard = resource.getrlimit(resource.RLIMIT_AS)
if hard != resource.RLIM_INFINITY:
    cap = min(cap,hard)
resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
Path('/proc/self/oom_score_adj').write_text('300\n')
stop = threading.Event()
closing = False

def terminate(signum, _):
    if not closing:
        raise SystemExit(128+signum)

for sig in (signal.SIGTERM, signal.SIGINT):
    signal.signal(sig, terminate)

def watch():
    while not stop.wait(.25):
        try:
            require_headroom()
            if usage_kib() <= rss_mib*1024:
                continue
        except (RuntimeError, OSError, ValueError, KeyError):
            pass
        os.kill(os.getpid(), signal.SIGTERM)
        return

import json,yaml
import rosa
from rosa_control_msgs.srv import ListControllers
root=Path('/opt/walker/config_mc_cruzr_s2_v1_gripper/share/config_mc_cruzr_s2_v1_gripper/config')
trans=root/'ecat_hardware/transmissions.yaml';config=root/'controllers/chassis_controller.yaml'
t=yaml.safe_load(trans.read_text())['transmissions'];c=yaml.safe_load(config.read_text())['chassis_controller']
ticker=threading.Thread(target=watch,daemon=True)
ticker.start()
spin=None
rosa.init()
try:
    # rosa.init can install its own handlers.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, terminate)

    def follow_owner():
        try:
            while os.read(0, 1):
                pass
        except OSError:
            pass
        if not stop.is_set():
            os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=follow_owner, daemon=True).start()
    n=rosa.Node('cruzr_base_data_identity_readonly',anonymous=True)
    client=n.create_client(ListControllers,'/mc/controller_manager/list_controllers')
    spin=threading.Thread(target=rosa.spin,args=(n,),daemon=True)
    spin.start()
    if not client.wait_service(1000):raise RuntimeError('Controller list unavailable')
    response_ready = threading.Event()
    future = client.call_async(ListControllers.Request(), lambda *_: response_ready.set())
    if not response_ready.wait(1.5):
        raise RuntimeError('Controller inventory request timed out')
    reply = client.get_result(future)
    if reply is None:
        raise RuntimeError('Controller inventory returned no response')
    controllers=json.loads(ListControllers.Response.getTypeHelper().msg_to_json(reply))['controller']
    controller=next(v for v in controllers if v['name']=='chassis_controller')
    library=Path('/opt/walker/chassis_controllers/lib/libchassis_controllers.so')
    processes=[]
    for process in Path('/proc').glob('[0-9]*'):
     try:
      executable=(process/'cmdline').read_bytes().split(b'\0')[0].decode()
      if executable.endswith('/rosa_control_node'):
       maps=[line for line in (process/'maps').read_text().splitlines() if str(library) in line]
       if not maps or any('(deleted)' in line or int(line.split()[4])!=library.stat().st_ino for line in maps):
        raise RuntimeError('Loaded chassis library differs from the file fingerprint')
       stat=(process/'stat').read_text().rsplit(')',1)[1].split()
       processes.append({'pid':int(process.name),'start_ticks':stat[19],'chassis_library_inode':library.stat().st_ino})
     except (PermissionError,FileNotFoundError):continue
    if len(processes)!=1:raise RuntimeError('Cannot identify the single active native control process')
    profile={'schema':'cruzr_native_base_data_v1','joint_control_mode':c['two_wheel_diff']['joint_control_mode'],
     'wheel_radius':c['two_wheel_diff']['wheel_radius'],'wheel_track':c['two_wheel_diff']['wheel_track'],
     'controller':controller,'wheels':[],
     'native_process_identity':processes[0],
     'files':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in [trans,config,
      Path('/opt/walker/chassis_controllers/lib/libchassis_controllers.so'),
      Path('/opt/walker/transmission_interface/include/transmission_interface/simple_transmission.h'),
      Path('/opt/walker/hardware_interface/include/hardware_interface/control_modes.h')]},
     'source':'native actuator command feedback, NOT measured wheel velocity',
     'units':'joint rad/s','motion_requests_sent':0}
    for side in ('left','right'):
     v=t['driving_wheel_'+side+'_trans']
     if v['type']!='SimpleTransmission':raise RuntimeError('Unexpected transmission type')
     profile['wheels'].append({'joint':v['joint']['name'],'actuator':v['actuator']['name'],'reduction':v['actuator']['mechanicalReduction']})
finally:
    closing=True
    stop.set()
    rosa.shutdown()
    if spin is not None:
        spin.join(timeout=2)
        if spin.is_alive():
            raise RuntimeError('ROSA spin did not finish after normal shutdown')
print('CRUZR_BASE_PROFILE='+json.dumps(profile),flush=True)
'''


def native_profile_command():
    worker = ['env', 'CRUZR_MOTION_AUX_SCOPE=project-v1', 'python3', '-B', '-u', '-c', REMOTE_PROFILE]
    inner = 'source /opt/walker/setup.bash && exec ' + shlex.join(worker)
    command = shlex.join(['docker', 'exec', '-i', 'walker-motion.hw-1',
                          'timeout', '--signal=TERM', '10s', 'bash', '-lc', inner])
    return ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=3', 'walker@192.168.11.2', command]


def capture_native_profile():
    # Keep the owner pipe open for the whole request; do not reuse a ROSA runtime.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(native_profile_command(), stdin=subprocess.PIPE,
                                   stdout=output, stderr=errors)
        try:
            process.wait(timeout=14)
        except subprocess.TimeoutExpired:
            process.stdin.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.terminate()  # terminate only the local transport
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass  # the remote owner guard already has EOF; no hard kill or retry
            raise RuntimeError('Read-only native base identity query timed out') from None
        finally:
            process.stdin.close()
        if process.returncode:
            errors.seek(0)
            raise RuntimeError('Base identity unavailable: ' + errors.read(4096).decode(errors='replace')[-400:])
        output.seek(0)
        records = [line.split('=', 1)[1] for line in output.read(65536).decode().splitlines()
                   if line.startswith('CRUZR_BASE_PROFILE=')]
    if len(records) != 1:
        raise ValueError('Missing unique native base profile')
    return validate_profile(json.loads(records[0]))
