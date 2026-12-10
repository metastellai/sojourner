"""One native timestamped player goal. No SDK topic, direct component instance, controller switch or IK."""
import argparse
import json
import os
import signal
import time
from pathlib import Path
from trajectory import ARMS, validate_plan


def run(args):
    import rclpy
    from rclpy.action import ActionClient
    from mc_task_msgs.action import OutlineSdkPlay as NativeAction
    from unique_identifier_msgs.msg import UUID
    from action_msgs.srv import CancelGoal
    from ros_observer import NativeObserver
    plan = json.loads(args.plan.read_text())
    contract = json.loads(args.contract.read_text())
    validate_plan(plan, contract)
    whole = plan.get('schema') == 'cruzr_fullbody_plan_v1'
    names = tuple(plan['initial_command']) if whole else ARMS
    def positions(snapshot):
        return {**snapshot['q_command'], **snapshot.get('q_gripper_command', {})} if whole else snapshot['q_command']
    attempted = False
    handle = acceptance = result_future = None
    stopping = [False]
    def event(name, **fields):
        print(json.dumps({'event': name, 'session': args.session, 'goal_id': args.goal_id,
                          'monotonic_ns': time.monotonic_ns(), **fields}, allow_nan=False), flush=True)
    def interrupted(*_):
        stopping[0] = True
    rclpy.init()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupted)
    node = rclpy.create_node('cruzr_native_action_client', enable_rosout=False,
                            start_parameter_services=False)
    observer = NativeObserver(node, contract)
    client = ActionClient(node, NativeAction, '/mc/action/outline_sdk_play')
    cancel_by_id = node.create_client(CancelGoal, '/mc/action/outline_sdk_play/_action/cancel_goal')
    result_by_id = node.create_client(NativeAction.Impl.GetResultService,
                                      '/mc/action/outline_sdk_play/_action/get_result')
    def check():
        if stopping[0]:
            raise RuntimeError('Native source stopped')
        owner = json.loads(args.owner.read_text())
        native = json.loads(args.monitor.read_text())
        now = time.monotonic_ns()
        if (owner.get('session') != args.session or owner.get('mode') != plan['kind']
                or owner.get('stop_requested') or not 0 <= now-owner.get('monotonic_ns', 0) < 3_000_000_000):
            raise RuntimeError('Native input lease changed, expired or stopped')
        if (not native.get('ready') or native.get('native_controller_ownership_verified') is not True
                or not 0 <= now-native.get('monotonic_ns', 0) < 1_500_000_000
                or native.get('controllers', {}).get('manipulation_controller') != 'running'
                or native.get('controllers', {}).get('sdk_controller') == 'running'
                or native.get('sdk_publishers') != 0):
            raise RuntimeError('Exclusive native controller/hardware health lost')
        if any(native.get('input_seen_ages_s', {}).get(k, 0) < .5 for k in ('pose', 'joy')):
            raise RuntimeError('Factory Pico input is not quiet; native target sources may not overlap')
        snapshot = observer.snapshot()
        if not snapshot['ready']:
            raise RuntimeError('Native command/feedback/reference observation is stale or invalid')
        if whole and not snapshot['gripper_ready']:
            raise RuntimeError('Full-body grip command/state observation is stale or invalid')
        for endpoint, ids in snapshot['active_goal_ids_by_endpoint'].items():
            allowed = {args.goal_id} if endpoint == '/mc/action/outline_sdk_play' else set()
            if ids is not None and set(ids)-allowed:
                raise RuntimeError('An unowned factory goal is active')
        return snapshot
    def native_health():
        value = json.loads(args.monitor.read_text())
        return (value.get('ready') is True
                and value.get('native_controller_ownership_verified') is True
                and 0 <= time.monotonic_ns()-value.get('monotonic_ns', 0) < 1_500_000_000
                and value.get('controllers', {}).get('manipulation_controller') == 'running'
                and value.get('controllers', {}).get('sdk_controller') != 'running'
                and value.get('sdk_publishers') == 0)
    def wait(future, seconds, guarded=True):
        deadline = time.monotonic()+seconds
        while not future.done() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.02)
            if guarded:
                check()
        return future.done()
    def confirm_hold(seconds=1.):
        deadline = time.monotonic()+seconds
        previous = None
        stable_since = None
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.02)
            snapshot = observer.snapshot()
            if not native_health() or not snapshot['ready'] or snapshot['active_goal_ids']:
                previous = stable_since = None
                continue
            if whole and not snapshot['gripper_ready']: continue
            q = positions(snapshot)
            if previous is None or max(abs(q[n]-previous[n]) for n in names) > 1e-6:
                stable_since = time.monotonic()
                previous = q
            elif time.monotonic()-stable_since >= .15:
                return q
        raise RuntimeError('Terminal status did not establish stable native command holding')
    terminal_logged = False
    try:
        isolated = args.isolated_test and os.environ.get('ROS_DOMAIN_ID') == '193'
        if args.isolated_test and not isolated:
            raise RuntimeError('Isolated test requires ROS domain 193')
        if not isolated and contract.get('live_action_execution_accepted') is not True:
            raise RuntimeError('Native action execution remains gated until on-site timing/cancel acceptance')
        if whole and not isolated and contract.get('fullbody_live_execution_accepted') is not True:
            raise RuntimeError('Full-body timing, preparation and cancel acceptance is incomplete')
        if plan.get('gripper_commands_included') and not whole:
            raise RuntimeError('Native full22 plan prepared; live grip handoff/timing/cancel acceptance is not complete')
        # Collect original command intent; never substitute measured state.
        deadline = time.monotonic()+3
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.02)
            if observer.snapshot()['ready']:
                break
        snapshot = check()
        if snapshot['active_goal_ids']:
            raise RuntimeError('Stop the previous native action before changing target sources')
        if max(abs(positions(snapshot)[n]-plan['initial_command'][n]) for n in names) > 1e-6:
            raise RuntimeError('Held native command changed since plan preparation; no automatic repositioning')
        native = json.loads(args.monitor.read_text())
        if any(native.get('input_seen_ages_s', {}).get(k, 0) < .5 for k in ('pose', 'joy')):
            raise RuntimeError('Factory Pico input has not been confirmed quiet')
        if not client.wait_for_server(timeout_sec=1.):
            raise RuntimeError('Native ArmTask server unavailable')
        check()
        motion = args.plan.parent/('motion_'+args.goal_id+'.json')
        with motion.open('x') as stream:
            stream.write(json.dumps(plan['motion_data'], allow_nan=False, separators=(',', ':')))
        motion.chmod(0o444)
        goal = NativeAction.Goal()
        goal.robot = plan['arguments']['robot']
        goal.loop_num = 1
        goal.motion_file_path = str(motion.resolve())
        event('goal_submission', plan_sha256=plan['sha256'])
        attempted = True
        acceptance = client.send_goal_async(goal, goal_uuid=UUID(uuid=list(bytes.fromhex(args.goal_id))))
        if not wait(acceptance, 2.):
            raise RuntimeError('Native goal acceptance is unknown')
        handle = acceptance.result()
        if handle is None:
            raise RuntimeError('Native goal handle missing')
        if bytes(handle.goal_id.uuid).hex() != args.goal_id:
            handle = None
            raise RuntimeError('Native goal identity mismatch; refusing another goal handle')
        if not handle.accepted:
            event('goal_rejected')
            terminal_logged = True
            return 3
        event('goal_accepted')
        result_future = handle.get_result_async()
        if not wait(result_future, plan['times_s'][-1]+3.):
            raise RuntimeError('Native trajectory result timed out')
        response = result_future.result()
        if response is None or response.status not in (4, 5, 6):
            raise RuntimeError('Native terminal result missing')
        final = confirm_hold()
        if response.status == 4 and response.result.is_finished is True:
            if max(abs(final[n]-plan['final_command'][n]) for n in names) > 1e-6:
                raise RuntimeError('Native success did not reach the requested final command')
        event('terminal_result', status=response.status, native_finished=response.result.is_finished,
              description='native player result', hold_verified=True, final_command=final)
        terminal_logged = True
        return 0 if response.status == 4 and response.result.is_finished is True else 4
    except Exception as exc:
        event('execution_error', reason=str(exc))
        if not attempted:
            event('never_submitted')
        return 5
    finally:
        # A cancellation reply alone cannot release the source lock.
        if attempted and not terminal_logged:
            try:
                if handle is None and acceptance is not None and wait(acceptance, 2., False):
                    handle = acceptance.result()
                    if handle is not None and bytes(handle.goal_id.uuid).hex() != args.goal_id:
                        handle = None
                if handle is not None and not handle.accepted:
                    event('goal_rejected')
                    terminal_logged = True
                elif handle is None:
                    request = CancelGoal.Request()
                    request.goal_info.goal_id = UUID(uuid=list(bytes.fromhex(args.goal_id)))
                    cancel = cancel_by_id.call_async(request)
                    wait(cancel, 2., False)
                    event('cancel_requested', terminal=False, by_uuid=True)
                    request = NativeAction.Impl.GetResultService.Request()
                    request.goal_id = UUID(uuid=list(bytes.fromhex(args.goal_id)))
                    pending_result = result_by_id.call_async(request)
                    if wait(pending_result, 3., False):
                        response = pending_result.result()
                        if response and response.status in (4, 5, 6):
                            final = confirm_hold()
                            event('terminal_result', status=response.status,
                                  native_finished=response.result.is_finished,
                                  hold_verified=True, final_command=final)
                            terminal_logged = True
                elif handle is not None:
                    if result_future is None:
                        result_future = handle.get_result_async()
                    if not result_future.done():
                        cancel = handle.cancel_goal_async()
                        wait(cancel, 2., False)
                        event('cancel_requested', terminal=False)
                    if wait(result_future, 3., False):
                        response = result_future.result()
                        if response and response.status in (4, 5, 6):
                            final = confirm_hold()
                            event('terminal_result', status=response.status,
                                  native_finished=response.result.is_finished,
                                  hold_verified=True, final_command=final)
                            terminal_logged = True
                if not terminal_logged:
                    event('outcome_unresolved')
            except Exception as exc:
                event('outcome_unresolved', reason=str(exc))
        client.destroy()
        node.destroy_client(cancel_by_id)
        node.destroy_client(result_by_id)
        node.destroy_node()
        rclpy.try_shutdown()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan', type=Path, required=True)
    p.add_argument('--contract', type=Path, required=True)
    p.add_argument('--owner', type=Path, required=True)
    p.add_argument('--monitor', type=Path, required=True)
    p.add_argument('--session', required=True)
    p.add_argument('--goal-id', required=True)
    p.add_argument('--isolated-test', action='store_true')
    args = p.parse_args()
    for value in (args.session, args.goal_id):
        if len(value) != 32 or any(c not in '0123456789abcdef' for c in value):
            p.error('Canonical session/goal UUID required')
    raise SystemExit(run(args))


if __name__ == '__main__':
    main()
