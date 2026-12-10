"""CRUZR capture contract; independent of G1 rates, vector layout and IK."""
from bisect import bisect_right
from .base_data import BASE_ACTION_NAMES

MODEL_SHA256 = '06083544f182b9336ad6f40040a5a79955c19897cb0b78d9f597888dce0c2fa0'
TRAINING_FPS = 10
STEP_NS = 100_000_000
# Existing CRUZR joint_action_schema_v1 uses this native command header for 22D action.
ACTION_ANCHOR_TOPIC = '/mc/waist/joint_command'
CAMERAS = {
    'left_wrist': {'topic': '/sensor/camera/wrist_left/color/raw', 'source_hz': 30, 'max_age_ns': 100_000_000},
    'right_wrist': {'topic': '/sensor/camera/wrist_right/color/raw', 'source_hz': 30, 'max_age_ns': 100_000_000},
    'head': {'topic': '/sensor/camera/stereo/color/raw', 'source_hz': 12, 'max_age_ns': 160_000_000},
}
ARMS = tuple(f'{s}_{n}_joint' for s in ('L', 'R') for n in
             ('shoulder_pitch', 'shoulder_roll', 'shoulder_yaw', 'elbow_roll', 'elbow_yaw', 'wrist_pitch', 'wrist_roll'))
BODY = ('head_pitch_joint', 'head_yaw_joint', 'lifter_pitch_1_joint',
        'lifter_pitch_2_joint', 'lifter_pitch_3_joint', 'waist_yaw_joint')
STATE_JOINTS = ARMS + ('driving_wheel_left_joint', 'driving_wheel_right_joint') + BODY
ACTION_JOINTS = ARMS + BODY
GRIPPERS = ('left_gripper', 'right_gripper')
VECTOR_NAMES = ACTION_JOINTS + GRIPPERS + BASE_ACTION_NAMES
VECTOR_UNITS = ('rad',)*20 + ('m',)*2 + ('rad/s',)*2


def capture_contract():
    return {'schema': 'cruzr_capture_training_v5_matched_vectors', 'robot': 'cruzr_s2',
            'model_sha256': MODEL_SHA256, 'controller': 'manipulation_controller',
            'raw': {'format': 'rosbag2_sqlite3_cdr', 'camera_max_hz': 0,
                    'scope':'whole-body joints, grippers, base commands/odometry, IMU, wrist forces and actuator telemetry; availability audited per episode',
                    'camera_rates_are_expected_not_measured': True,
                    'cameras': CAMERAS, 'source_headers_mutated': False},
            'training': {'format': 'lerobot_v3', 'fps': TRAINING_FPS,
                         'state_names': list(VECTOR_NAMES),
                         'action_names': list(VECTOR_NAMES),
                         'action_units':list(VECTOR_UNITS),
                         'state_units':list(VECTOR_UNITS),
                         'state_value_source':'measured joint/gripper positions and native actuator velocity through recorded SimpleTransmission',
                         'state_action_layout_identical':True,
                         'action_scope':'upper_body_positions_gripper_positions_and_wheel_command_velocities',
                         'base_action_source':'/mc/actuator_state.act_item[].cmd_vel through recorded factory SimpleTransmission',
                         'base_action_unit':'joint rad/s; different from joint/gripper positions',
                         'base_command_intent_topic':'/mc/cmd_vel retained raw; NOT substituted for actuator-interface command feedback',
                         'required_base_profile':'cruzr_native_base_data_v1; matching native running controller and transmission',
                         'rich_observations':['base_pose','base_twist','joint_velocity','joint_effort','imu_raw.x86','imu_raw.orin','wrist_wrench_raw.left','wrist_wrench_raw.right'],
                         'excluded_action_groups':[],
                         'observation_state_scope':'20 measured upper-body joint positions, two measured gripper positions, two measured wheel velocities; wheel angles retained in observation.joint_position',
                         'joint_unit': 'rad', 'gripper_unit': 'm',
                         'clock': 'actual DDS publication time mapped to P6000 monotonic; original message/device headers retained separately',
                         'alignment': 'causal latest; split at stale/missing samples; never join across gaps',
                         'timeline_anchor': ACTION_ANCHOR_TOPIC,
                         'timeline_origin': 'first actual native action publication; independent of sensor coverage',
                         'sample_reference': 'actual anchor action selected at each 10 Hz tick; all sources align to that action',
                         'exposure_synchronization_verified': False}}


