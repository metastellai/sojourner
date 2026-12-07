"""Split only the physical right B before the UBT Pico publisher sees it."""
import functools
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
import types

PUBLISH_SHA256 = '7758bc506fdd25e3cbbbf66da80bc1e8cfeccfdf3a37f5d501b8dc124989310e'
SCHEMA = 'cruzr_pico_b_split_v2'
RUNTIME = Path('/run/cruzr-pico-b-split')
CAPTURE_SOCKET = '/home/ubuntu/zihan/data/cruzr_pico/episodes/raw_input.sock'


class InputContractError(RuntimeError):
    pass


class Frame:
    def __init__(self):
        self.right_b = None
        self.serialized = False


class PicoButtons:
    def __init__(self, xrt, active_frame, emit):
        self.xrt = xrt
        self.emit = emit
        self.active_frame = active_frame

    def __getattr__(self, name):
        return getattr(self.xrt, name)

    def get_B_button(self):
        frame = self.active_frame.current
        if frame.right_b is not None:
            raise InputContractError('Unexpected second SDK read of right B')
        right_b = self.xrt.get_B_button()
        if type(right_b) is not bool:
            raise InputContractError('SDK right B is not a boolean')
        frame.right_b = right_b
        try:
            self.emit(right_b)
        except OSError:
            pass  # A recorder outage cannot change the robot input.
        return False


class PicoEncoder:
    def __init__(self, msgpack, active_frame):
        self.msgpack = msgpack
        self.active_frame = active_frame

    def __getattr__(self, name):
        return getattr(self.msgpack, name)

    def dumps(self, payload, *args, **kwargs):
        frame = self.active_frame.current
        message = payload.get('message') if isinstance(payload, dict) else None
        if (frame.right_b is None or frame.serialized or not isinstance(message, dict)
                or payload.get('type') != 302 or not isinstance(message.get('left'), dict)
                or not isinstance(message.get('right'), dict)
                or message['right'].get('b_button') is not False):
            raise InputContractError('Unexpected Pico joystick schema or unmasked right B')
        masked = self.msgpack.dumps(payload, *args, **kwargs)
        frame.serialized = True
        return masked


def wrap_publisher(original, emit, permitted=lambda: True, invalidate=lambda: None):
    active_frame = threading.local()
    failed = threading.Event()
    scoped = types.FunctionType(original.__code__, {
        **original.__globals__,
        'xrt': PicoButtons(original.__globals__['xrt'], active_frame, emit),
        'msgpack': PicoEncoder(original.__globals__['msgpack'], active_frame),
    }, original.__name__, original.__defaults__, original.__closure__)

    @functools.wraps(original)
    def publish(self):
        if failed.is_set() or not permitted():
            return
        if getattr(active_frame, 'current', None) is not None:
            failed.set()
            raise InputContractError('Reentrant Pico joystick publication')
        active_frame.current = Frame()
        try:
            result = scoped(self)
            if not active_frame.current.serialized:
                raise InputContractError('Reviewed Pico serializer was not called')
            return result
        except Exception as error:
            failed.set()
            invalidate()
            print(f'Pico B split disabled joystick publication: {error}', file=sys.stderr, flush=True)
            raise
        finally:
            del active_frame.current

    return publish


class RawInput:
    def __init__(self, mode, session, binary_sha):
        self.mode = mode
        self.session = session
        self.binary_sha = binary_sha
        self.source_id = secrets.token_hex(16)
        self.boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        self.pid = os.getpid()
        self.ticks = Path('/proc/self/stat').read_text().rsplit(')', 1)[1].split()[19]
        self.sequence = 0
        self.status_time = 0
        self.errors = 0
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK)

    def invalidate(self):
        try:
            (RUNTIME/'identity.json').unlink(missing_ok=True)
        except OSError:
            pass  # The last published identity expires even if it cannot be removed.

    def emit(self, right_b):
        with self.lock:
            self.sequence += 1
            now = time.monotonic_ns()
            identity = {'schema': SCHEMA, 'backend_pid': self.pid, 'boot_id': self.boot_id,
                        'backend_start_ticks': self.ticks, 'backend_sha256': self.binary_sha,
                        'source_id': self.source_id, 'mode': self.mode, 'project_session': self.session,
                        'right_b_masked': True}
            event = {**identity, 'sequence': self.sequence, 'monotonic_ns': now,
                     'wall_ns': time.time_ns(), 'right_b': right_b}
            if not self.status_time or now - self.status_time >= 250_000_000:
                tmp = RUNTIME / f'.identity-{self.pid}.json'
                try:
                    tmp.write_text(json.dumps({**identity, 'updated_monotonic_ns': now,
                                               'forward_errors': self.errors}) + '\n')
                    tmp.chmod(0o644)
                    tmp.replace(RUNTIME/'identity.json')
                except OSError as error:
                    raise InputContractError('Cannot publish Pico source identity') from error
                self.status_time = now
            try:
                self.sock.sendto(json.dumps(event, separators=(',', ':')).encode(), CAPTURE_SOCKET)
            except OSError:
                self.errors += 1


def install():
    import pico

    mode = os.environ.get('CRUZR_PICO_B_MODE')
    session = os.environ.get('CRUZR_PICO_PROJECT_SESSION')
    if mode not in ('factory', 'project') or ((mode == 'project') != bool(session)):
        raise InputContractError('Explicit factory or project input mode required')
    if session and not TOKEN.fullmatch(session):
        raise InputContractError('Invalid project session selector')
    runtime = RUNTIME.stat()
    if os.geteuid() != 0 or runtime.st_uid != 0 or runtime.st_mode & 0o022:
        raise InputContractError('Pico status directory is not controlled by root')
    original = pico.PicoPublisher.publish_joysticks
    if hashlib.sha256(original.__code__.co_code).hexdigest() != PUBLISH_SHA256:
        raise InputContractError('Unexpected UBT Pico publisher identity')
    binary_sha = hashlib.sha256(Path('/proc/self/exe').read_bytes()).hexdigest()
    raw = RawInput(mode, session, binary_sha)

    def permitted():
        if mode == 'factory':
            return True
        lease = read_lease()
        return lease is not None and lease['session'] == session

    pico.PicoPublisher.publish_joysticks = wrap_publisher(original, raw.emit, permitted, raw.invalidate)
