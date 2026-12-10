"""Exercise a slow identity query and a real later dropout using localhost ROS."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time


def main():
    if os.environ.get('ROS_DOMAIN_ID') != '193' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
        raise SystemExit('Synthetic PICO input requires localhost ROS domain 193')
    import rclpy
    from quest_msgs.msg import Joysticks
    from rclpy.qos import qos_profile_sensor_data
    from std_msgs.msg import Bool

    release = Path(__file__).resolve().parents[1]
    script = release / 'src/cruzr_pico/recording'
    runner = """
import sys, time
sys.path.insert(0, sys.argv.pop(1))
import teleop_blackbox as recorder
original = recorder.recording_start_identity
def slow(isolated):
    if not isolated:
        raise RuntimeError('The test must not query the robot')
    time.sleep(4.25)
    return original(isolated)
recorder.recording_start_identity = slow
raise SystemExit(recorder.main())
"""
    rclpy.init()
    node = rclpy.create_node('isolated_slow_capture_start_fixture')
    joy = node.create_publisher(Joysticks, '/pico_vr/joy_data', qos_profile_sensor_data)
    enable = node.create_publisher(Bool, '/mc/teleoperation/enable', qos_profile_sensor_data)
    with tempfile.TemporaryDirectory(prefix='cruzr-pico-slow-start-') as folder:
        root = Path(folder)
        log = root / 'test.log'
        with log.open('w') as out:
            proc = subprocess.Popen([sys.executable, '-B', '-c', runner, str(script),
                                     '--root', str(root), '--input-timeout', '1.5'],
                                    stdout=out, stderr=subprocess.STDOUT)
        def pump(seconds, pressed=False, publish=True):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise AssertionError(log.read_text())
                if publish:
                    msg = Joysticks()
                    msg.hands[1].b_button = pressed
                    joy.publish(msg)
                enable.publish(Bool(data=True))
                rclpy.spin_once(node, timeout_sec=.025)

        def session():
            entries = list(root.glob('teleop_*/session.json'))
            assert len(entries) == 1, log.read_text()
            return entries[0], json.loads(entries[0].read_text())

        try:
            pump(3.0)
            pump(.4, True)
            pump(1.8)
            status = json.loads((root / 'status.json').read_text())
            assert status['phase'] == 'checking_identity' and status['input_age_s'] < .4, status
            assert not list(root.glob('teleop_*')), 'Recorder committed before identity was returned'
            pump(3.2)
            p, data = session()
            assert data['phase'] == 'recording', data
            pump(3.5, publish=False)
            p, data = session()
            assert data['stop_reason'] == 'pico_input_lost' and not data['demonstration_complete'], data
            with sqlite3.connect(next((p.parent / 'raw').glob('*.db3')).as_uri() + '?mode=ro', uri=True) as db:
                assert db.execute('PRAGMA quick_check(1)').fetchone() == ('ok',)
            print('Slow 4.25s identity kept PICO input fresh; real input loss still stops and saves')
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
