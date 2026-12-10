"""Exclusive native input ownership. No controller switch, IK, publisher or motion API."""
import argparse
import fcntl
import json
import time
import uuid
from pathlib import Path

ROOT = Path('/home/walker/cruzr_native_manipulation')
STATUS = Path('/tmp/cruzr_native_manipulation_monitor.json')
OWNER = Path('/tmp/cruzr_native_manipulation_owner.json')
TTL_NS = 3_000_000_000


def read_json(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def monitor(now=None):
    value = read_json(STATUS)
    now = time.monotonic_ns() if now is None else now
    age = now - value.get('monotonic_ns', 0)
    ready = (0 <= age < 1_500_000_000 and value.get('ready') is True
             and value.get('native_controller_ownership_verified') is True
             and value.get('controllers', {}).get('manipulation_controller') == 'running'
             and value.get('controllers', {}).get('sdk_controller') != 'running'
             and value.get('sdk_publishers') == 0)
    return value, ready


def execute(operation, requested=None, mode='teleop'):
    if mode not in ('teleop', 'replay', 'pi05'):
        raise ValueError('Unsupported native input source')
    if requested is not None and (len(requested) != 32 or any(c not in '0123456789abcdef' for c in requested)):
        raise ValueError('Invalid native session')
    if operation in ('heartbeat', 'enable', 'stop') and not requested:
        raise ValueError('Matching native session is required')
    with (ROOT / '.owner.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = time.monotonic_ns()
        status, ready = monitor()
        owner = read_json(OWNER)
        live = bool(owner and 0 <= now - owner.get('monotonic_ns', 0) < TTL_NS)
        policy = read_json(ROOT/'execution_policy.json')
        policy_ready = (policy.get('controller') == 'manipulation_controller'
                        and policy.get('sdk_execution_explicitly_enabled') is False
                        and policy.get('automatic_controller_switch') is False
                        and policy.get('sdk_fallback') is False)
        ready = ready and policy_ready
        if operation in ('start', 'heartbeat', 'enable') and not policy_ready:
            raise RuntimeError('Native execution policy missing or incompatible; no automatic controller switch')
        if operation == 'start':
            if (ROOT / 'native_action_pending.json').exists():
                raise RuntimeError('A native action outcome is unresolved; input handover is blocked')
            if live:
                raise RuntimeError('Another native input session is active')
            if not ready:
                raise RuntimeError('Exclusive manipulation_controller or hardware is not ready; no automatic switch')
            if mode != 'teleop' and read_json(ROOT/'motion_contract.json').get('live_action_execution_accepted') is not True:
                raise RuntimeError('Native action timing/cancellation awaits on-site acceptance; planning remains available')
            owner = {'session': uuid.uuid4().hex, 'mode': mode}
        if operation in ('stop', 'heartbeat', 'enable'):
            if owner.get('session') != requested:
                raise RuntimeError('Native session changed; request not applied')
            if operation != 'stop' and (not live or not ready):
                raise RuntimeError('Native session or controller health expired')
        if operation == 'stop':
            pending = read_json(ROOT / 'native_action_pending.json')
            if pending.get('session') == requested:
                owner['stop_requested'] = True
                temporary = OWNER.with_suffix('.tmp')
                temporary.write_text(json.dumps(owner) + '\n')
                temporary.replace(OWNER)
                return {'backend': 'native_manipulation', 'controller': 'manipulation_controller',
                        'ready': False, 'stopped': False, 'stopping': True, 'session': requested}
            OWNER.unlink(missing_ok=True)
            return {'backend': 'native_manipulation', 'controller': 'manipulation_controller',
                    'ready': False, 'stopped': True, 'session': requested}
        if operation in ('start', 'heartbeat', 'enable'):
            owner['monotonic_ns'] = now
            pending = OWNER.with_suffix('.tmp')
            pending.write_text(json.dumps(owner) + '\n')
            pending.replace(OWNER)
            live = True
        input_ready = bool(ready and status.get('input_ready'))
        released = status.get('grips_released') is True
        return {'backend': 'native_manipulation', 'controller': 'manipulation_controller',
                'ready': bool(ready and live), 'session': owner.get('session') if live else None,
                'mode': owner.get('mode') if live else None,
                'execution_policy_valid': policy_ready,
                'input_ready': input_ready, 'grips_released': released,
                'motion_enabled': bool(input_ready and released),
                'input_semantics': 'native factory clutch; enable only confirms input, not a motor permission',
                'controller_switches': 0, 'joint_commands_sent': 0}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('operation', choices=['start', 'stop', 'status', 'enable', 'heartbeat'])
    p.add_argument('--session')
    p.add_argument('--mode', choices=['teleop', 'replay', 'pi05'], default='teleop')
    a = p.parse_args()
    print(json.dumps(execute(a.operation, a.session, a.mode)))


if __name__ == '__main__':
    main()