def _grid(streams, limits, *, action_anchor=None):
    if set(streams) != set(limits) or not streams:
        raise ValueError('Streams and age limits must match')
    for name, times in streams.items():
        if not times or any(isinstance(t, bool) or not isinstance(t, int) or t <= 0 for t in times):
            raise ValueError('Missing integer receive-monotonic timestamps: '+name)
        if any(b <= a for a, b in zip(times, times[1:])):
            raise ValueError('Duplicate or reversed receive timestamps: '+name)
        if limits[name] <= 0: raise ValueError('Invalid maximum age: '+name)
    if action_anchor is not None and action_anchor not in streams:
        raise ValueError('Missing action timeline anchor: '+action_anchor)
    start = streams[action_anchor][0] if action_anchor is not None else max(t[0] for t in streams.values())
    end = streams[action_anchor][-1] if action_anchor is not None else min(t[-1] for t in streams.values())
    rows, bad = [], []
    for stamp in range(start, end+1, STEP_NS):
        reference = (streams[action_anchor][bisect_right(streams[action_anchor],stamp)-1]
                     if action_anchor is not None else stamp)
        indices = {k: bisect_right(t, reference)-1 for k, t in streams.items()}
        ages = {k: reference-streams[k][i] if i >= 0 else None for k, i in indices.items()}
        stale = [k for k in streams if ages[k] is None or ages[k] > limits[k]]
        if action_anchor is not None and stamp-reference > limits[action_anchor] and action_anchor not in stale:
            stale.append(action_anchor)
        rows.append({'timestamp_ns': stamp, 'action_timestamp_ns':reference,
                     'action_tick_lag_ns':stamp-reference, 'indices': indices, 'ages_ns': ages})
        bad.append(stale)
    return rows, bad


def align_streams(streams, limits, *, action_anchor=None):
    """Strict single-episode mode: trim boundaries; reject any interior gap."""
    rows, bad = _grid(streams, limits, action_anchor=action_anchor)
    good = [i for i, value in enumerate(bad) if not value]
    if len(good) < 2: raise ValueError('No sufficient common 10 Hz interval')
    first, last = good[0], good[-1]
    for i in range(first, last+1):
        if bad[i]: raise ValueError(f'Interior data gap at {rows[i]["timestamp_ns"]}: '+', '.join(bad[i]))
    return rows[first:last+1]


def align_segments(streams, limits, *, minimum_frames=10, action_anchor=None):
    """G1-style split: each exported episode has a continuous real 10 Hz grid.

    Missing instants and short runs are audited separately, never bridged by
    interpolation, nearest future images, zero filling or a shorter time axis.
    """
    if minimum_frames < 2: raise ValueError('A segment needs at least two frames')
    rows, bad = _grid(streams, limits, action_anchor=action_anchor)
    segments, excluded, run = [], [], []
    def finish():
        if len(run) >= minimum_frames: segments.append(list(run))
        else:
            excluded.extend({'timestamp_ns':r['timestamp_ns'], 'reason':'short_contiguous_run'} for r in run)
        run.clear()
    for row, stale in zip(rows, bad):
        if stale:
            finish()
            excluded.append({'timestamp_ns':row['timestamp_ns'], 'reason':'stale_source', 'topics':stale})
        else: run.append(row)
    finish()
    if not segments: raise ValueError('No continuous 10 Hz segment meets the minimum duration')
    return {'segments':segments, 'excluded':excluded, 'minimum_frames':minimum_frames,
            'action_anchor':action_anchor, 'timeline_origin_ns':rows[0]['timestamp_ns'],
            'common_interval_ns':[rows[0]['timestamp_ns'],rows[-1]['timestamp_ns']]}
