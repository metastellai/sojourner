"""Prepare an upper-body replay from a finished B-button capture without ROS I/O."""
import argparse
from contextlib import closing
import hashlib
from itertools import groupby
import json
import math
from pathlib import Path
import sqlite3

from fullbody import GROUPS, digest, export_episode, prepare, prepare_start, validate
from trajectory import finite


ACTUATOR_TOPIC = '/mc/actuator_state'
ACTUATOR_TYPE = 'mc_state_msgs/msg/ActuatorState'
WHEELS = {'driving_wheel_left_motor', 'driving_wheel_right_motor'}
ZERO_CHASSIS_VELOCITY = {'driving_wheel_left_joint': 0.0, 'driving_wheel_right_joint': 0.0}
RECORDED_WHEEL_FEEDBACK_LIMIT_RAD_S = .02
MAX_WHEEL_GAP_NS = 50_000_000
MAX_AUTO_EDGE_TRIM_NS = 100_000_000
MAX_VENDOR_HOLD_NS = 100_000_000
GUARD_SCHEMA = 'cruzr_native_upper22_v2'


def compact_holds(frames):
    """Keep every change and both edges of each exact repeated target."""
    output = []
    for target, run in groupby(frames, key=lambda frame: frame['q']):
        first, *remaining = run
        output.append(first)
        if remaining:
            last = remaining[-1]
            begin = math.floor(first['t'] * 1e9 + .5)
            end = math.floor(last['t'] * 1e9 + .5)
            # Retain periodic holds so the vendor can observe stop requests.
            for stamp in range(begin+MAX_VENDOR_HOLD_NS, end, MAX_VENDOR_HOLD_NS):
                output.append({'t': stamp/1e9, 'q': target})
            output.append(last)
    return output


compact_grip_holds = compact_holds


def seal_for_native_guard(plan):
    """Bind the exact factory frame set to the native final-writer plan."""
    if plan.get('replay_mode') != 'upper22' or plan.get('chassis') != 'excluded':
        raise ValueError('Native Upper22 seal requires a no-chassis Upper22 plan')
    if plan.get('head_policy') != 'hold_at_start' or plan.get('head_reference_bound') is not True:
        raise ValueError('Native Upper22 seal requires the last issued head position')
    lines = [f"{GUARD_SCHEMA} {plan['model_sha256']}"]
    native_tracks = {}
    for group in GROUPS:
        frames = plan['tracks'][group]
        if group == 'head':
            # The installed Utars player and final writer use yaw, then pitch.
            frames = [{'t': frame['t'], 'q': [frame['q'][1], frame['q'][0]]} for frame in frames]
        # The old arm path treated identical targets as stays. Preserve their
        # duration while avoiding one vendor wakeup per repeated recorded point.
        frames = compact_holds(frames)
        width = 9 if group.endswith('_grip') else len(GROUPS[group])
        lines.append(f'{group} {len(frames)} {width}')
        previous = -1
        for frame in frames:
            stamp = math.floor(frame['t'] * 1e9 + .5)
            if (not 0 <= stamp <= 90_000_000_000 or stamp <= previous
                    or len(frame['q']) != width):
                raise ValueError('Native Upper22 guard frame time or width is not representable')
            values = ' '.join(format(finite(v), '.17g') for v in frame['q'])
            lines.append(f'{stamp} {values}')
            previous = stamp
        if group.endswith('_grip'):
            # Utars writes a GripCmd before sleeping for this frame's delta.
            # Send one duplicate hold, then carry each target on the next
            # input timestamp so the physical write follows the wire time.
            native_tracks[group] = [
                {'t': frame['t'], 'q': frames[max(0, i-1)]['q']} for i, frame in enumerate(frames)
            ] + [{'t': (previous + 1) / 1e9, 'q': frames[-1]['q']}]
        else:
            native_tracks[group] = frames
    wire = '\n'.join(lines)+'\n'
    if len(wire) > 8_000_000:
        raise ValueError('Native Upper22 guard plan exceeds the maximum wire size')
    value = hashlib.sha256(wire.encode('ascii')).hexdigest()
    return wire, {'robot': plan['motion_data']['robot'], **native_tracks, 'source': f'{GUARD_SCHEMA}:{value}'}


def recorded_decoder(episode):
    from rosbags.typesys import Stores, get_types_from_msg, get_typestore

    store = get_typestore(Stores.ROS2_HUMBLE)
    definitions = {}
    for directory in ('native_interfaces', 'interfaces'):
        for path in sorted((episode/directory).rglob('*.msg')):
            name = f'{path.parent.parent.name}/msg/{path.stem}'
            if name in store.types:
                continue
            parsed = get_types_from_msg(path.read_text(encoding='utf-8'), name)
            if name in definitions and parsed[name] != definitions[name]:
                if directory == 'native_interfaces':
                    raise ValueError(f'Conflicting recorded definitions for {name}')
                continue
            for key, definition in parsed.items():
                definitions.setdefault(key, definition)
    store.register(definitions)
    return store.deserialize_cdr


