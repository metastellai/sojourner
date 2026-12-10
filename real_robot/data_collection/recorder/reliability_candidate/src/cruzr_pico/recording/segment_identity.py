"""Fresh begin/end identity per episode. Never updates robot references."""
import hashlib
import json
import time
from cruzr_pico.base_data import capture_native_profile, validate_profile


def signature(profile):
    validate_profile(profile)
    controller=profile['controller']
    payload={k:profile.get(k) for k in ('schema','joint_control_mode','wheels','files','wheel_radius','wheel_track')}
    payload['native_process_identity']=profile.get('native_process_identity')
    payload['controller']={k:controller.get(k) for k in ('name','type','state')}
    payload['resources']=sorted(n for r in controller.get('claimed_resources',[]) for n in r.get('resources',[]))
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def snapshot(reader=None):
    started=time.monotonic_ns()
    try:
        profile=(reader or capture_native_profile)()
        digest=signature(profile)
        return {'verified':True,'requested_monotonic_ns':started,'completed_monotonic_ns':time.monotonic_ns(),
                'profile':profile,'signature':digest}
    except Exception as exc:
        return {'verified':False,'requested_monotonic_ns':started,'completed_monotonic_ns':time.monotonic_ns(),'error':str(exc)}


def compare(begin,end):
    ok=bool(begin.get('verified') and end.get('verified') and begin.get('signature')==end.get('signature'))
    return {'verified':ok,'reason':None if ok else 'Base identity missing, unavailable or changed during this segment',
            'begin':begin,'end':end}
