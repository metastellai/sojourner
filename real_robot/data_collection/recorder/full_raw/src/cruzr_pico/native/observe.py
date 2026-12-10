"""Bounded read-only command snapshot for native replay/policy preparation."""
import argparse
import json
import time
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--contract', type=Path, default=Path(__file__).with_name('motion_contract.json'))
    p.add_argument('--seconds', type=float, default=2.)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    if not .5 <= a.seconds <= 5:
        p.error('Read-only observation duration must be 0.5–5 seconds')
    import rclpy
    from ros_observer import NativeObserver
    rclpy.init()
    n = rclpy.create_node('cruzr_native_execution_inspection', enable_rosout=False,
                         start_parameter_services=False)
    observer = NativeObserver(n, json.loads(a.contract.read_text()))
    try:
        deadline = time.monotonic()+a.seconds
        while time.monotonic() < deadline:
            rclpy.spin_once(n, timeout_sec=.02)
        value = observer.snapshot()
        a.output.write_text(json.dumps(value, indent=2, allow_nan=False)+'\n')
        print(json.dumps({'snapshot': str(a.output), 'ready': value['ready'],
                          'active_goals': value['active_goal_ids'],
                          'robot_goals_sent': 0, 'controller_switches': 0}))
    finally:
        n.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
