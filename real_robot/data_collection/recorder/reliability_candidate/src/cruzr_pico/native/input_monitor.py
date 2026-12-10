"""Read-only ROS2 input freshness observer. No IK or command publisher."""
import json
import signal
import time
from pathlib import Path
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from quest_msgs.msg import Joysticks


def main():
    rclpy.init()
    n = rclpy.create_node('cruzr_native_input_observer', enable_rosout=False,
                         start_parameter_services=False)
    seen = {}
    released = False
    running = True
    def joy(m):
        nonlocal released
        if len(m.hands) != 2:
            seen.pop('joy', None)
            released = False
            return
        seen['joy'] = time.monotonic_ns()
        released = all(not h.squeeze for h in m.hands)
    def pose(m):
        if len(m.position) == 21:
            seen['pose'] = time.monotonic_ns()
    subs = [n.create_subscription(JointState, '/mc/whole_joint_states',
                lambda _: seen.update(joint=time.monotonic_ns()), qos_profile_sensor_data),
            n.create_subscription(JointState, '/pico_vr/tele_data', pose, qos_profile_sensor_data),
            n.create_subscription(Joysticks, '/pico_vr/joy_data', joy, qos_profile_sensor_data)]
    path = Path('/tmp/cruzr_native_input_status.json')
    def write():
        pending = path.with_suffix('.tmp')
        pending.write_text(json.dumps({'monotonic_ns': time.monotonic_ns(), 'seen': seen,
                                      'grips_released': released}) + '\n')
        pending.replace(path)
    timer = n.create_timer(.025, write)
    def stop(*_):
        nonlocal running
        running = False
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    try:
        while running and rclpy.ok():
            rclpy.spin_once(n, timeout_sec=.02)
    finally:
        path.unlink(missing_ok=True)
        n.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
