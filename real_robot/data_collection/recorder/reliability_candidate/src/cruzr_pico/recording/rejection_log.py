"""Snapshot Linux flock owners without opening, acquiring, or changing a lock."""
import json
import os
from pathlib import Path
import time


def lock_owners(root, proc=Path('/proc')):
    names = ('.activity.lock', '.recorder.lock')
    result = {name: {'state': 'missing', 'owners': []} for name in names}
    identities = {}
    for name in names:
        try:
            info = (root / name).stat()
        except FileNotFoundError:
            continue
        except OSError:
            result[name]['state'] = 'unavailable'
            continue
        identities[(os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)] = name
        result[name]['state'] = 'unheld_at_snapshot'
    try:
        records = (proc / 'locks').read_text().splitlines()
    except OSError:
        for name in identities.values():
            result[name]['state'] = 'unavailable'
        return result
    for record in records:
        fields = record.split()
        if len(fields) < 6 or fields[1] != 'FLOCK':
            continue
        try:
            major, minor, inode = fields[5].split(':')
            name = identities.get((int(major, 16), int(minor, 16), int(inode)))
            pid = int(fields[4])
        except ValueError:
            continue
        if name is None:
            continue
        owner = {'pid': pid, 'mode': fields[3]}
        if pid > 0:
            try:
                process = proc / str(pid)
                stat = (process / 'stat').read_text()
                owner['start_ticks'] = int(stat.rsplit(')', 1)[1].split()[19])
                owner['comm'] = (process / 'comm').read_text().strip()
                owner['cgroup'] = (process / 'cgroup').read_text().strip()
            except (OSError, ValueError, IndexError):
                pass
        result[name]['state'] = 'held_at_snapshot'
        result[name]['owners'].append(owner)
    return result


def log_start_rejection(root, code, message, trigger, *, contended_lock=None, emitter='recorder'):
    wall_ns, monotonic_ns = time.time_ns(), time.monotonic_ns()
    print(json.dumps({
        'event': 'capture_start_rejected',
        'wall_ns': wall_ns,
        'monotonic_ns': monotonic_ns,
        'pid': os.getpid(),
        'emitter': emitter,
        'trigger': trigger,
        'code': code,
        'message': message,
        'contended_lock': contended_lock,
        'locks': lock_owners(root),
    }, ensure_ascii=False), flush=True)
