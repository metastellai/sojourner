"""Restore verified read-only adapter inspection files into the host /tmp shared with ROS2."""
import hashlib
import json
from pathlib import Path

ROOT = Path('/home/walker/cruzr_native_manipulation')


def main():
    raw = (ROOT/'manifest.json').read_bytes()
    manifest = json.loads(raw)['files']
    runtime = Path('/tmp/cruzr_native_adapter_inspection')/hashlib.sha256(raw).hexdigest()[:16]
    runtime.mkdir(parents=True, exist_ok=True)
    for name in ('trajectory.py', 'execution_observation.py', 'ros_observer.py', 'observe.py', 'native_gripper_codec.py', 'motion_contract.json'):
        data = (ROOT/name).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest[name]:
            raise RuntimeError('Native adapter source identity mismatch: '+name)
        target = runtime/name
        if not target.exists() or target.read_bytes() != data:
            pending = target.with_suffix('.pending')
            pending.write_bytes(data)
            pending.replace(target)
    print(json.dumps({'runtime': str(runtime), 'robot_goals_sent': 0, 'controller_switches': 0}))


if __name__ == '__main__':
    main()
