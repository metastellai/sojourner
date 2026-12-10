"""Export original named native arm targets from a finished blackbox session, never measured actions."""
import argparse
import hashlib
import itertools
import json
import math
import sqlite3
from pathlib import Path
from trajectory import MODEL, ARMS

TOPICS = {'/mc/left_arm/joint_command': 'left', '/mc/right_arm/joint_command': 'right'}


def merge(events, *, from_s=0., to_s=None, max_gap_s=.02):
    events = sorted(events, key=lambda row: row['timestamp_ns'])
    first = {side: next((e['timestamp_ns'] for e in events if e['side'] == side), None)
             for side in ('left', 'right')}
    if any(v is None for v in first.values()):
        raise ValueError('Both native arm command streams are required')
    origin = max(first.values())
    if from_s < 0 or (to_s is not None and to_s <= from_s):
        raise ValueError('Invalid original source-time selection')
    latest, rows, previous = {}, [], None
    for stamp, batch in itertools.groupby(events, lambda row: row['timestamp_ns']):
        for event in batch:
            old = latest.get(event['side'])
            if old and old['timestamp_ns'] == stamp:
                if old['positions'] != event['positions']:
                    raise ValueError('Conflicting native commands share a source timestamp')
                continue
            latest[event['side']] = event
        elapsed = (stamp-origin)/1e9
        if elapsed < from_s or (to_s is not None and elapsed > to_s):
            continue
        if len(latest) != 2 or any((stamp-e['timestamp_ns'])/1e9 > max_gap_s for e in latest.values()):
            raise ValueError('Missing component command coverage; select a complete segment explicitly')
        if previous is not None and (stamp-previous)/1e9 > max_gap_s:
            raise ValueError('Observed recording gap; no missing frames will be filled')
        positions = {n: v for event in latest.values() for n, v in event['positions'].items()}
        if set(positions) != set(ARMS) or any(not math.isfinite(v) for v in positions.values()):
            raise ValueError('Invalid native arm layout or values')
        rows.append({'timestamp_ns': stamp, 'model_sha256': MODEL, 'units': 'rad', 'positions': positions,
                     'component_source_ns': {s: e['timestamp_ns'] for s, e in latest.items()},
                     'provenance': 'causal latest-component merge of original native command targets; no interpolation'})
        previous = stamp
    if len(rows) < 2:
        raise ValueError('Insufficient original command rows in selection')
    return rows


def export(session, *, from_s=0., to_s=None, max_gap_s=.02):
    metadata = json.loads((session/'session.json').read_text())
    if metadata.get('phase') != 'finished' or metadata.get('writer_error'):
        raise ValueError('Only a finished nonfailed recording may be exported')
    if metadata.get('identity', {}).get('model', {}).get('sha256') != MODEL:
        raise ValueError('Recorded immutable model identity missing or different')
    from rclpy.serialization import deserialize_message
    from mc_task_msgs.msg import RobotCommand
    events = []
    for db in sorted((session/'raw').glob('*.db3')):
        with sqlite3.connect('file:'+str(db)+'?mode=ro', uri=True) as connection:
            topics = {i: (name, typ) for i, name, typ in connection.execute('SELECT id,name,type FROM topics')}
            sdk_ids = [i for i, (name, _) in topics.items() if name == '/mc/sdk/robot_command']
            for tid in sdk_ids:
                if connection.execute('SELECT 1 FROM messages WHERE topic_id=? LIMIT 1', (tid,)).fetchone():
                    raise ValueError('SDK commands exist in session; do not label native target stream as the executed source')
            for tid, (name, typ) in topics.items():
                if name not in TOPICS:
                    continue
                if typ != 'mc_task_msgs/msg/RobotCommand':
                    raise ValueError('Unexpected native command message type')
                side = TOPICS[name]
                expected = set(ARMS[:7] if side == 'left' else ARMS[7:])
                for received_ns, data in connection.execute('SELECT timestamp,data FROM messages WHERE topic_id=?', (tid,)):
                    msg = deserialize_message(data, RobotCommand)
                    stamp = msg.header.stamp.sec*10**9+msg.header.stamp.nanosec
                    names = [j.name for j in msg.joint_cmd]
                    if stamp <= 0 or set(names) != expected or len(names) != 7 or any(j.control_mode != 2 for j in msg.joint_cmd):
                        raise ValueError('Incomplete/nonposition native arm command')
                    events.append({'side': side, 'timestamp_ns': stamp,
                                   'positions': {j.name: j.position for j in msg.joint_cmd}})
    rows = merge(events, from_s=from_s, to_s=to_s, max_gap_s=max_gap_s)
    return rows, {'session': str(session), 'source': 'native command topics, not joint-state feedback',
                  'model_sha256': MODEL, 'source_clock': 'motion-computer command headers',
                  'cross_host_receive_clock_alignment_used': False,
                  'all_source_messages_guaranteed': False, 'observed_gap_bound_s': max_gap_s,
                  'metadata_sha256': hashlib.sha256((session/'session.json').read_bytes()).hexdigest(),
                  'records': len(rows), 'selected_duration_s': (rows[-1]['timestamp_ns']-rows[0]['timestamp_ns'])/1e9,
                  'original_data_modified': False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--session', type=Path, required=True)
    p.add_argument('--from-s', type=float, default=0.)
    p.add_argument('--to-s', type=float)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    rows, report = export(a.session, from_s=a.from_s, to_s=a.to_s)
    a.output.write_text(''.join(json.dumps(row, allow_nan=False)+'\n' for row in rows))
    a.output.with_suffix('.receipt.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps({**report, 'output': str(a.output), 'robot_goals_sent': 0}))


if __name__ == '__main__':
    main()
