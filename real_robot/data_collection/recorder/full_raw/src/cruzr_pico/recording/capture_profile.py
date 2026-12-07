"""Native whole-body raw capture; policy action coverage is declared separately."""
CAMERAS = ('stereo', 'wrist_left', 'wrist_right')
EXTRA_CAMERA_TYPES = {
    '/sensor/camera/fisheye_left/image/raw': 'Image6m',
    '/sensor/camera/fisheye_right/image/raw': 'Image6m',
    '/sensor/camera/stereo_left/image/raw': 'Image6m',
    '/sensor/camera/stereo_right/image/raw': 'Image6m',
    '/sensor/camera/stereo_left/ori_rect_color/raw': 'Image9m',
    '/sensor/camera/chassis_front_rgbd/color/raw': 'Image1m',
    '/sensor/camera/chassis_front_rgbd/depth/raw': 'Image1m',
}
IMAGE_TOPICS = [f'/sensor/camera/{camera}/{kind}/raw' for camera in CAMERAS for kind in ('color', 'depth')]
IMAGE_TYPES = {topic:'shm_msgs/msg/'+('Image2m' if '/stereo/' in topic else 'Image1m') for topic in IMAGE_TOPICS}
IMAGE_TYPES.update({topic:'shm_msgs/msg/'+kind for topic,kind in EXTRA_CAMERA_TYPES.items()})
CAMERA_INFO_TOPICS = tuple(topic.removesuffix('/raw')+'/info' for topic in IMAGE_TYPES
                           if '/ori_rect_color/' not in topic)
COMMAND_TOPICS = {f'/mc/{group}/joint_command': 'mc_task_msgs/msg/RobotCommand'
                  for group in ('left_arm', 'right_arm', 'head', 'waist', 'lifter')}
COMMAND_TOPICS.update({f'/ecat/{side}_grip/{kind}': 'ecat_task_msgs/msg/'+typ
                      for side in ('left', 'right') for kind, typ in [('cmd', 'GripCmd'), ('state', 'GripStatus')]})
# Types verified read-only on the robot, 2026-11-13. Record all incoming sources;
# multiple cmd_vel publishers are not proof of a single valid base action label.
FULL_BODY_RAW_TOPICS = {
    '/mc/cmd_vel': 'geometry_msgs/msg/TwistStamped',
    '/mc/chassis_cmd': 'mc_task_msgs/msg/ChassisCmd',
    '/mc/odom': 'nav_msgs/msg/Odometry',
    '/mc/joint_states': 'sensor_msgs/msg/JointState',
    '/mc/actuator_state': 'mc_state_msgs/msg/ActuatorState',
    '/sensor/imu/x86': 'sensor_msgs/msg/Imu',
    '/sensor/imu/orin': 'sensor_msgs/msg/Imu',
    '/mc/ft_states/L_hand_ft': 'geometry_msgs/msg/WrenchStamped',
    '/mc/ft_states/R_hand_ft': 'geometry_msgs/msg/WrenchStamped',
    '/ecat/chassis/bumper_strip': 'std_msgs/msg/UInt8MultiArray',
    '/ecat/chassis/embrace_status': 'std_msgs/msg/UInt8MultiArray',
    '/emb/battery_state': 'emb_task_msgs/msg/BatteryState',
    '/emb/battery_warning': 'emb_task_msgs/msg/BatteryWarning',
}
PICO_RAW_TOPICS = ('/pico_vr/tele_data','/pico_vr/pose_data','/pico_vr/joy_data','/pico_vr/hand_data',
                   '/quest_vr/tele_data','/quest_vr/joy_data')
EXPECTED = [*COMMAND_TOPICS, '/mc/whole_joint_states','/mc/joint_states','/mc/actuator_state','/mc/odom',
            '/mc/ft_states/L_hand_ft','/mc/ft_states/R_hand_ft','/sensor/imu/x86','/sensor/imu/orin',
            '/emb/battery_state','/tf','/tf_static', *PICO_RAW_TOPICS[:3],
            *IMAGE_TYPES,*CAMERA_INFO_TOPICS]
TELEOP_ENABLE = '/mc/teleoperation/enable'
FACTORY_WEB_COMM = '/mc/teleoperation/web_comm'
TELEOP_STATE_TOPICS = {TELEOP_ENABLE: 'std_msgs/msg/Bool', FACTORY_WEB_COMM: 'std_msgs/msg/String'}

STATE_TOPICS = {FACTORY_WEB_COMM,'/mc/whole_joint_states','/mc/joint_states','/mc/actuator_state',
                TELEOP_ENABLE,'/mc/teleoperation/mode_status','/mc/sdk/robot_command',
                '/mc/odom','/mc/cmd_vel','/mc/chassis_cmd','/mc/manipulation/payload_state',
                '/mc/manipulation/action/_action/status','/mc/action/outline_sdk_play/_action/status',
                '/mc/ft_states/L_hand_ft','/mc/ft_states/R_hand_ft', '/tf_static'}
