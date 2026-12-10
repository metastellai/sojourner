"""Persistent native action uncertainty: expiry, cancel ACK or client exit never proves completion."""
import json
import os
from pathlib import Path


def atomic(path, value):
    path = Path(path)
    temporary = path.with_suffix('.pending')
    with temporary.open('w') as stream:
        stream.write(json.dumps(value, allow_nan=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    fd = os.open(str(path.parent), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def mark(root, session, goal_id, plan_sha256):
    path = Path(root) / 'native_action_pending.json'
    if path.exists():
        raise RuntimeError('Native action already unresolved')
    value = {'schema': 'cruzr_native_action_intent_v1', 'session': session,
             'goal_id': goal_id, 'plan_sha256': plan_sha256}
    atomic(path, value)
    return value


def resolve(root, intent, events, process_exited):
    if not process_exited:
        return False
    terminals = [e for e in events if e.get('goal_id') == intent['goal_id']
                 and e.get('session') == intent['session']
                 and (e.get('event') in ('goal_rejected', 'never_submitted')
                      or (e.get('event') == 'terminal_result' and e.get('status') in (4, 5, 6)
                          and e.get('hold_verified') is True))]
    if not terminals:
        return False
    path = Path(root) / 'native_action_pending.json'
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    if saved != intent:
        return False
    path.unlink()
    return True
