"""Retire known OpenPI SDK execution functions; preserve offline calculations and vendor files.

Default checks only. --apply inserts an immediate failure before ROS/SSH side effects.
The explicit roots are project deployment copies, never /opt vendor installations.
"""
import argparse
import ast
import hashlib
import json
import time
from pathlib import Path

TARGETS = {'ros_joint_action0_stream.py': 'execute', 'ros_joint_initial_pose.py': 'execute',
           'ros_joint_chunk_commissioning.py': 'execute', 'robot_sdk_mode.py': 'switch_mode'}
MARKER = 'LEGACY_SDK_EXECUTION_RETIRED'
MESSAGE = (MARKER+': use /home/ubuntu/miaoyi/cruzr_native_manipulation/native_execute.py; '
           'no SDK controller switch, publisher, automatic pose preparation or fallback')


def retire(source, function):
    tree = ast.parse(source)
    matches = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function]
    if len(matches) != 1:
        raise ValueError('Expected one reviewed legacy execution function: '+function)
    node = matches[0]
    first = node.body[0]
    if isinstance(first, ast.Raise) and MARKER in ast.get_source_segment(source, first):
        return source
    lines = source.splitlines(keepends=True)
    # Insert before the old body, including any imports or external state reads.
    index = first.lineno-1
    indentation = ' '*first.col_offset
    lines.insert(index, indentation+'raise RuntimeError('+repr(MESSAGE)+')\n')
    result = ''.join(lines)
    ast.parse(result)
    return result


def candidates():
    for package in ('openpi', 'openpi_inference_20261017'):
        root = Path('/home/ubuntu/xyw')/package/'examples/cruzr_s2/real_robot_deployment/src'
        for filename, function in TARGETS.items():
            path = root/filename
            if path.is_file():
                yield path, function
    for filename, function in TARGETS.items():
        for alias in (filename, 'codex_'+filename.removeprefix('ros_')):
            path = Path('/tmp')/alias
            if path.is_file():
                yield path, function


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--apply', action='store_true')
    a = p.parse_args()
    results = []
    for path, function in candidates():
        original = path.read_text()
        changed = retire(original, function)
        backup = None
        if a.apply and changed != original:
            backup = path.with_name(path.name+'.before_native_'+str(time.time_ns()))
            backup.write_bytes(path.read_bytes())
            pending = path.with_name(path.name+'.pending')
            pending.write_text(changed)
            pending.chmod(path.stat().st_mode & 0o777)
            pending.replace(path)
        results.append({'path': str(path), 'function': function, 'needs_change': changed != original,
                        'retired': changed == original or a.apply, 'backup': str(backup) if backup else None,
                        'before_sha256': hashlib.sha256(original.encode()).hexdigest(),
                        'after_sha256': hashlib.sha256(changed.encode()).hexdigest()})
    print(json.dumps({'applied': a.apply, 'entries': results, 'robot_connections': 0,
                      'controller_switches': 0, 'joint_commands_sent': 0}))


if __name__ == '__main__':
    main()
