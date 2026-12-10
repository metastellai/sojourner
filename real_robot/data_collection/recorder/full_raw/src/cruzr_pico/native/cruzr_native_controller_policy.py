"""Native upper-body ownership is checked by plugin type and command resources, not aliases."""
PARTS = ('shoulder_pitch', 'shoulder_roll', 'shoulder_yaw', 'elbow_roll',
         'elbow_yaw', 'wrist_pitch', 'wrist_roll')
EXPECTED_JOINTS = frozenset(
    [f'{side}_{part}_joint' for side in ('L', 'R') for part in PARTS] +
    ['head_pitch_joint', 'head_yaw_joint', 'waist_yaw_joint',
     'lifter_pitch_1_joint', 'lifter_pitch_2_joint', 'lifter_pitch_3_joint'])

NATIVE_CLASS = 'manipulation_controller::ManipulationController'
SDK_CLASS_NAMES = frozenset({'StandardSdkController', 'WalkerS1SdkController'})
SDK_ALIASES = frozenset({'sdk_controller', 'vla_sdk_controller'})
INACTIVE = frozenset({'stopped', 'initialized'})


def command_resources(row):
    resources = set()
    for group in row.get('claimed_resources', []):
        interface = group.get('hardware_interface', '')
        if interface.endswith('JointInterface') and not interface.endswith('JointStateInterface'):
            resources.update(group.get('resources', []))
    return resources


def inspect_controllers(rows):
    errors, states, types, sdk = [], {}, {}, {}
    if not isinstance(rows, list) or not rows:
        rows = []
        errors.append('controller list missing')
    for row in rows:
        name, state, kind = row.get('name'), row.get('state'), row.get('type')
        if not all(isinstance(v, str) and v for v in [name, state, kind]) or name in states:
            errors.append('incomplete or duplicate controller identity')
            continue
        states[name], types[name] = state, kind
        if kind.rsplit('::', 1)[-1] in SDK_CLASS_NAMES or name in SDK_ALIASES:
            sdk[name] = {'type': kind, 'state': state}
            if state not in INACTIVE:
                errors.append('retired SDK plugin is not inactive: '+name)
    native = next((r for r in rows if r.get('name') == 'manipulation_controller'), {})
    expected = EXPECTED_JOINTS
    if (native.get('type') != NATIVE_CLASS or native.get('state') != 'running'
            or command_resources(native) != expected):
        errors.append('native plugin type/state/upper-body resources mismatch')
    for row in rows:
        if row.get('name') != 'manipulation_controller' and row.get('state') not in INACTIVE:
            overlap = command_resources(row) & expected
            if overlap:
                errors.append('another noninactive controller claims native joints: '+row.get('name', '?'))
    return {'verified': not errors, 'controllers': states, 'controller_types': types,
            'standard_sdk_instances': sdk, 'controller_policy_errors': errors}
