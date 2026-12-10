"""End-to-end B control with real ROS and SQLite, on localhost domain 193 only."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

def main():
    if os.environ.get('ROS_DOMAIN_ID') != '193' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
        raise SystemExit('Synthetic input is restricted to localhost ROS domain 193')
    import rclpy
    from quest_msgs.msg import Joysticks
    from std_msgs.msg import Bool
    from sensor_msgs.msg import JointState
    from rclpy.qos import qos_profile_sensor_data
    root = Path(__file__).resolve().parents[1]
    rclpy.init()
    node = rclpy.create_node('isolated_pico_fixture')
    joy = node.create_publisher(Joysticks, '/pico_vr/joy_data', qos_profile_sensor_data)
    enable = node.create_publisher(Bool, '/mc/teleoperation/enable', qos_profile_sensor_data)
    payload = JointState(name=['offline-passthrough'],position=[.345678])
    poses = [node.create_publisher(JointState, '/pico_vr/'+kind, qos_profile_sensor_data)
             for kind in ('pose_data','tele_data')]
    observed={key:set() for key in ('pose_data','tele_data')}
    sinks=[node.create_subscription(JointState,'/pico_vr/'+key,
                                    lambda data,key=key:observed[key].add(bytes(data)),
                                    qos_profile_sensor_data,raw=True) for key in observed]
    folder = Path(tempfile.mkdtemp(prefix='cruzr-pico-isolated-'))
    log = (folder/'test.log').open('w')
    proc = subprocess.Popen([sys.executable, str(root/'src/cruzr_pico/recording/teleop_blackbox.py'),
        '--root', str(folder), '--idle-seconds', '.6', '--input-timeout', '1.5'], stdout=log, stderr=subprocess.STDOUT)
    def pump(seconds, pressed=False, publish=True):
        until = time.monotonic()+seconds
        while time.monotonic() < until:
            if proc.poll() is not None: raise AssertionError((folder/'test.log').read_text())
            if publish:
                msg = Joysticks(); msg.hands[1].b_button = pressed
                msg.hands[0].squeeze = True; msg.hands[1].squeeze = True
                joy.publish(msg)
                for producer in poses: producer.publish(payload)
            enable.publish(Bool(data=True))
            rclpy.spin_once(node, timeout_sec=.02)
    def sessions(): return sorted(folder.glob('teleop_*/session.json'))
    try:
        status_path = folder/'status.json'
        deadline = time.monotonic()+5
        while not status_path.is_file() and time.monotonic() < deadline:
            time.sleep(.05)
        idle_status = json.loads(status_path.read_text())
        assert idle_status['phase'] == 'ready' and not idle_status['button_armed'], idle_status
        assert not idle_status['recording'] and idle_status['input_age_s'] is None, idle_status
        pump(5, True)
        assert not sessions(), 'Held-on-start/enable/grip must not start manual capture'
        with (folder/'.activity.lock').open('a') as busy:
            fcntl.flock(busy, fcntl.LOCK_EX)
            pump(.8, False); pump(1., True)
            assert not sessions(), 'Activity lock allowed a second writer'
            rejection = next(json.loads(line) for line in (folder/'test.log').read_text().splitlines()
                             if '"event": "capture_start_rejected"' in line)
            assert rejection['code'] == 'activity_lock', rejection
            assert rejection['trigger'] == 'pico_b_button', rejection
            assert rejection['locks']['.activity.lock']['owners'][0]['pid'] == os.getpid(), rejection
        pump(.8, False); pump(1., True)
        assert len(sessions()) == 1, (folder/'test.log').read_text()
        pump(2, False)
        assert json.loads(sessions()[0].read_text())['phase'] == 'recording', 'Auto idle incorrectly stopped manual capture'
        pump(4, True)
        first = json.loads(sessions()[0].read_text())
        assert first['phase'] == 'finished' and first['stop_reason'] == 'pico_b_button', first
        assert first['demonstration_complete'] and first['writer_error'] is None
        pump(2, True)
        assert len(sessions()) == 1, 'Held B or enable restarted capture'
        pump(.8, False); pump(1., True)
        assert len(sessions()) == 2, 'Next released/repressed B did not start'
        pump(5, publish=False)
        second = json.loads(sessions()[1].read_text())
        assert second['phase'] == 'finished' and second['stop_reason'] == 'pico_input_lost', second
        assert not second['demonstration_complete']
        pump(2, True)
        assert len(sessions()) == 2, 'Reconnect with held B must not record'
        # Web and B operate the same writer, including cross-origin start/stop.
        from concurrent.futures import ThreadPoolExecutor
        sys.path.insert(0,str(root/'src/cruzr_pico/recording'))
        from control_socket import request
        with ThreadPoolExecutor(1) as pool:
            pump(.8,False)
            selected = {'task': 'a'*32, 'dataset': 'b'*32}
            future=pool.submit(request,folder/'control.sock','start',
                               stationary_confirmed=True, task_dataset=selected)
            pump(1.,False)
            started = future.result()
            assert started['ok'] and len(sessions()) == 3
            third = json.loads(sessions()[2].read_text())
            assert started['session'] == third['session'] and third['task_dataset'] == selected
            pump(2.,True)
            assert json.loads(sessions()[2].read_text())['stop_reason']=='pico_b_button'
            pump(.8,False);pump(.8,True);pump(.6,False)
            future=pool.submit(request,folder/'control.sock','stop',expected_session='stale')
            pump(1.,False)
            assert not future.result()['ok']
            assert json.loads(sessions()[3].read_text())['phase'] == 'recording'
            future=pool.submit(request,folder/'control.sock','stop')
            pump(2.,False)
            assert future.result()['ok'] and len(sessions()) == 4
            fourth=json.loads(sessions()[3].read_text())
            assert fourth['stop_reason']=='web_stop' and fourth['demonstration_complete']
        import sqlite3
        for session in sessions():
            db = next((session.parent/'raw').glob('*.db3'))
            with sqlite3.connect(db) as conn:
                assert conn.execute('PRAGMA quick_check').fetchone() == ('ok',)
                for kind in ('pose_data','tele_data'):
                    raw=conn.execute('SELECT m.data FROM messages m JOIN topics t ON t.id=m.topic_id WHERE t.name=? LIMIT 1',
                                     ('/pico_vr/'+kind,)).fetchone()
                    assert raw is not None and raw[0] in observed[kind], (kind,raw[0].hex() if raw else None,[v.hex() for v in observed[kind]])
            coverage=json.loads(session.read_text())['raw_topic_coverage']['required']
            for kind in ('pose_data','tele_data','joy_data'):
                assert coverage['/pico_vr/'+kind]['state']=='present'
        print(json.dumps({'passed': True, 'test_root': str(folder), 'sessions': len(sessions()),
            'robot_domain_used': False, 'native_relays_started': False,
            'cases': ['ready-without-pico', 'startup-held', 'grip-enable-no-start', 'activity-lock-owner', 'B-start-stop', 'manual-no-idle-stop',
                      'no-auto-restart', 'next-episode', 'disconnect-save-incomplete', 'reconnect-held', 'SQLite-integrity',
                      'web-start-B-stop','B-start-web-stop','web-task-dataset-and-session','stale-web-stop-rejected']}))
    finally:
        proc.terminate()
        try: proc.wait(timeout=20)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        log.close(); node.destroy_node(); rclpy.shutdown()

if __name__ == '__main__': main()
