"""Own-process identity. Never signals a robot, container or unrelated host process."""

import json
import os
from pathlib import Path


def identity(pid):
    proc = Path("/proc") / str(pid)
    raw = (proc / "stat").read_text()
    start = raw[raw.rfind(")") + 2 :].split()[19]
    argv = (proc / "cmdline").read_bytes().split(b"\0")
    return {
        "pid": pid,
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "start_ticks": start,
        "argv": [v.decode(errors="replace") for v in argv if v],
    }


def owned(root):
    try:
        saved = json.loads((root / "run/process.json").read_text())
        current = identity(saved["pid"])
        argv = current["argv"]
        if current != saved or "sojourner_data_collection.worker" not in argv:
            return None
        if "supervisor" not in argv and "fixture-supervisor" not in argv:
            return None
        if str(root) not in argv:
            return None
        return current
    except (OSError, ValueError, KeyError, TypeError):
        return None


def current_identity():
    return identity(os.getpid())
