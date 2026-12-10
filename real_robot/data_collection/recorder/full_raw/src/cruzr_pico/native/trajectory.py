"""Named joint trajectories for the factory timestamped player; no ROS or actuator side effects."""
import hashlib
import json
import math

MODEL = '06083544f182b9336ad6f40040a5a79955c19897cb0b78d9f597888dce0c2fa0'
PARTS = ('shoulder_pitch', 'shoulder_roll', 'shoulder_yaw', 'elbow_roll',
         'elbow_yaw', 'wrist_pitch', 'wrist_roll')
ARMS = tuple(f'{side}_{part}_joint' for side in ('L', 'R') for part in PARTS)
BODY = ('head_pitch_joint', 'head_yaw_joint', 'waist_yaw_joint',
        'lifter_pitch_1_joint', 'lifter_pitch_2_joint', 'lifter_pitch_3_joint')


def finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Finite numeric joint/time values required')
    return float(value)


def check_contract(contract):
    if contract.get('model_sha256') != MODEL or contract.get('controller') != 'manipulation_controller':
        raise ValueError('Native model/controller identity mismatch')
    if set(contract['body_reference']) != set(BODY):
        raise ValueError('Immutable body reference is incomplete')


def arm_positions(values, contract):
    """Reject unsupported actuators; never silently drop body or gripper actions."""
    if not isinstance(values, dict) or not set(ARMS) <= set(values):
        raise ValueError('All 14 named arm joints are required')
    unknown = set(values) - set(ARMS) - set(BODY)
    if unknown:
        raise ValueError('Unsupported native action channels require explicit adapter: ' + ','.join(sorted(unknown)))
    for name in BODY:
        if name in values and abs(finite(values[name]) - contract['body_reference'][name]) > 1e-6:
            raise ValueError('Body reference may not change: ' + name)
    result = {name: finite(values[name]) for name in ARMS}
    for name, value in result.items():
        limit = contract['limits'][name]
        if not limit['lower'] <= value <= limit['upper']:
            raise ValueError('Factory joint position limit: ' + name)
    return result


def build_plan(points, times, start_command, contract, *, kind='replay', source=None):
    check_contract(contract)
    if kind not in ('replay', 'pi05'):
        raise ValueError('Unsupported native source')
    if not 2 <= len(points) <= contract['max_waypoints'] or len(points) != len(times):
        raise ValueError('Bounded matching waypoints and timestamps required')
    t = [finite(v) for v in times]
    if t[0] != 0 or not 0 < t[-1] <= contract['max_duration_s'] or any(b <= a for a, b in zip(t, t[1:])):
        raise ValueError('Times must start at zero and strictly increase within the bounded duration')
    q = [arm_positions(p, contract) for p in points]
    start = arm_positions(start_command, contract)
    if max(abs(q[0][n] - start[n]) for n in ARMS) > 1e-6:
        raise ValueError('First recorded target differs from held command; explicit preparation is required')
    for a, b, ta, tb in zip(q, q[1:], t, t[1:]):
        for n in ARMS:
            speed = abs(b[n] - a[n]) / (tb - ta)
            if speed > contract['limits'][n]['velocity'] + 1e-9:
                raise ValueError('Recorded/policy segment exceeds factory velocity: ' + n)
    # Use the native timestamped player. MetaMove may lengthen custom durations.
    # Its SDK name describes the public API, not sdk_controller execution.
    robot = contract.get('native_player_robot')
    if robot != 'utars':
        raise ValueError('Installed native player robot identity is not verified')
    arguments = {'robot': robot, 'loop_num': 1}
    motion = {'robot': robot, 'source': 'cruzr_native_joint_plan_v1:model='+MODEL}
    for group, names in [('left_arm', ARMS[:7]), ('right_arm', ARMS[7:])]:
        motion[group] = [{'t': stamp, 'q': [row[n] for n in names]} for stamp, row in zip(t, q)]
    plan = {'schema': 'cruzr_native_joint_plan_v1', 'model_sha256': MODEL,
            'controller': 'manipulation_controller', 'kind': kind,
            'source': source, 'initial_command': start, 'final_command': q[-1],
            'times_s': t, 'points': q, 'action_task': 'outline_sdk_play',
            'action_endpoint': '/mc/action/outline_sdk_play',
            'arguments': arguments, 'motion_data': motion, 'body_commands_included': False,
            'gripper_commands_included': False, 'automatic_preparation': False,
            'timing_scope': 'native player timestamp fields unchanged; physical dispatch timing requires acceptance'}
    plan['sha256'] = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return plan


def replay_records(records, start_command, contract):
    if not records:
        raise ValueError('Empty replay')
    origin = records[0]['timestamp_ns']
    if isinstance(origin, bool) or not isinstance(origin, int) or origin <= 0:
        raise ValueError('Original integer source timestamps required')
    for row in records:
        if (row.get('model_sha256') != MODEL or row.get('units') != 'rad'
                or not isinstance(row.get('timestamp_ns'), int)):
            raise ValueError('Replay source model/radian units/timestamps missing')
    return build_plan([r['positions'] for r in records],
                      [(r['timestamp_ns']-origin)/1e9 for r in records], start_command,
                      contract, source={'format': 'named_joint_records', 'original_timestamps_preserved': True,
                                        'origin_source_ns': origin,
                                        'source_timestamps_ns': [r['timestamp_ns'] for r in records]})


def policy_chunk(request, start_command, contract):
    schema = request['action_schema']
    names = schema['names']
    if (request.get('model_sha256') != MODEL or schema.get('encoding') != 'absolute_joint_positions'
            or schema.get('units') != 'rad' or schema.get('normalized') is not False):
        raise ValueError('Policy requires verified denormalized absolute joint/radian schema and model identity')
    if any(not isinstance(request.get(k), str) or not request[k] for k in ('checkpoint_id', 'observation_id')):
        raise ValueError('Policy checkpoint and observation identities required')
    if len(set(names)) != len(names):
        raise ValueError('Duplicate policy channel names')
    dt = finite(schema['period_s'])
    if not .01 <= dt <= 1:
        raise ValueError('Explicit policy action period required')
    actions = request['actions']
    if not actions or any(len(row) != len(names) for row in actions):
        raise ValueError('Policy action dimensions differ from named schema')
    points = [arm_positions(start_command, contract)] + [dict(zip(names, row)) for row in actions]
    return build_plan(points, [i*dt for i in range(len(points))], start_command,
                      contract, kind='pi05', source={'observation_id': request.get('observation_id'),
                      'checkpoint_id': request.get('checkpoint_id'), 'cross_host_clock_verified': False})


def validate_plan(plan, contract):
    if plan.get('schema') == 'cruzr_fullbody_plan_v1':
        from fullbody import validate
        return validate(plan, contract)
    if plan.get('schema') == 'cruzr_native_full22_position_plan_v1':
        from native_full22 import validate_full22
        return validate_full22(plan, contract)
    rebuilt = build_plan(plan['points'], plan['times_s'], plan['initial_command'], contract,
                         kind=plan['kind'], source=plan.get('source'))
    if rebuilt != plan:
        raise ValueError('Plan digest or native arguments differ from validated trajectory')
    return plan