STATE_TOPICS.update(FULL_BODY_RAW_TOPICS)
STATE_TOPICS.update({
    '/tf','/mc/head/joint_states','/mc/estimated_whole_joint_states','/mc/identified_torque_observer/joint_torque_states',
    '/mc/teleoperation/debug','/mc/sdk/robot_state','/mc/system_state','/mc/manipulation/service_feedback',
    '/mc/action/outline_sdk_play/_action/feedback','/ecat/left_grip/cmd/stream','/ecat/right_grip/cmd/stream',
    '/ecat/servo/temperature','/emb/chrg_input_status','/emb/estop_key_state','/emb/servo_estop_key_state',
})
RAW_INPUT_NAMESPACES = ('/pico_vr/','/quest_vr/')


def capture_data_check(profile,mode,topics,catalog,drops):
    required={topic for topic in EXPECTED if not topic.startswith('/sensor/camera/') or camera_selected(topic,profile)}
    if mode=='factory':
        required.add(FACTORY_WEB_COMM)
    if mode=='project':
        required.add('/cruzr/capture/raw_pico_input')
    optional=(set(PICO_RAW_TOPICS) | STATE_TOPICS | set(catalog)) - required
    def count(name):
        value=topics.get(name,{})
        return value.get('count',0) if isinstance(value,dict) else 0
    def state(name):
        if drops.get(name,0):
            return 'dropped'
        if count(name):
            return 'present'
        return 'no_sample' if name in catalog else 'not_discovered'
    return {'schema':'cruzr_raw_capture_coverage_v1',
            'required':{name:{'state':state(name),'count':count(name)} for name in sorted(required)},
            'optional':{name:{'state':state(name),'count':count(name)} for name in sorted(optional)
                        if not name.startswith('/sensor/camera/') or camera_selected(name,profile)}}


def camera_selected(topic, profile):
    if profile == 'all': return topic in IMAGE_TYPES or topic in CAMERA_INFO_TOPICS or topic.endswith(('/sn','/firmware_version'))
    if not any(topic.startswith('/sensor/camera/'+c+'/') for c in CAMERAS): return False
    endings = ('/color/raw', '/color/info', '/sn', '/firmware_version')
    if profile == 'three-rgbd': endings += ('/depth/raw', '/depth/info')
    return topic.endswith(endings)


MAPPER_SHA256 = '73a0c6e45ebf5eb45e166d2d2d34696de7bb6b41065022842433a2d66d78ebf6'
PICO_CONFIG_SHA256 = 'bb34f54b94c229fb82832cd4ec0c20bb2d469affaf68197f276c6d090c32a0fa'


def verify_live_pico():
    """Read the exact approved mapper profile from one container instance."""
    import shlex
    import subprocess

    container = 'walker-motion.manipulation_robot_app-1'
    root = '/opt/walker/manipulation_meta_tasks'
    files = (
        f'{root}/lib/libmeta_teleoperation.so',
        f'{root}/share/manipulation_meta_tasks/config/meta_teleoperation/cruzr_gripper_pico_tele.yaml',
    )
    inspect = shlex.join(['docker', 'inspect', '--type', 'container', '--format', '{{.Id}}', container])
    commands = [f'container_id=$({inspect})']
    commands.extend(f'docker cp -L "${{container_id}}":{shlex.quote(path)} - | tar -xO | sha256sum'
                    for path in files)
    command = shlex.join(['bash', '-o', 'pipefail', '-c', ' && '.join(commands)])
    try:
        result = subprocess.run(['ssh', '-n', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3',
                                 'walker@192.168.11.2', command], text=True, capture_output=True, timeout=10)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('Reading installed PICO mapper and config timed out') from error
    if result.returncode == 255:
        raise RuntimeError('Motion SSH connection failed while reading installed PICO files')
    if result.returncode:
        raise RuntimeError('Installed PICO mapper or config could not be read')
    actual = [line.split() for line in result.stdout.splitlines()]
    if not actual or actual[0] != [MAPPER_SHA256, '-']:
        raise RuntimeError('PICO mapper identity differs from the audited version')
    if actual != [[MAPPER_SHA256, '-'], [PICO_CONFIG_SHA256, '-']]:
        raise RuntimeError('Installed PICO YAML differs from the approved ready profile')
    return {'mapper_verified': True, 'mapper_sha256': MAPPER_SHA256,
            'config_sha256': PICO_CONFIG_SHA256, 'installed_new_mode': True,
            'runtime_mode_verified': False, 'right_b_policy': 'qualified_factory_and_project_source'}