def wheel_samples(episode, decode):
    for path in sorted((episode/'raw').glob('*.db3')):
        wal = path.with_name(path.name+'-wal')
        if wal.exists() and wal.stat().st_size:
            raise ValueError(f'Raw bag has uncheckpointed writes: {path.name}')
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
            rows = db.execute(
                'SELECT topics.type, messages.data FROM messages JOIN topics ON topics.id=messages.topic_id '
                'WHERE topics.name=? ORDER BY messages.timestamp', (ACTUATOR_TOPIC,))
            for message_type, raw in rows:
                if message_type != ACTUATOR_TYPE:
                    raise ValueError('Unexpected recorded actuator message type')
                message = decode(raw, message_type)
                stamp = message.header.stamp
                stamp_ns = int(stamp.sec)*10**9 + int(stamp.nanosec)
                wheels = [item for item in message.act_item if item.name in WHEELS]
                if len(wheels) != 2 or {item.name for item in wheels} != WHEELS:
                    raise ValueError('Both native wheel actuators are required')
                if any(item.type != 'cruzr_s2_wheel' or item.control_mode != 1 or item.error_code for item in wheels):
                    raise ValueError('Recorded wheel actuator identity or health is invalid')
                yield (stamp_ns, max(abs(finite(item.cmd_vel)) for item in wheels),
                       max(abs(finite(item.velocity)) for item in wheels))


def recorded_wheel_summary(samples, interval):
    start, end = interval
    ordered = sorted(samples)
    if any(b[0] <= a[0] for a,b in zip(ordered, ordered[1:])):
        raise ValueError('Duplicate wheel feedback timestamp')
    before = [row for row in ordered if row[0] < start]
    after = [row for row in ordered if row[0] > end]
    selected = before[-1:] + [row for row in ordered if start <= row[0] <= end] + after[:1]
    if (len(selected) < 2 or abs(selected[0][0]-start) > MAX_WHEEL_GAP_NS
            or abs(selected[-1][0]-end) > MAX_WHEEL_GAP_NS
            or any(b[0]-a[0] > MAX_WHEEL_GAP_NS for a,b in zip(selected, selected[1:]))):
        raise ValueError('Wheel command evidence does not cover the selected capture interval')
    return {'samples': len(selected),
            'max_recorded_wheel_command_rad_s': max(row[1] for row in selected),
            'max_recorded_wheel_feedback_rad_s': max(row[2] for row in selected),
            'feedback_limit_rad_s': RECORDED_WHEEL_FEEDBACK_LIMIT_RAD_S,
            'feedback_over_limit_samples': sum(row[2] > RECORDED_WHEEL_FEEDBACK_LIMIT_RAD_S for row in selected)}


def check_stationary_commands(samples, interval):
    summary = recorded_wheel_summary(samples, interval)
    if summary['max_recorded_wheel_command_rad_s'] > 1e-9:
        raise ValueError('Upper22 requires a stationary chassis command throughout the selected interval')
    return summary


def trim_preview_edges(source, samples):
    """Clip an unobserved edge to an actual wheel sample for offline preview."""
    interval = source['common_interval_ns']
    if not interval or len(samples) < 2:
        return source, None
    start, end = interval
    first, last = min(x[0] for x in samples), max(x[0] for x in samples)
    trim_start = first-start if MAX_WHEEL_GAP_NS < first-start <= MAX_AUTO_EDGE_TRIM_NS else 0
    trim_end = end-last if MAX_WHEEL_GAP_NS < end-last <= MAX_AUTO_EDGE_TRIM_NS else 0
    if not (trim_start or trim_end) or start+trim_start >= end-trim_end:
        return source, None
    trim = {'start_s': trim_start/1e9, 'end_s': trim_end/1e9}
    source = {**source, 'manual_interval': {'from_s': trim['start_s'],
                                            'to_s': (end-trim_end-start)/1e9},
              'preview_edge_trim_s': trim}
    source.pop('sha256')
    source['sha256'] = digest(source)
    return source, trim


