"""Linux ownership from boot/PID/start/argv, with pidfds for every stop signal."""

import fcntl
import json
import os
import select
import signal
import time
from pathlib import Path

from .context import atomic

ROLES = ("supervisor", "fixture-supervisor", "recorder", "web")


def identity(pid):
    proc = Path("/proc") / str(pid)
    raw = (proc / "stat").read_text()
    fields = raw[raw.rfind(")") + 2 :].split()
    if fields[0] in {"Z", "X"}:
        raise ProcessLookupError(pid)
    argv = (proc / "cmdline").read_bytes().split(b"\0")
    return {
        "pid": pid,
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "start_ticks": fields[19],
        "argv": [v.decode(errors="replace") for v in argv if v],
    }


def service_lock(root):
    path = root / "run/service.lock"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = path.open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        lock.close()
        raise
    return lock


def service_busy(root):
    try:
        with service_lock(root):
            return False
    except BlockingIOError:
        return True


def journal(root, role):
    return root / ("run/process.json" if role.endswith("supervisor") else f"run/{role}.json")


def record(root, role):
    current = identity(os.getpid())
    atomic(journal(root, role), current)
    return current


def status_identity(current):
    return {key: current[key] for key in ("boot_id", "pid", "start_ticks")}


def matches(root, saved, allowed):
    current = identity(saved["pid"])
    argv = current["argv"]
    if current != saved or "-m" not in argv:
        return False
    module = argv.index("-m")
    args = argv[module + 1 :]
    return (
        len(args) == 5
        and args[:4] == ["sojourner_data_collection.worker", "--root", str(root), "--role"]
        and args[4] in allowed
    )


def read_owned(root, role, allowed):
    try:
        saved = json.loads(journal(root, role).read_text())
        return saved if matches(root, saved, allowed) else None
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def owned(root):
    return read_owned(root, "supervisor", ROLES[:2])


def recovery(root):
    result = {}
    for role in ROLES[2:]:
        saved = read_owned(root, role, (role,))
        if saved is not None:
            result[role] = saved
    return result


def pin(root, saved, allowed):
    try:
        fd = os.pidfd_open(saved["pid"])
    except ProcessLookupError:
        return None
    try:
        if matches(root, saved, allowed):
            return fd
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    os.close(fd)
    return None


def terminate(fds, deadline):
    pending = select.poll()
    for fd in fds:
        try:
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        except ProcessLookupError:
            pass
        pending.register(fd, select.POLLIN)
    waiting = set(fds)
    while waiting and time.monotonic() < deadline:
        for fd, _ in pending.poll(max(0, int(1000 * (deadline - time.monotonic())))):
            pending.unregister(fd)
            waiting.discard(fd)
    return not waiting


def stop(root, timeout=80):
    supervisor_path = journal(root, "supervisor")
    try:
        generation = supervisor_path.read_bytes()
    except FileNotFoundError:
        generation = None
    supervisor = owned(root)
    children = recovery(root)
    if not supervisor and not children:
        # An inherited lock can already exist while a child is writing its journal.
        return 2 if service_busy(root) else 0
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        return 2
    deadline = time.monotonic() + timeout
    if supervisor:
        try:
            fd = pin(root, supervisor, ROLES[:2])
        except OSError:
            return 2
        if fd is not None:
            try:
                if not terminate([fd], deadline):
                    return 2
            finally:
                os.close(fd)
        # Normal supervisor cleanup usually emptied this set. Use only identities
        # observed before the stop so a concurrently started service is untouched.
    fds = []
    try:
        for role, saved in children.items():
            fd = pin(root, saved, (role,))
            if fd is not None:
                fds.append(fd)
        if not terminate(fds, deadline):
            return 2
    except OSError:
        return 2
    finally:
        for fd in fds:
            os.close(fd)
    try:
        with service_lock(root):
            # Avoid replacing the status of a new service once its lease is released.
            if (
                not supervisor
                and supervisor_path.exists()
                and supervisor_path.read_bytes() == generation
            ):
                from .context import load
                from .runtime import common

                adapter = common(root, load(root))
                adapter.write_shutdown_state("stopped_after_supervisor_loss", [])
    except (OSError, ValueError, KeyError):
        return 2
    return 0
