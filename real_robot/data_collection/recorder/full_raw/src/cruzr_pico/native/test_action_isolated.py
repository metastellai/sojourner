"""ROS domain 193 only: real action worker against synthetic state and a fake factory server."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path


def main():
    assert os.environ.get('ROS_DOMAIN_ID') == '193' and os.environ.get('ROS_LOCALHOST_ONLY') == '1', 'Synthetic state requires localhost domain 193'
    import rclpy
    from rclpy.action import ActionServer, GoalResponse, CancelResponse
    from rclpy.callback_groups import ReentrantCallbackGroup
    from rclpy.executors import MultiThreadedExecutor
    from rclpy.qos import qos_profile_sensor_data
    from mc_task_msgs.action import ArmTask, OutlineSdkPlay
    from mc_task_msgs.msg import RobotCommand, JointCmd
    from mc_state_msgs.msg import ActuatorState
    from rosidl_runtime_py.utilities import get_message
    from sensor_msgs.msg import JointState
    from trajectory import ARMS, BODY, build_plan
    from execution_observation import GROUPS
    from cruzr_native_controller_policy import inspect_controllers, NATIVE_CLASS
    from action_state import mark, resolve
    parser = argparse.ArgumentParser()
    parser.add_argument('--scenario', choices=['success', 'pi05_success', 'reject', 'vendor_error', 'cancel', 'cancel_stalls',
                                               'controller_lost', 'motor_fault', 'sdk_alias', 'full22_blocked', 'start_mismatch',
                                               'fullbody_success', 'fullbody_cancel'], required=True)
    a = parser.parse_args()
    contract = json.loads(Path(__file__).with_name('motion_contract.json').read_text())
    q = {**{n: 0. for n in ARMS}, **contract['body_reference']}
    start = dict(q)
    end = {**q, ARMS[0]: .01}
    plan = build_plan([q, end], [0., .2], q, contract)
    whole = a.scenario.startswith('fullbody_')
    gq = {'left_gripper':.02,'right_gripper':.02}
    grip_profile = {'init':0,'mode':0,'stop':0,'reset':0,'homing':0,'pos':.02,'vel':.05,'force':1.,'cur':.2}
    if whole:
        from fullbody import GROUPS as ALL_GROUPS, tracks_from_events, prepare, digest
        contract = json.loads(Path(__file__).with_name('fullbody_contract.json').read_text())
        events={}
        for group,names in ALL_GROUPS.items():
            rows=[]
            for i in range(11):
                positions={n:(gq[n]+i*.0001 if group.endswith('_grip') else q[n]+i*.0001) for n in names}
                row={'timestamp_ns':1_000_000_000+i*20_000_000,'positions':positions}
                if group.endswith('_grip'):row['profile']={**grip_profile,'pos':positions[names[0]]}
                rows.append(row)
            events[group]=rows
        source=tracks_from_events(events);source['sha256']=digest(source)
        plan=prepare(source,contract,speed=1.)
    if a.scenario == 'pi05_success':
        from trajectory import policy_chunk, MODEL
        request = {'model_sha256': MODEL, 'checkpoint_id': 'synthetic-policy', 'observation_id': 'frame-1',
                   'action_schema': {'names': list(ARMS), 'encoding': 'absolute_joint_positions',
                                     'units': 'rad', 'normalized': False, 'period_s': .2},
                   'actions': [[end[n] for n in ARMS]]}
        plan = policy_chunk(request, q, contract)
    if a.scenario == 'full22_blocked':
        from native_full22 import prepare_full22, NAMES, UNITS, GRIPPERS
        from native_gripper_codec import decode_frame
        from trajectory import MODEL
        snapshot={'model_sha256':MODEL,'ready':True,'reference_source':'published native command; never encoder reseeding',
            'gripper_ready':True,'gripper_reference_source':'published native GripCmd; never measured state',
            'q_command':q,'q_gripper_command':{n:.02 for n in GRIPPERS},
            'gripper_commands':{n:decode_frame([0,0,0,0,0,.02,.05,1.,.2]) for n in GRIPPERS}}
        target={**end,**{n:.021 for n in GRIPPERS}}
        request={'model_sha256':MODEL,'checkpoint_id':'isolated22','observation_id':'frame-1',
            'action_schema':{'names':list(NAMES),'units':UNITS,'normalized':False,'encoding':'absolute_joint_positions','period_s':.2},
            'actions':[[target[n] for n in NAMES]]}
        plan=prepare_full22('pi05',request,snapshot,contract)
    if a.scenario == 'start_mismatch':
        plan = build_plan([end, q], [0., .2], end, contract)
    rclpy.init()
    node = rclpy.create_node('native_action_fake_server_'+uuid.uuid4().hex[:8], enable_rosout=False)
    callback_group = ReentrantCallbackGroup()
    pubs = {g: node.create_publisher(RobotCommand, '/mc/'+g+'/joint_command', qos_profile_sensor_data) for g in GROUPS}
    feedback = node.create_publisher(JointState, '/mc/whole_joint_states', qos_profile_sensor_data)
    actuator_pub = node.create_publisher(ActuatorState, '/mc/actuator_state', qos_profile_sensor_data)
    if whole:
        from ecat_task_msgs.msg import GripCmd, GripStatus
        grip_pubs={s:(node.create_publisher(GripCmd,'/ecat/'+s+'_grip/cmd',qos_profile_sensor_data),
                      node.create_publisher(GripStatus,'/ecat/'+s+'_grip/state',qos_profile_sensor_data)) for s in ('left','right')}
    item_name = ActuatorState.get_fields_and_field_types()['act_item'].split('<')[1].split('>')[0].split(',')[0]
    if item_name.count('/') == 1:
        package, name = item_name.split('/')
        item_name = package+'/msg/'+name
    ActuatorItem = get_message(item_name)
    received = []
    accepted_at = [None]
    def goal(request):
        received.append({'robot': request.robot, 'loop_num': request.loop_num,
                         'motion': json.loads(Path(request.motion_file_path).read_text())})
        return GoalResponse.REJECT if a.scenario == 'reject' else GoalResponse.ACCEPT
    def execute(handle):
        accepted_at[0] = time.monotonic()
        motion = json.loads(Path(handle.request.motion_file_path).read_text())
        assert handle.request.robot == ('utars_with_grip' if whole else 'utars') and handle.request.loop_num == 1
        assert set(motion) == ({'robot',*ALL_GROUPS} if whole else {'robot','source','left_arm','right_arm'})
        assert len(motion['left_arm'][0]['q']) == 7
        limit = 6. if a.scenario == 'cancel_stalls' else .2
        while time.monotonic()-accepted_at[0] < limit:
            elapsed = time.monotonic()-accepted_at[0]
            if whole:
                f=min(1.,elapsed/.2)
                for n in q:q[n]=start[n]+.001*f
                for n in gq:gq[n]=.02+.001*f
            else:q[ARMS[0]] = .01*min(1., elapsed/.2)
            if handle.is_cancel_requested and a.scenario != 'cancel_stalls':
                handle.canceled()
                result = OutlineSdkPlay.Result()
                result.is_finished = False
                return result
            time.sleep(.005)
        if whole:
            for n in q:q[n]=start[n]+.001
            for n in gq:gq[n]=.021
        else:q[ARMS[0]] = .01
        if handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.succeed()
        result = OutlineSdkPlay.Result()
        result.is_finished = a.scenario != 'vendor_error'
        return result
    arm_server = ActionServer(node, ArmTask, '/mc/manipulation/action', lambda _: ArmTask.Result(),
                              goal_callback=lambda _: GoalResponse.REJECT, callback_group=callback_group)
    server = ActionServer(node, OutlineSdkPlay, '/mc/action/outline_sdk_play', execute,
                          goal_callback=goal, cancel_callback=lambda _: CancelResponse.ACCEPT,
                          callback_group=callback_group)
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    session, goal_id = uuid.uuid4().hex, uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix='native_action_isolated_') as directory:
        directory = Path(directory)
        owner, monitor = directory/'owner.json', directory/'monitor.json'
        plan_file, contract_file = directory/'plan.json', directory/'contract.json'
        plan_file.write_text(json.dumps(plan))
        contract_file.write_text(json.dumps(contract))
        intent = mark(directory, session, goal_id, plan['sha256'])
        def save(path, value):
            pending = path.with_suffix('.tmp')
            pending.write_text(json.dumps(value))
            pending.replace(path)
        def update():
            stamp = node.get_clock().now().to_msg()
            for group, names in GROUPS.items():
                msg = RobotCommand()
                msg.header.stamp = stamp
                for name in names:
                    cmd = JointCmd()
                    cmd.name, cmd.position, cmd.control_mode = name, float(q[name]), 2
                    msg.joint_cmd.append(cmd)
                pubs[group].publish(msg)
            msg = JointState()
            msg.header.stamp = stamp
            msg.name, msg.position = list(q), list(map(float, q.values()))
            feedback.publish(msg)
            now = time.monotonic_ns()
            fault = accepted_at[0] is not None and time.monotonic()-accepted_at[0] > .06
            stop = fault and a.scenario in ('cancel', 'cancel_stalls')
            lost = fault and a.scenario == 'controller_lost'
            motors = ActuatorState()
            motors.header.stamp = stamp
            for i, name in enumerate(q):
                item = ActuatorItem()
                item.name = name.removesuffix('_joint')+'_motor'
                item.current = 0.
                item.error_code = 1 if fault and a.scenario == 'motor_fault' and i == 0 else 0
                motors.act_item.append(item)
            actuator_pub.publish(motors)
            if whole:
                for side,(cp,sp) in grip_pubs.items():
                    cmd=GripCmd();state=GripStatus()
                    for m in (cmd,state):m.header.stamp.sec=stamp.sec;m.header.stamp.nanosec=stamp.nanosec
                    for k,v in {**grip_profile,'pos':gq[side+'_gripper']}.items():setattr(cmd,k,v)
                    state.init_state=0;state.homed=0;state.error_code=0
                    state.pos=float(gq[side+'_gripper']);state.vel=0.;state.cur=0.
                    cp.publish(cmd);sp.publish(state)
            stop = stop or (fault and a.scenario == 'fullbody_cancel')
            save(owner, {'session': session, 'mode': plan['kind'], 'monotonic_ns': now, 'stop_requested': stop})
            alias = fault and a.scenario == 'sdk_alias'
            def record(name, kind, state):
                return {'name':name,'type':kind,'state':state,'claimed_resources':[
                    {'hardware_interface':'rosa_control::hardware_interface::MultimodeJointInterface',
                     'resources':list(ARMS+BODY)}]}
            rows=[record('manipulation_controller',NATIVE_CLASS,'stopped' if lost else 'running'),
                  record('sdk_controller','sdk_controller::StandardSdkController','running' if lost else 'stopped')]
            if alias:rows.append(record('renamed_policy','sdk_controller::StandardSdkController','running'))
            ownership=inspect_controllers(rows)
            save(monitor, {'ready': ownership['verified'], 'native_controller_ownership_verified': ownership['verified'],
                           'monotonic_ns': now, 'sdk_publishers': 0,
                           'controllers': ownership['controllers'], 'controller_types':ownership['controller_types'],
                           'input_seen_ages_s': {'pose': 1e9, 'joy': 1e9}})
        timer = node.create_timer(.02, update)
        def statuses():
            server._handle.publish_status()
            arm_server._handle.publish_status()
        status_timer = node.create_timer(.05, statuses)
        update()
        thread = threading.Thread(target=executor.spin, daemon=True)
        thread.start()
        try:
            result = subprocess.run([sys.executable, str(Path(__file__).with_name('action_worker.py')),
                '--plan', str(plan_file), '--contract', str(contract_file), '--owner', str(owner),
                '--monitor', str(monitor), '--session', session, '--goal-id', goal_id, '--isolated-test'],
                capture_output=True, text=True, timeout=18)
            events = []
            for line in result.stdout.splitlines():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass
            clean = resolve(directory, intent, events, True)
            if a.scenario in ('success', 'pi05_success','fullbody_success'):
                assert result.returncode == 0 and clean, (result.stdout, result.stderr)
                assert received == [{'robot': 'utars_with_grip' if whole else 'utars', 'loop_num': 1, 'motion': plan['motion_data']}]
            elif a.scenario in ('reject', 'vendor_error', 'cancel', 'start_mismatch', 'full22_blocked','fullbody_cancel'):
                assert result.returncode != 0 and clean, (result.stdout, result.stderr)
                if a.scenario in ('start_mismatch','full22_blocked'):
                    assert not received
            else:
                assert result.returncode != 0 and not clean, (result.stdout, result.stderr)
                assert (directory/'native_action_pending.json').exists()
            if not whole:assert all(abs(q[n]-start[n]) <= 1e-12 for n in BODY)
            print(json.dumps({'scenario': a.scenario, 'passed': True, 'returncode': result.returncode,
                              'intent_resolved': clean, 'received_goals': len(received),
                              'events': events, 'domain': 193, 'robot_connections': 0,
                              'controller_switches': 0, 'body_commands_unchanged': not whole}))
        finally:
            timer.cancel()
            status_timer.cancel()
            executor.shutdown(timeout_sec=8.)
            thread.join(timeout=1.)
            server.destroy()
            arm_server.destroy()
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == '__main__':
    main()
