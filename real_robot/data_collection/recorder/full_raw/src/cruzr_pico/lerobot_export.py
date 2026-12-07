"""Offline native-CDR -> aligned 10 Hz LeRobot v3. Never contacts the robot.

Raw bags are read only. A failed export remains a failed job, not a training
episode. This is an adapter to the existing recorder and official LeRobot writer.
"""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from .training_profile import (ACTION_ANCHOR_TOPIC, ACTION_JOINTS, CAMERAS, GRIPPERS, MODEL_SHA256,
                               STATE_JOINTS, VECTOR_NAMES, TRAINING_FPS, align_segments, capture_contract)
from .recording.timing_diagnostics import summarize as summarize_timing
from .base_data import (ACTUATORS, ODOMETRY, IMUS, FORCES, BASE_ACTION_NAMES,
                        validate_profile, wheel_commands, wheel_feedback, odometry_vectors, sensor_vector, sensor_feature)

COMMANDS = {f'/mc/{group}/joint_command': names for group, names in (
    ('left_arm', ACTION_JOINTS[:7]), ('right_arm', ACTION_JOINTS[7:14]),
    ('head', ACTION_JOINTS[14:16]), ('lifter', ACTION_JOINTS[16:19]),
    ('waist', ACTION_JOINTS[19:20]))}
GRIP_STATE = tuple('/ecat/'+side+'_grip/state' for side in ('left', 'right'))
GRIP_CMD = tuple('/ecat/'+side+'_grip/cmd' for side in ('left', 'right'))
JOINT_STATE = '/mc/whole_joint_states'
REQUIRED = {JOINT_STATE, ACTUATORS, ODOMETRY, *IMUS, *FORCES, *COMMANDS, *GRIP_STATE, *GRIP_CMD, *(c['topic'] for c in CAMERAS.values())}


def atomic_json(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)+'\n')
    temp.replace(path)


def text(value):
    return value if isinstance(value, str) else bytes(value.data)[:value.size].split(b'\0')[0].decode()


def header_info(msg):
    stamp = msg.header.stamp
    nsec = getattr(stamp, 'nanosec', getattr(stamp, 'nsec', 0))
    return {'source_header_ns': int(stamp.sec)*10**9+int(nsec),
            'source_frame_id': text(msg.header.frame_id)}


def finite(values, length):
    values = [float(v) for v in values]
    if len(values) != length or not all(math.isfinite(v) for v in values):
        raise ValueError('Missing/nonfinite vector; no zero filling allowed')
    return values


def positions(msg, names, *, command=False):
    if command:
        if any(j.control_mode != 2 for j in msg.joint_cmd): raise ValueError('Non-position command')
        pairs = [(text(j.name), j.position) for j in msg.joint_cmd]
    else:
        if len(msg.name) != len(msg.position): raise ValueError('Malformed joint state')
        pairs = list(zip(map(text, msg.name), msg.position))
    values = dict(pairs)
    if len(values) != len(pairs): raise ValueError('Duplicate joint names')
    if not set(names).issubset(values): raise ValueError('Missing joint names: '+str(set(names)-values.keys()))
    if command and set(values) != set(names): raise ValueError('Unexpected command joint set')
    return finite([values[n] for n in names], len(names))


