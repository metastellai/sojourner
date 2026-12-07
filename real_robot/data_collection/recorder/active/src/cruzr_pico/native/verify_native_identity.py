#!/usr/bin/env python3
"""Check native execution libraries/mapping without depending on the retired SDK project."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/walker/cruzr_native_manipulation')
MODEL = '06083544f182b9336ad6f40040a5a79955c19897cb0b78d9f597888dce0c2fa0'
REQUIRED = frozenset({
    '/opt/walker/manipulation_controller/lib/libmanipulation_controller.so',
    '/opt/walker/manipulation_outline_sdk/lib/libplayer_lib.so',
    '/opt/walker/manipulation_outline_sdk/lib/librobot_motion_sdk.so',
    '/opt/walker/manipulation_outline_sdk/lib/librobot_kinematics_sdk.so',
    '/opt/walker/manipulation_kinematics/lib/libs2_arm_kinematics.so',
    '/opt/walker/manipulation_kinematics/lib/libkinematics_factory.so',
    '/opt/walker/config_mc_cruzr_s2_v1_gripper/share/config_mc_cruzr_s2_v1_gripper/config/ecat_hardware/transmissions.yaml',
    '/opt/walker/manipulation_controller/share/manipulation_controller/plugin.toml',
})


def expected_files(identity):
    if (identity.get('schema') != 'cruzr_native_execution_identity_v1'
            or identity.get('controller') != 'manipulation_controller'
            or identity.get('model_sha256') != MODEL):
        raise RuntimeError('Native identity model/controller/schema mismatch')
    files = identity.get('files', {})
    if set(files) != REQUIRED:
        raise RuntimeError('Native identity must cover exactly the reviewed native libraries and mapping')
    if any(not isinstance(h, str) or len(h) != 64 or any(c not in '0123456789abcdef' for c in h)
           for h in files.values()):
        raise RuntimeError('Invalid native fingerprint')
    return files


def compare(expected, output):
    actual = {}
    for line in output.splitlines():
        digest, name = line.split(None, 1)
        name = name.strip()
        if name in actual:
            raise RuntimeError('Duplicate native fingerprint output')
        actual[name] = digest
    if actual != expected:
        raise RuntimeError('Native libraries or joint mapping changed; do not start input')


def main():
    release = json.loads((ROOT/'manifest.json').read_text())
    manifest = release['files']
    for name, mode in release.get('file_modes', {}).items():
        if (ROOT/name).stat().st_mode & 0o777 != int(mode,8):
            raise RuntimeError('Native startup file permissions changed: '+name)
    for name in ('verify_native_identity.py', 'native_identity.json', 'native_monitor.py',
                 'cruzr_native_controller_policy.py'):
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != manifest[name]:
            raise RuntimeError('Native identity verifier source changed: '+name)
    expected = expected_files(json.loads((ROOT/'native_identity.json').read_text()))
    r = subprocess.run(['docker', 'exec', 'walker-motion.hw-1', 'sha256sum', *expected],
                       capture_output=True, text=True, timeout=8, check=True)
    compare(expected, r.stdout)
    print(json.dumps({'native_identity_verified': True, 'files': len(expected),
                      'retired_sdk_project_required': False, 'sdk_controller_library_required_by_this_check': False,
                      'controller_switches': 0, 'joint_commands_sent': 0}))


if __name__ == '__main__':
    main()
