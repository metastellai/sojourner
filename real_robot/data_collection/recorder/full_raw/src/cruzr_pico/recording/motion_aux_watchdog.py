"""Independent watchdog for project-owned motion-board subprocesses."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import sys
import time

PROC = Path('/proc')
MIN_AVAILABLE_KIB = 1536 * 1024
MAX_SWAP_USED_KIB = 1024 * 1024
LEASE_NS = 5_000_000_000
PROJECT_METER = Path('/tmp/cruzr_motion_resources/swap.json')
SCOPE_KEY = 'CRUZR_MOTION_AUX_SCOPE'
SCOPE_VALUE = 'project-v1'


def proc_kib(path, keys):
    values = {}
    for line in path.read_text().splitlines():
        name, _, value = line.partition(':')
        if name in keys:
            values[name] = int(value.split()[0])
    return values


def project_swap_meter(path=PROJECT_METER, proc=PROC, *, owner=0):
    """Validate a fresh host-wide meter. Container /proc is PID-namespaced."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
            raise ValueError('Untrusted project swap meter')
        value = json.loads(stream.read(16384))
    boot_id = (proc / 'sys/kernel/random/boot_id').read_text().strip()
    if (value.get('schema') != 'cruzr_motion_project_swap_v1' or value['boot_id'] != boot_id
            or not 0 <= time.monotonic_ns() - value['monotonic_ns'] <= 15_000_000_000
            or type(value['project_swap_kib']) is not int or value['project_swap_kib'] < 0):
        raise ValueError('Stale or invalid project swap meter')
    return value


def host_pressure(proc=PROC, meter=project_swap_meter):
    values = proc_kib(proc / 'meminfo', {'MemAvailable'})
    if values['MemAvailable'] < MIN_AVAILABLE_KIB:
        return 'host_memory_headroom'
    try:
        project_swap = meter(proc=proc)['project_swap_kib']
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return 'project_swap_meter_unavailable'
    if project_swap > MAX_SWAP_USED_KIB:
        return 'project_swap_headroom'
    return None


def check_child(pid, args, born, boot_id, proc=PROC):
    now = time.monotonic()
    if args.lifetime is not None and now - born >= args.lifetime:
        return 'lifetime'
    if args.lease:
        try:
            lease = json.loads(Path(args.lease).read_text())
            age = time.monotonic_ns() - lease['monotonic_ns']
            if lease['token'] != args.token or lease['boot_id'] != boot_id or not 0 <= age <= LEASE_NS:
                return 'supervisor_lease_expired'
        except (OSError, ValueError, TypeError, KeyError):
            return 'supervisor_lease_expired'
    if args.ready_executable and now - born >= args.startup:
        if os.readlink(proc / str(pid) / 'exe') != args.ready_executable:
            return 'startup_stall'
    values = proc_kib(proc / str(pid) / 'status', {'VmRSS', 'VmSwap'})
    if values['VmRSS'] + values.get('VmSwap', 0) > args.rss_mib * 1024:
        return 'resident_plus_swap_budget'
    return host_pressure(proc)


def log_exit(reason):
    try:
        os.set_blocking(2, False)
        os.write(2, (json.dumps({'event': 'motion_auxiliary_exit', 'reason': reason}) + '\n').encode())
    except OSError:
        pass


def supervise(args):
    reason = host_pressure()
    if reason:
        log_exit(reason)
        return 75
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # This is an absolute bound on the owned worker and is inherited across exec.
    cap = args.address_mib * 1024**2
    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    cap = min(cap, hard) if hard != resource.RLIM_INFINITY else cap
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    Path('/proc/self/oom_score_adj').write_text('300\n')
    boot_id = (PROC / 'sys/kernel/random/boot_id').read_text().strip() if args.lease else None
    parent = os.getpid()
    prctl = ctypes.CDLL(None, use_errno=True).prctl

    def die_with_watchdog():
        # Only the process this watchdog spawns is affected.
        if prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
            os._exit(75)

    def on_exit(signum, _):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, on_exit)
    signal.signal(signal.SIGINT, on_exit)
    born = time.monotonic()
    child = subprocess.Popen(args.command, preexec_fn=die_with_watchdog,
                             env={**os.environ, SCOPE_KEY: SCOPE_VALUE})
    try:
        while child.poll() is None:
            try:
                reason = check_child(child.pid, args, born, boot_id)
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                # Linux zombies may have no VmRSS or exe after finishing.
                if child.poll() is not None:
                    break
                reason = 'guard_telemetry_unavailable'
            if reason:
                log_exit(reason)
                return 75
            time.sleep(.25)
        return child.returncode if child.returncode >= 0 else 128 - child.returncode
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)


def guarded_command(command, *, rss_mib, address_mib, lifetime=None, ready_executable=None,
                    startup=30, lease=None, token=None):
    argv = ['env', f'{SCOPE_KEY}={SCOPE_VALUE}', 'python3', '-B', '-u', '-c', Path(__file__).read_text(),
            '--rss-mib', str(rss_mib), '--address-mib', str(address_mib)]
    if lifetime is not None:
        argv += ['--lifetime', str(lifetime)]
    if ready_executable:
        argv += ['--ready-executable', ready_executable, '--startup', str(startup)]
    if lease:
        argv += ['--lease', str(lease), '--token', token]
    return argv + ['--', *command]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rss-mib', type=int, required=True)
    parser.add_argument('--address-mib', type=int, required=True)
    parser.add_argument('--lifetime', type=int)
    parser.add_argument('--startup', type=int, default=30)
    parser.add_argument('--ready-executable')
    parser.add_argument('--lease')
    parser.add_argument('--token')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command[:1] == ['--']:
        args.command.pop(0)
    if (not args.command or not 0 < args.rss_mib <= args.address_mib
            or bool(args.lease) != bool(args.token)
            or (args.lifetime is None and args.lease is None)
            or (args.lifetime is not None and args.lifetime <= 0) or args.startup <= 0):
        parser.error('Expected owned command, positive memory bounds, and a lifetime or supervisor lease')
    try:
        return supervise(args)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        log_exit(f'guard_unavailable:{type(exc).__name__}')
        return 75


if __name__ == '__main__':
    sys.exit(main())
