"""Prepare named 22D position data for the native player. Live grip execution is not accepted."""
from copy import deepcopy
import hashlib
import json
from trajectory import ARMS, BODY, MODEL, finite, policy_chunk, replay_records
from native_gripper_codec import decode_frame, position_command

GRIPPERS = ('left_gripper', 'right_gripper')
NAMES = ARMS+BODY+GRIPPERS
UNITS = {'joint_positions': 'rad', 'gripper_positions': 'm'}


def is_full22(kind, source):
    if kind == 'pi05':
        return bool(set(source.get('action_schema', {}).get('names', [])) & set(GRIPPERS))
    return any(set(row.get('positions', {})) & set(GRIPPERS) for row in source)


def _initial(snapshot, contract):
    if (snapshot.get('model_sha256') != MODEL or snapshot.get('ready') is not True
            or snapshot.get('reference_source') != 'published native command; never encoder reseeding'
            or snapshot.get('gripper_ready') is not True
            or snapshot.get('gripper_reference_source') != 'published native GripCmd; never measured state'):
        raise ValueError('Full22 requires explicit published native joint and grip command references')
    q = {**snapshot['q_command'], **snapshot.get('q_gripper_command', {})}
    commands = snapshot['gripper_commands']
    if not set(NAMES) <= set(q) or set(commands) != set(GRIPPERS):
        raise ValueError('Full22 original command reference is incomplete')
    for name in BODY:
        if abs(finite(q[name])-contract['body_reference'][name]) > 1e-6:
            raise ValueError('Original body command reference changed: '+name)
    profiles = {}
    for name in GRIPPERS:
        command = commands[name]
        # Validate flags/profile while preserving original current/force/velocity.
        frame = position_command(finite(q[name]), command)
        profiles[name] = decode_frame(frame)
        if abs(finite(command['pos'])-q[name]) > 1e-6:
            raise ValueError('Grip command reference identity mismatch: '+name)
    return profiles


def prepare_full22(kind, source, snapshot, contract):
    if kind not in ('replay', 'pi05'):
        raise ValueError('Unsupported full22 source')
    profiles = _initial(snapshot, contract)
    initial = {**snapshot['q_command'], **snapshot.get('q_gripper_command', {})}
    joint_initial = {n:initial[n] for n in ARMS+BODY}
    if kind == 'pi05':
        schema = source['action_schema']
        names = schema['names']
        if (len(names) != 22 or set(names) != set(NAMES) or schema.get('units') != UNITS
                or schema.get('normalized') is not False
                or schema.get('encoding') != 'absolute_joint_positions'):
            raise ValueError('Full22 needs explicit names, absolute denormalized joints/rad and grippers/metres')
        if any(len(row) != 22 for row in source['actions']):
            raise ValueError('Full22 policy dimension mismatch')
        rows = [dict(zip(names, row)) for row in source['actions']]
        base_source = {**source, 'action_schema': {**schema, 'names': list(ARMS+BODY), 'units': 'rad'},
                       'actions': [[row[n] for n in ARMS+BODY] for row in rows]}
        base = policy_chunk(base_source, joint_initial, contract)
        grip_rows = [initial]+rows
    else:
        rows = [r['positions'] for r in source]
        if any(set(row) != set(NAMES) for row in rows) or any(r.get('units') != UNITS for r in source):
            raise ValueError('Full22 replay needs named22 records with mixed units')
        base_source = [{**r, 'positions': {n: r['positions'][n] for n in ARMS+BODY}, 'units': 'rad'} for r in source]
        base = replay_records(base_source, joint_initial, contract)
        grip_rows = rows
    if len(grip_rows) != len(base['points']):
        raise ValueError('Full22 trajectory length mismatch')
    for row in rows:
        for name in BODY:
            if (abs(finite(row[name])-contract['body_reference'][name]) > 1e-6
                    or abs(finite(row[name])-initial[name]) > 1e-6):
                raise ValueError('Full22 does not authorize changing the held body target: '+name)
    for name in GRIPPERS:
        if abs(finite(grip_rows[0][name])-initial[name]) > 1e-6:
            raise ValueError('First grip target differs from published command: '+name)
        for a, b, ta, tb in zip(grip_rows, grip_rows[1:], base['times_s'], base['times_s'][1:]):
            if abs(finite(b[name])-finite(a[name]))/(tb-ta) > profiles[name]['vel']+1e-9:
                raise ValueError('Grip trajectory exceeds existing command velocity: '+name)
        group = 'left_grip' if name == 'left_gripper' else 'right_grip'
        base['motion_data'][group] = [{'t': t, 'q': position_command(finite(row[name]), profiles[name])}
                                     for t, row in zip(base['times_s'], grip_rows)]
    for point, original in zip(base['points'], grip_rows):
        point.update({n: finite(original[n]) for n in GRIPPERS})
    base['schema'] = 'cruzr_native_full22_position_plan_v1'
    base['arguments']['robot'] = 'utars_with_grip'
    base['motion_data']['robot'] = 'Utars'
    base['initial_command'] = dict(base['points'][0])
    base['final_command'] = dict(base['points'][-1])
    base['gripper_commands_included'] = True
    base['body_hold_policy'] = 'all six input body targets validated against original hold; existing native body commands retained'
    base['live_gripper_execution_accepted'] = False
    # Persist only original published references; no encoder values become targets.
    reference = {k: deepcopy(snapshot[k]) for k in ['model_sha256', 'ready', 'reference_source',
                 'gripper_ready', 'gripper_reference_source', 'q_command', 'q_gripper_command', 'gripper_commands']}
    reference['active_goal_ids'] = list(snapshot.get('active_goal_ids', []))
    base['source'] = {'full22_kind': kind, 'full22_input': deepcopy(source), 'published_reference': reference,
                      'gripper_profiles_preserved': True, 'gripper_units': 'm',
                      'execution_requires_confirmed_idle_server': True,
                      'preparation_active_goal_ids': list(snapshot.get('active_goal_ids', []))}
    base.pop('sha256', None)
    base['sha256'] = hashlib.sha256(json.dumps(base, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return base


def validate_full22(plan, contract):
    source = plan['source']
    rebuilt = prepare_full22(source['full22_kind'], source['full22_input'], source['published_reference'], contract)
    if rebuilt != plan:
        raise ValueError('Full22 plan or native grip arguments changed after validation')
    return plan
