"""Constrain a hardware trial to reviewed stationary-body recording intervals."""
import hashlib
import math
from pathlib import Path
import json

from fullbody import GROUPS, digest, native_zero_speed_grip, prepare, prepare_start, validate
from upper22 import seal_for_native_guard
from native_gripper_codec import encode_frame
from recording_bundle import checked_bytes, check_source, recording_bundle

WHEELS = {'driving_wheel_left_motor', 'driving_wheel_right_motor'}
GRIPPERS = {'left_gripper', 'right_gripper'}
TRIAL_SOURCES = Path(__file__).with_name('trial_sources.json')
TRIAL_ARM_EXCURSION_RAD = .08
RECORDING_START_TOLERANCE_RAD = 1e-6
HELD_BODY_ROUNDOFF_RAD = 1e-5


def wheel_sample(motors):
    wheels = {name: row for name, row in motors.items() if name.startswith('driving_wheel')}
    if set(wheels) != WHEELS:
        raise ValueError('两侧底盘轮反馈不完整')
    for row in wheels.values():
        if (row['type'] != 'cruzr_s2_wheel' or row['mode'] != 1 or row['error']
                or not math.isfinite(row['actual_velocity']) or abs(row['actual_velocity']) > .02
                or not math.isfinite(row['velocity']) or abs(row['velocity']) > 1e-9):
            raise ValueError('底盘轮未确认静止')
    return tuple(wheels[name][field]
                 for field in ('velocity', 'actual_velocity') for name in sorted(WHEELS))