def rgb_image(msg):
    """Decode full-resolution native RGB; previews are never training inputs."""
    import numpy as np
    from PIL import Image
    encoding = text(msg.encoding)
    data = bytes(msg.data)[:msg.step*msg.height]
    if encoding == 'yuv422_yuy2':
        if msg.width % 2: raise ValueError('Odd YUY2 width')
        p = np.frombuffer(data, dtype=np.uint8).reshape(msg.height, msg.step)
        p = p[:, :msg.width*2].reshape(msg.height, msg.width//2, 4).astype(np.int32)
        y = np.empty((msg.height, msg.width), dtype=np.int32)
        y[:, ::2] = p[:, :, 0]; y[:, 1::2] = p[:, :, 2]
        u = np.repeat(p[:, :, 1]-128, 2, axis=1); v = np.repeat(p[:, :, 3]-128, 2, axis=1)
        c = np.maximum(y-16, 0)
        pixels = np.stack(((298*c+409*v+128)>>8, (298*c-100*u-208*v+128)>>8,
                           (298*c+516*u+128)>>8), axis=-1)
        return np.clip(pixels, 0, 255).astype(np.uint8)
    rawmode = {'rgb8': 'RGB', 'bgr8': 'BGR', 'rgba8': 'RGBA', 'bgra8': 'BGRA', 'mono8': 'L'}[encoding]
    mode = 'L' if encoding == 'mono8' else ('RGBA' if 'a8' in encoding else 'RGB')
    return np.asarray(Image.frombytes(mode, (msg.width, msg.height), data,
                                     'raw', rawmode, msg.step).convert('RGB'))


class Source:
    def __init__(self, episode, stack):
        from rosbags.typesys import Stores, get_typestore, get_types_from_msg
        self.store = get_typestore(Stores.ROS2_HUMBLE)
        definitions = {}
        # Per-board originals take precedence over P6000's possibly different interfaces.
        roots = [episode/'native_interfaces', episode/'interfaces']
        for root in roots:
            for p in sorted(root.rglob('*.msg')):
                package = p.parent.parent.name
                if package in ('std_msgs', 'sensor_msgs', 'geometry_msgs', 'builtin_interfaces', 'action_msgs'):
                    continue
                name = package+'/msg/'+p.stem
                parsed = get_types_from_msg(p.read_text(), name)
                if name in definitions and definitions[name] != parsed[name]:
                    if root.name == 'native_interfaces': raise ValueError('Conflicting native type: '+name)
                    continue
                definitions.update({k:v for k,v in parsed.items() if k not in definitions})
        self.store.register(definitions)
        timings = {}
        for filename in ('receive_timing.jsonl', 'camera_receive_timing.jsonl'):
            path = episode/filename
            if path.exists():
                for line in stack.enter_context(path.open()):
                    row = json.loads(line)
                    if row[0] in REQUIRED:
                        key = (row[0], row[2])  # topic + original bag receive-wall timestamp
                        if key in timings: raise ValueError('Duplicate receive timing identity')
                        timings[key] = (row[3], row[5] if len(row) > 5 else {})
        self.streams = {t: [] for t in REQUIRED}
        self.connections = {}
        for path in sorted([*(episode/'raw').glob('*.db3'), *(episode/'camera_raw').glob('*.db3')]):
            db = stack.enter_context(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True))
            self.connections[str(path)] = db
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]: raise ValueError('Corrupt bag: '+str(path))
            for tid, topic, typ in db.execute('SELECT id,name,type FROM topics'):
                if topic == '/mc/sdk/robot_command' and db.execute('SELECT 1 FROM messages WHERE topic_id=? LIMIT 1', (tid,)).fetchone():
                    raise ValueError('SDK commands found; native command source is ambiguous')
                if topic not in REQUIRED: continue
                for mid, wall in db.execute('SELECT id,timestamp FROM messages WHERE topic_id=? ORDER BY timestamp,id', (tid,)):
                    mono, origin = timings[(topic, wall)]
                    self.streams[topic].append({'timestamp_ns': mono, 'bag_receive_wall_ns': wall,
                        'origin': origin, 'database': str(path), 'message_id': mid, 'type': typ})
        for rows in self.streams.values(): rows.sort(key=lambda r:r['timestamp_ns'])

    def normalize_clocks(self, *, action_anchor=None, clock_basis='publication'):
        """Remove transport batching jitter using immutable acquisition headers.

        A per-producing-host offset estimates mapping into the P6000 clock. This
        does not prove hardware synchronization or estimate camera exposure skew.
        """
        if clock_basis not in ('publication','source_header'):raise ValueError('Unknown clock basis')
        offsets, duplicates, basis_counts = {}, {}, {}
        for topic, rows in self.streams.items():
            previous, retained = None, []
            ordered = sorted(enumerate(rows), key=lambda pair:pair[1]['origin'].get('source_sequence',pair[1]['timestamp_ns']))
            for index, row in ordered:
                msg, _ = self.read(topic, index)
                row.update(header_info(msg))
                publication=int(row['origin'].get('dds_source_timestamp_ns',0))
                stamp=publication if clock_basis=='publication' and publication>0 else row['source_header_ns']
                row['timeline_source_ns']=stamp
                row['timeline_basis']='dds_publication' if clock_basis=='publication' and publication>0 else 'source_header'
                basis_counts[row['timeline_basis']]=basis_counts.get(row['timeline_basis'],0)+1
                if previous is not None and stamp == previous['timeline_source_ns']:
                    if self.raw(row) != self.raw(previous):
                        raise ValueError('Conflicting CDR at one acquisition timestamp: '+topic)
                    duplicates[topic] = duplicates.get(topic,0)+1
                    continue
                if stamp <= 0 or (previous is not None and stamp < previous['timeline_source_ns']):
                    raise ValueError('Missing/duplicate/reversed acquisition header: '+topic)
                previous = row
                host = row['origin'].get('host', 'xjmy-p6000')
                row['clock_host'] = host
                offsets.setdefault(host, []).append(row['timestamp_ns']-stamp)
                retained.append(row)
            self.streams[topic] = retained
        fits = {host:sorted(values)[(len(values)-1)//20] for host,values in offsets.items()}
        if action_anchor is not None:
            anchors = self.streams.get(action_anchor, [])
            if not anchors: raise ValueError('Missing native action anchor: '+action_anchor)
            hosts = {row['clock_host'] for row in anchors}
            if len(hosts) != 1: raise ValueError('Action anchor has multiple producing hosts')
            # Sensor arrival timing must not establish the action clock mapping.
            delta = sorted(row['timestamp_ns']-row['timeline_source_ns'] for row in anchors)
            fits[next(iter(hosts))] = delta[(len(delta)-1)//20]
        for rows in self.streams.values():
            for row in rows:
                row['receive_monotonic_ns'] = row['timestamp_ns']
                row['timestamp_ns'] = row['timeline_source_ns']+fits[row['clock_host']]
            rows.sort(key=lambda row:row['timestamp_ns'])
        return {'method':'per-host p05(P6000 receive_monotonic - selected source clock)',
                'requested_basis':clock_basis,'basis_counts':basis_counts,
                'action_clock_anchor':action_anchor,
                'host_offsets_ns':fits, 'source_headers_mutated':False,
                'identical_cdr_retransmissions_omitted_from_training_only':duplicates,
                'cross_host_exposure_synchronization_verified':False}

    def read(self, topic, index):
        row = self.streams[topic][index]
        return self.store.deserialize_cdr(self.raw(row), row['type']), row

    def raw(self, row):
        raw, = self.connections[row['database']].execute('SELECT data FROM messages WHERE id=?', (row['message_id'],)).fetchone()
        return raw


def export_episode(episode, output, *, allow_validation=False, clock_basis='publication'):
    import numpy as np
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    episode, output = Path(episode).resolve(), Path(output).absolute()
    meta_bytes = (episode/'session.json').read_bytes()
    meta = json.loads(meta_bytes)
    if meta.get('phase') != 'finished' or meta.get('writer_error'): raise ValueError('Recording not finalized successfully')
    if meta.get('validation_only') and not allow_validation: raise ValueError('Validation capture is not training data')
    if not meta.get('demonstration_complete') and not allow_validation: raise ValueError('No confirmed demonstration stop')
    if meta.get('camera_max_hz') != 0 and not allow_validation: raise ValueError('Raw capture was rate limited; expected wrists 30 Hz and head 12 Hz')
    if meta.get('identity', {}).get('model', {}).get('sha256') != MODEL_SHA256: raise ValueError('Model identity mismatch')
    base_profile = validate_profile(meta.get('base_source_profile', {}))
    if not allow_validation and meta.get('base_identity_check',{}).get('verified') is not True:
        raise ValueError('Fresh segment begin/end identity was not verified')
    from .recording.clock_quality import require_clock_quality
    require_clock_quality(meta,allow_validation)
    if output.exists(): raise FileExistsError('Export already exists: '+str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.'+output.name+'-', dir=output.parent))
    try:
        with ExitStack() as stack:
            source = Source(episode, stack)
            clock_report = source.normalize_clocks(action_anchor=ACTION_ANCHOR_TOPIC,clock_basis=clock_basis)
            action_publishers={t:sorted({r['origin'].get('publisher_gid') for r in source.streams[t] if r['origin'].get('publisher_gid')}) for t in (*COMMANDS,*GRIP_CMD,ACTUATORS)}
            ambiguous={t:v for t,v in action_publishers.items() if len(v)>1}
            if not allow_validation and ambiguous:raise ValueError('Multiple action publishers: '+', '.join(ambiguous))
            if not allow_validation and (clock_basis!='publication' or clock_report['basis_counts'].get('source_header',0)):
                raise ValueError('Formal export requires actual DDS publication timestamps for every stream')
            times = {k:[r['timestamp_ns'] for r in v] for k,v in source.streams.items()}
            observed_camera_hz = {name: ((len(times[c['topic']])-1)*1e9 /
                (times[c['topic']][-1]-times[c['topic']][0]) if len(times[c['topic']])>1 else 0.)
                for name,c in CAMERAS.items()}
            limits = {t:50_000_000 for t in COMMANDS}
            limits.update({t:100_000_000 for t in (*GRIP_STATE, *GRIP_CMD)})
            limits[JOINT_STATE] = 70_000_000
            limits.update({ACTUATORS:100_000_000, ODOMETRY:100_000_000})
            limits.update({t:100_000_000 for t in (*IMUS,*FORCES)})
            limits.update({c['topic']:c['max_age_ns'] for c in CAMERAS.values()})
            plan = align_segments(times, limits, action_anchor=ACTION_ANCHOR_TOPIC)
            segments = plan['segments']
            aligned = [row for segment in segments for row in segment]
            features = {'observation.state': {'dtype':'float32', 'shape':(24,), 'names':list(VECTOR_NAMES)},
                        'action': {'dtype':'float32', 'shape':(24,), 'names':list(VECTOR_NAMES)},
                        'observation.joint_position':{'dtype':'float32','shape':(22,), 'names':list(STATE_JOINTS)},
                        'observation.base_pose':{'dtype':'float32','shape':(7,), 'names':['x','y','z','qx','qy','qz','qw']},
                        'observation.base_twist':{'dtype':'float32','shape':(6,), 'names':['vx','vy','vz','wx','wy','wz']},
                        'observation.joint_velocity':{'dtype':'float32','shape':(22,), 'names':list(STATE_JOINTS)},
                        'observation.joint_effort':{'dtype':'float32','shape':(22,), 'names':list(STATE_JOINTS)}}
            for topic in (*IMUS,*FORCES):
                names = (['qx','qy','qz','qw','wx','wy','wz','ax','ay','az'] if topic in IMUS
                         else ['fx','fy','fz','tx','ty','tz'])
                features[sensor_feature(topic)]={'dtype':'float32','shape':(len(names),),'names':names}
            for name, camera in CAMERAS.items():
                msg, _ = source.read(camera['topic'], aligned[0]['indices'][camera['topic']])
                features['observation.images.'+name] = {'dtype':'video', 'shape':rgb_image(msg).shape,
                                                       'names':['height','width','channels']}
            dataset = LeRobotDataset.create(repo_id='local/cruzr_s2', root=staging/'lerobot_v3',
                fps=TRAINING_FPS, robot_type='cruzr_s2', features=features, use_videos=True,
                image_writer_threads=2, video_backend='pyav', vcodec='h264', encoder_threads=1)
            try:
                with (staging/'alignment.jsonl').open('w') as index_file:
                    for segment_index, segment in enumerate(segments):
                        for frame_index, row in enumerate(segment):
                            state_msg, _ = source.read(JOINT_STATE, row['indices'][JOINT_STATE])
                            joint_position = positions(state_msg, STATE_JOINTS)
                            state = positions(state_msg, ACTION_JOINTS)
                            action = {}
                            evidence = {}
                            for topic, names in COMMANDS.items():
                                msg, _ = source.read(topic, row['indices'][topic])
                                action.update(zip(names, positions(msg, names, command=True)))
                            for topic in GRIP_STATE:
                                msg, _ = source.read(topic, row['indices'][topic]); state += finite([msg.pos], 1)
                            target = [action[n] for n in ACTION_JOINTS]
                            for topic in GRIP_CMD:
                                msg, _ = source.read(topic, row['indices'][topic])
                                if any(getattr(msg, flag) for flag in ('init','stop','reset','homing')) or msg.mode != 0:
                                    raise ValueError('Gripper command is not an ordinary position command')
                                target += finite([msg.pos], 1)
                            motor_msg,_ = source.read(ACTUATORS,row['indices'][ACTUATORS])
                            target += wheel_commands(motor_msg,base_profile)
                            state += wheel_feedback(motor_msg,base_profile)
                            odom_msg,_ = source.read(ODOMETRY,row['indices'][ODOMETRY])
                            pose,twist = odometry_vectors(odom_msg)
                            joint_indices = {text(name):i for i,name in enumerate(state_msg.name)}
                            velocity = finite([state_msg.velocity[joint_indices[n]] for n in STATE_JOINTS],22)
                            effort = finite([state_msg.effort[joint_indices[n]] for n in STATE_JOINTS],22)
                            frame = {'observation.state':np.asarray(state,dtype=np.float32),
                                     'action':np.asarray(target,dtype=np.float32),
                                     'observation.joint_position':np.asarray(joint_position,dtype=np.float32),
                                     'observation.base_pose':np.asarray(pose,dtype=np.float32),
                                     'observation.base_twist':np.asarray(twist,dtype=np.float32),
                                     'observation.joint_velocity':np.asarray(velocity,dtype=np.float32),
                                     'observation.joint_effort':np.asarray(effort,dtype=np.float32),
                                     'task':str(meta.get('task','pico_demo'))}
                            for topic in (*IMUS,*FORCES):
                                sensor_msg,_ = source.read(topic,row['indices'][topic])
                                frame[sensor_feature(topic)]=np.asarray(sensor_vector(topic,sensor_msg),dtype=np.float32)
                            if not all(np.isfinite(v).all() for k,v in frame.items() if k!='task'):
                                raise ValueError('Nonfinite float32 training vector')
                            for name, camera in CAMERAS.items():
                                topic = camera['topic']; msg, item = source.read(topic, row['indices'][topic])
                                frame['observation.images.'+name] = rgb_image(msg)
                                evidence[topic] = {**item, **header_info(msg), 'age_ns':row['ages_ns'][topic]}
                            for topic in REQUIRED - {c['topic'] for c in CAMERAS.values()}:
                                msg, item = source.read(topic, row['indices'][topic])
                                evidence[topic] = {**item, **header_info(msg), 'age_ns':row['ages_ns'][topic]}
                                if topic==ODOMETRY:evidence[topic]['source_child_frame_id']=text(msg.child_frame_id)
                            dataset.add_frame(frame)
                            index_file.write(json.dumps({'target_normalized_monotonic_ns':row['timestamp_ns'],
                                'action_reference_normalized_ns':row['action_timestamp_ns'],
                                'action_tick_lag_ns':row['action_tick_lag_ns'],
                                'action_anchor_topic':ACTION_ANCHOR_TOPIC,
                                'source_segment':segment_index, 'frame_index':frame_index, 'sources':evidence}, allow_nan=False)+'\n')
                        dataset.save_episode()
            finally:
                dataset.finalize()
            # Re-open through the official reader, and decode first/last camera frames.
            verified = LeRobotDataset('local/cruzr_s2', root=staging/'lerobot_v3', video_backend='pyav')
            if len(verified) != len(aligned) or verified.fps != TRAINING_FPS: raise ValueError('LeRobot round-trip mismatch')
            boundaries, offset = [], 0
            for segment in segments:
                boundaries.extend((offset, offset+len(segment)-1)); offset += len(segment)
            for i in boundaries:
                item = verified[i]
                if tuple(item['observation.state'].shape) != (24,) or tuple(item['action'].shape) != (24,):
                    raise ValueError('Feature shape mismatch')
                for name in CAMERAS:
                    if item['observation.images.'+name].numel() == 0: raise ValueError('Missing decoded training image')
            report = {'contract':capture_contract(), 'source_episode':str(episode),
                'source_capture_contract_schema':meta.get('capture_training_contract',{}).get('schema'),
                'state_layout_conversion':'recomputed from original CDR by name; no old derived state vectors reused',
                'source_session_sha256':hashlib.sha256(meta_bytes).hexdigest(), 'frames':len(aligned),
                'clock_quality':meta.get('clock_quality',{}),
                'validation_only':bool(meta.get('validation_only')), 'training_ready':not allow_validation,
                'source_camera_max_hz':meta.get('camera_max_hz'), 'raw_files_modified':False,
                'source_counts':{t:len(r) for t,r in source.streams.items()},
                'observed_camera_source_header_hz':observed_camera_hz,
                'clock_alignment':clock_report,
                'timing_diagnostics':summarize_timing(source.streams,limits,plan['excluded']),
                'action_publishers':action_publishers,'ambiguous_action_publishers':ambiguous,
                'quality_summary':{'candidate_ticks':sum(len(s) for s in plan['segments'])+len(plan['excluded']),
                    'accepted_ticks':len(aligned),'excluded_ticks':len(plan['excluded'])},
                'action_timeline':{'anchor_topic':ACTION_ANCHOR_TOPIC,
                    'origin_normalized_ns':plan['timeline_origin_ns'], 'fps':TRAINING_FPS,
                    'all_sources_reference':'selected actual native action timestamp'},
                'segments':[{'episode_index':i,'frames':len(segment), 'source_interval_ns':[segment[0]['timestamp_ns'],segment[-1]['timestamp_ns']]} for i,segment in enumerate(segments)],
                'excluded_grid_points':plan['excluded'], 'minimum_segment_frames':plan['minimum_frames'],
                'source_continuity_complete':not plan['excluded'],
                'base_source_profile':base_profile,
                'full_body_action_coverage_complete':True,
                'base_action_semantics':'reported native actuator-interface wheel command velocity; not measured motion, joystick intent or proof of motor execution',
                'odometry_frames':'original header.frame_id pose and child_frame_id twist; preserved in alignment.jsonl',
                'auxiliary_sensor_frames':'original IMU and FT headers preserved; no sixforce relabel, rotation or gravity compensation',
                'source_rate_acceptance':all(observed_camera_hz[k]>=.8*c['source_hz'] for k,c in CAMERAS.items()),
                'verified_official_reader':True, 'hardware_exposure_sync_claimed':False}
            report['upper_body_training_ready'] = report['training_ready'] and report['source_rate_acceptance']
            report['full_body_action_ready'] = report['upper_body_training_ready']
            report['training_ready'] = report['full_body_action_ready']
            report['full_body_blockers'] = [] if report['training_ready'] else ['validation capture or source camera rate not accepted for training']
            report['live_replay_accepted'] = False
            if (episode/'session.json').read_bytes() != meta_bytes: raise ValueError('Source changed during export')
            atomic_json(staging/'export_manifest.json', report)
        if output.exists(): raise FileExistsError(str(output))
        os.rename(staging, output)
        return {**report, 'output':str(output)}
    finally:
        if staging.exists(): shutil.rmtree(staging)


def main():
    from .dataset_runtime import verify_runtime
    runtime_identity=verify_runtime()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('episode', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--allow-validation', action='store_true')
    parser.add_argument('--clock-basis',choices=['publication','source_header'],default='publication',help='Header mode is for explicit validation comparisons only')
    args = parser.parse_args()
    output = args.output or args.episode/'derived'/'training_10hz_v5'
    status = args.episode/'lerobot_export_v5.json'
    atomic_json(status, {'state':'queued', 'fps':TRAINING_FPS, 'output':str(output)})
    try:
        os.nice(10)
        # One CPU/disk export at a time, independent of realtime control and capture.
        with (args.episode.parent/'.lerobot-export.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            atomic_json(status, {'state':'running', 'fps':TRAINING_FPS, 'output':str(output)})
            result = export_episode(args.episode, output, allow_validation=args.allow_validation,clock_basis=args.clock_basis)
        atomic_json(status, {'state':'finished', **result,'dataset_runtime':runtime_identity})
        print(json.dumps(result, ensure_ascii=False)); return 0
    except Exception as error:
        atomic_json(status, {'state':'failed', 'fps':TRAINING_FPS, 'error':str(error)})
        raise


if __name__ == '__main__': raise SystemExit(main())