def build(episode, contract, *, speed=1., from_s=0., to_s=None, snapshot=None, fixed_zero_chassis=False):
    episode = Path(episode)
    meta = json.loads((episode/'session.json').read_text(encoding='utf-8'))
    if (meta.get('phase') != 'finished' or meta.get('trigger') != 'pico_b_button'
            or meta.get('validation_only') is not False or meta.get('data_complete') is not True
            or meta.get('demonstration_complete') is not True):
        raise ValueError('Choose a complete B-button demonstration')
    if meta.get('base_identity_check', {}).get('verified') is not True:
        raise ValueError('The recording lacks verified native wheel-command provenance')

    decode = recorded_decoder(episode)
    plan_source = export_episode(episode, from_s=from_s, to_s=to_s, decode=decode, upper22=True)
    wheel_feedback = list(wheel_samples(episode, decode))
    trim = None
    if snapshot is None and from_s == 0. and to_s is None:
        plan_source, trim = trim_preview_edges(plan_source, wheel_feedback)
    head = None
    if snapshot is not None:
        if snapshot.get('reference_source') != 'published native command; never encoder reseeding':
            raise ValueError('头部保持需要原生已下发参考')
        head = {name: snapshot['q_command'][name] for name in GROUPS['head']}
    plan = prepare(plan_source, contract, speed=speed, upper22=True, head_reference=head)
    if fixed_zero_chassis:
        # Wheels are held by the native chassis controller. Only the upper
        # body tracks are sent to the native motion player.
        plan['chassis_velocity_rad_s'] = dict(ZERO_CHASSIS_VELOCITY)
        plan['recorded_chassis_check'] = recorded_wheel_summary(wheel_feedback, plan['source_interval_ns'])
    else:
        plan['recorded_chassis_check'] = check_stationary_commands(wheel_feedback, plan['source_interval_ns'])
    if trim:
        plan['preview_edge_trim_s'] = trim
    plan['sha256'] = digest({key:value for key,value in plan.items() if key != 'sha256'})
    validate(plan, contract)
    transition = prepare_start(plan, snapshot, contract) if snapshot is not None else None
    return plan_source, plan, transition


def export_to(episode, output, *, speed=1., from_s=0., to_s=None, snapshot=None, fixed_zero_chassis=False):
    contract = json.loads(Path(__file__).with_name('fullbody_contract.json').read_text(encoding='utf-8'))
    source, plan, transition = build(episode, contract, speed=speed, from_s=from_s,
                                     to_s=to_s, snapshot=snapshot, fixed_zero_chassis=fixed_zero_chassis)
    documents = {'source.json': source}
    sealed = {}
    if snapshot is None:
        preview = {k: v for k, v in plan.items()
                   if k not in ('motion_data', 'initial_command', 'final_command', 'sha256')}
        preview['schema'] = 'cruzr_upper22_preview_v1'
        preview['names'] = [name for names in GROUPS.values() for name in names]
        preview['tracks'] = {k: v for k, v in plan['tracks'].items() if k != 'head'}
        preview['tracks']['head'] = {'policy': 'hold_at_start'}
        documents['preview.json'] = preview
    else:
        documents.update({'plan.json': plan, 'start-transition.json': transition})
        sealed = {name: seal_for_native_guard(candidate) for name, candidate in
                  [('playback', plan), ('approach', transition)]}
    output.mkdir(parents=True, exist_ok=False)
    for filename, doc in documents.items():
        with (output/filename).open('x', encoding='utf-8') as stream:
            json.dump(doc, stream, ensure_ascii=False, allow_nan=False)
    for name, (wire, motion) in sealed.items():
        (output/f'{name}-guard.txt').write_bytes(wire.encode('ascii'))
        with (output/f'{name}-motion.json').open('x', encoding='utf-8') as stream:
            json.dump(motion, stream, allow_nan=False)
    return {'output': str(output), 'mode': plan['replay_mode'], 'groups': list(GROUPS),
            'channels': len(plan['initial_command']), 'duration_s': plan['duration_s'],
            'speed': speed, 'source_sha256': source['sha256'],
            'head_policy': plan['head_policy'], 'grip_policy': plan['grip_policy'],
            'head_reference_bound': plan['head_reference_bound'],
            'recorded_chassis_check': plan['recorded_chassis_check'],
            **({'preview_edge_trim_s': plan['preview_edge_trim_s']} if 'preview_edge_trim_s' in plan else {}),
            'live_accepted': False, 'robot_commands_sent': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('episode', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--speed', choices=(.5, 1.), type=float, default=1.)
    parser.add_argument('--from-s', type=float, default=0.)
    parser.add_argument('--to-s', type=float)
    parser.add_argument('--published-snapshot', type=Path)
    parser.add_argument('--fixed-zero-chassis', action='store_true',
                        help='Use stationary wheel targets and keep recorded wheel speeds as diagnostics')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output directory already exists')
    snapshot = json.loads(args.published_snapshot.read_text(encoding='utf-8')) if args.published_snapshot else None
    print(json.dumps(export_to(args.episode, args.output, speed=args.speed,
                               from_s=args.from_s, to_s=args.to_s, snapshot=snapshot,
                               fixed_zero_chassis=args.fixed_zero_chassis)))


if __name__ == '__main__':
    main()