def check_trial_source(source):
    if (not isinstance(source, dict) or source.get('head_policy') != 'hold_at_start'
            or source.get('grip_policy') != 'cruzr_pico_mode0_slew'):
        raise ValueError('试跑源轨迹的头部保持或夹爪策略不匹配')
    try:
        allowed = json.loads(TRIAL_SOURCES.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError('本体试跑来源清单无法读取') from exc
    selection = {key: source.get(key) for key in ('session', 'sha256', 'manual_interval')}
    if not isinstance(allowed, list) or selection not in allowed:
        raise ValueError('该录制、截取区间及摘要未登记为试跑来源')
    if source['sha256'] != digest({key: value for key, value in source.items() if key != 'sha256'}):
        raise ValueError('试跑源轨迹摘要不匹配')


def check_recording_test_source(source):
    """Admit only the reviewed window of the requested original recording."""
    return check_source(source, recording_bundle(source.get('session')), digest)


def load_desktop_plan(source, issued, grip_commands, identity, *, returning=False, review_sha256=None):
    """Reuse a fully checked plan only at the exact live handoff it was built for."""
    bundle = recording_bundle(source.get('session'))
    approval = check_source(source, bundle, digest)
    bundle.check_identity(identity)
    if bundle.evidence is not None and review_sha256 != digest(approval):
        raise ValueError('本条录制的预检报告在控制权交接后变化')
    alternate = returning or issued in approval.get('desktop_return_targets', ())
    raw = checked_bytes(bundle.return_plan if alternate else bundle.plan,
                        approval.get('desktop_return_sha256' if alternate else 'desktop_plan_sha256'))
    cached = json.loads(raw)
    expected = approval['reviewed_start']
    if alternate:
        variants = 'desktop_return_from' if returning else 'desktop_return_targets'
        if issued not in approval[variants]:
            raise ValueError('本体姿态不在已审核的起点过渡范围')
        cached = next((item for item in cached['returns' if returning else 'playbacks']
                       if item['issued'] == issued), {})
        expected = issued
    if (cached.get('source_sha256') != approval['sha256'] or
            cached['guard_release_id'] != identity['release_id'] or
            approval['guard_release_id'] != identity['release_id'] or
            cached['issued'] != issued or expected != issued or
            cached['grip_commands'] != grip_commands):
        raise ValueError('本体当前关节姿态或夹爪指令与预编译的回放起点不一致')
    plan = cached['plan']
    if approval.get('speed') is not None and plan.get('speed') != approval['speed']:
        raise ValueError('预编译轨迹速度与本体审核速度不一致')
    if hashlib.sha256(plan['plan_text'].encode('ascii')).hexdigest() != plan['sha256']:
        raise ValueError('预编译轨迹的写入保护摘要不匹配')
    return plan


def matching_held_grip_reference(reference, identity, guard, feedback):
    """Return the verified hold profile for a process that has seen both writers."""
    profiles = reference.get('published_grip_commands', {})
    if (reference.get('identity') != identity or guard.get('native_upper22_grip_observed') != [True, True]
            or set(profiles) != GRIPPERS):
        return None
    for name, profile in profiles.items():
        state = feedback.get(name, {})
        if (not native_zero_speed_grip(profile) or profile['pos'] != .05 or state.get('error') != 0
                or not math.isfinite(state.get('pos', math.nan)) or abs(state['pos']-profile['pos']) > .002):
            return None
    return profiles


def trial_feedback_complete(plan, samples, request_id, actuator_extrema=None):
    active = [row for row in samples if row['active'] and row['replay_request'] == request_id]
    if not active or not any(row['accepted'] > 0 for row in active):
        return False

    for group in ('left_grip', 'right_grip'):
        name = GROUPS[group][0]
        planned = [row['q'][5] for row in plan['motion_data'][group]]
        feedback = [row['gripper_feedback'].get(name, {}) for row in active]
        positions = [row.get('pos', math.nan) for row in feedback]
        if any(row.get('error') != 0 for row in feedback) or not all(map(math.isfinite, positions)):
            return False
        if max(planned) == min(planned):
            if any(abs(position - planned[0]) > .002 for position in positions):
                return False
        elif max(positions) - min(positions) < .03:
            return False

    for group in ('left_arm', 'right_arm'):
        planned = zip(*(row['q'] for row in plan['motion_data'][group]))
        feedback = [row['groups'][group]['feedback_q'] for row in active]
        if any(len(q) != len(GROUPS[group]) or not all(map(math.isfinite, q)) for q in feedback):
            return False
        for name, target, observed in zip(GROUPS[group], planned, zip(*feedback), strict=True):
            travel = max(target) - min(target)
            # Native guard snapshots are slower than the accepted motor stream.
            # Use both sets of measured positions with the same travel tolerance.
            extrema = (actuator_extrema or {}).get(name, ())
            if not all(map(math.isfinite, extrema)):
                return False
            measured = (*observed, *extrema)
            if travel >= .01 and max(measured) - min(measured) + .003 < travel:
                return False
    return True


def prepare_trial(source, issued, grip_commands, *, hold_test=False, recording_test=False, start_only=False):
    if recording_test:
        reviewed_start = check_recording_test_source(source)['reviewed_start']
    else:
        check_trial_source(source)
        reviewed_start = None
    return compile_trial(source, issued, grip_commands, hold_test=hold_test,
                         reviewed_start=reviewed_start, start_only=start_only)


def snap_float_boundary(recorded, limits):
    for group in ('left_arm', 'right_arm'):
        frames = recorded['tracks'][group]
        for index, name in enumerate(GROUPS[group]):
            lower, upper = limits[name]
            for row in frames:
                value = row['q'][index]
                if lower <= value <= upper:
                    continue
                if value == math.nextafter(lower, -math.inf):
                    row['q'][index] = lower
                elif value == math.nextafter(upper, math.inf):
                    row['q'][index] = upper
                else:
                    raise ValueError(f'原生写入关节限位不通过：{name}={value:.9f}，允许 [{lower}, {upper}] rad')
            recorded['initial_command'][name] = frames[0]['q'][index]
            recorded['final_command'][name] = frames[-1]['q'][index]


def compile_trial(source, issued, grip_commands, *, hold_test=False, reviewed_start=None, start_only=False,
                  native_arm_limits=None, path_preflight=False, speed=.5):
    """Compile without any robot I/O. Live callers must verify admission first."""
    recording_test = reviewed_start is not None
    if path_preflight and (not recording_test or not native_arm_limits):
        raise ValueError('过渡路径预检需要当前本体原生命令和关节限位')
    if recording_test:
        if (hold_test or set(reviewed_start) != set(issued)
                or any(not math.isfinite(issued[name])
                       or abs(value-issued[name]) > RECORDING_START_TOLERANCE_RAD
                       for name, value in reviewed_start.items())):
            raise ValueError('本体姿态已偏离整段验收预检起点')
    if set(grip_commands) != GRIPPERS or any(
            not native_zero_speed_grip(v) or abs(v['pos']-.05) > 1e-9 for v in grip_commands.values()):
        raise ValueError('首次试验要求两夹爪在已验证的 50 mm 保持位置')
    contract = json.loads(Path(__file__).with_name('fullbody_contract.json').read_text())
    head = {name: issued[name] for name in GROUPS['head']}
    recorded = prepare(source, contract, speed=speed, upper22=True, head_reference=head)
    if native_arm_limits:
        snap_float_boundary(recorded, native_arm_limits)
    if hold_test:
        duration = 1.0
        held = {**issued, **{name: profile['pos'] for name, profile in grip_commands.items()}}
        tracks = {}
        for group, names in GROUPS.items():
            q = encode_frame(grip_commands[names[0]]) if group.endswith('_grip') else [held[n] for n in names]
            tracks[group] = [{'t': t, 'q': q} for t in (0., duration)]
        plan = {**recorded, 'initial_command': held, 'final_command': held, 'tracks': tracks,
                'motion_data': {'robot': 'Utars', **tracks},
                'times_s': [0., duration], 'duration_s': duration}
        return seal_trial(plan, contract, 0., 0., hold_test=True)
    for group in ('waist', 'lifter'):
        frames = recorded['tracks'][group]
        held = [issued[name] for name in GROUPS[group]]
        if recording_test:
            # A reviewed stationary recording keeps the body's exact live
            # target. A recorded body movement must still be rejected.
            source_start = frames[0]['q']
            if any(abs(value-target) > HELD_BODY_ROUNDOFF_RAD for row in frames
                   for value, target in zip(row['q'], source_start, strict=True)):
                raise ValueError('本次整段验收要求腰部和升降保持原位')
        elif any(row['q'] != frames[0]['q'] for row in frames):
            raise ValueError('首次试验的录制包含腰或升降动作')
        recorded['tracks'][group] = [{'t': row['t'], 'q': held} for row in (frames[0], frames[-1])]
        recorded['motion_data'][group] = recorded['tracks'][group]
        for name in GROUPS[group]:
            recorded['initial_command'][name] = recorded['final_command'][name] = issued[name]
    recorded.pop('sha256')
    recorded['sha256'] = digest(recorded)
    validate(recorded, contract)
    if not path_preflight:
        for group in ('left_arm', 'right_arm'):
            checked = recorded['tracks'][group][:1] if recording_test else recorded['tracks'][group]
            distance, name = max((abs(q-issued[n]), n) for row in checked for n, q in zip(GROUPS[group], row['q']))
            if distance > TRIAL_ARM_EXCURSION_RAD:
                raise ValueError(f'{name} 距录制目标 {distance:.6f} rad，起点上限 {TRIAL_ARM_EXCURSION_RAD:.3f} rad')
    q_grip = {name: value['pos'] for name, value in grip_commands.items()}
    snapshot = {'model_sha256': recorded['model_sha256'], 'ready': True, 'gripper_ready': True,
                'reference_source': 'published native command; never encoder reseeding',
                'gripper_reference_source': 'published native GripCmd; never measured state',
                'q_command': issued, 'q_gripper_command': q_grip, 'gripper_commands': grip_commands}
    if any(abs(recorded['initial_command'][n]-q_grip[n]) > 1e-9 for n in GRIPPERS):
        raise ValueError('首次试验不在起点过渡中移动夹爪')
    # The archived source may move faster. These additional caps apply only
    # to the newly generated approach/return and do not alter recorded frames.
    approach_limits = None
    if path_preflight:
        approach_limits = {}
        for name, (lower, upper) in native_arm_limits.items():
            base = contract['limits'][name]
            approach_limits[name] = {'lower': max(lower, base['lower']), 'upper': min(upper, base['upper']),
                                     'velocity': min(.5, base['velocity']),
                                     'acceleration': min(.25, base.get('acceleration', .25))}
    approach = prepare_start(recorded, snapshot, contract, transition_limits=approach_limits)
    offset = approach['duration_s']
    if start_only:
        return seal_trial(approach, contract, offset, 0., hold_test=False)
    duration = offset + recorded['duration_s']
    tracks = {group: approach['tracks'][group] + [
        {'t': offset + row['t'], 'q': row['q']} for row in frames[1:]]
        for group, frames in recorded['tracks'].items()}
    plan = {**recorded, 'initial_command': approach['initial_command'], 'tracks': tracks,
            'motion_data': {'robot': 'Utars', **tracks},
            'times_s': [0., duration], 'duration_s': duration}
    return seal_trial(plan, contract, offset, recorded['duration_s'], hold_test=False)


def seal_trial(plan, contract, transition_s, recorded_duration_s, *, hold_test):
    plan.pop('sha256')
    plan['sha256'] = digest(plan)
    validate(plan, contract)
    wire, motion = seal_for_native_guard(plan)
    return {'plan_text': wire, 'motion_data': motion, 'sha256': hashlib.sha256(wire.encode('ascii')).hexdigest(),
            'recorded_duration_s': recorded_duration_s, 'transition_s': transition_s,
            'duration_s': plan['duration_s'], 'speed': plan['speed'], 'hold_test': hold_test,
            'final_command': plan['final_command']}
