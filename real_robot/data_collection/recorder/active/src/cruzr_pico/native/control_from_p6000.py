"""Native-only desktop gateway. Never requests SDK mode or starts a command publisher."""
import argparse
import json
import shlex
import subprocess
from pathlib import Path
from input_lease import confirm, read_lease, revoke


def main():
    p = argparse.ArgumentParser()
    p.add_argument('operation', choices=['start', 'stop', 'status', 'enable', 'heartbeat'])
    p.add_argument('--session')
    a = p.parse_args()
    if a.operation == 'stop':
        revoke(a.session)
    if a.operation in ('heartbeat', 'enable'):
        lease = read_lease()
        if not lease or lease['session'] != a.session:
            raise RuntimeError('Native input permission expired; restart through the desktop')
    args = ['python3', '/home/walker/cruzr_native_manipulation/native_session.py', a.operation]
    if a.session:
        args += ['--session', a.session]
    result = subprocess.run(['ssh', '-n', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3',
                             'walker@192.168.11.2', shlex.join(args)],
                            capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-1200:])
    reply = json.loads(result.stdout.strip().splitlines()[-1])
    confirm(reply, a.operation, a.session)
    print(json.dumps(reply))


if __name__ == '__main__':
    main()
