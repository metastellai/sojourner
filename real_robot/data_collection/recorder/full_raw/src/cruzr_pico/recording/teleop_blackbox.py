#!/usr/bin/env python3
"""Passive automatic teleoperation flight recorder. Never publishes or calls services.

CDR messages are kept verbatim in standard rosbag2 SQLite bags. Only trigger
messages are decoded; timestamps inside every message remain untouched.
"""
from __future__ import annotations

import argparse
import collections
import copy
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import sqlite3
import threading
import time
import uuid
import urllib.request
import subprocess
import sys
from types import SimpleNamespace
from button_control import BButtonToggle
from teleop_state import TeleopState
from capture_profile import COMMAND_TOPICS, STATE_TOPICS, IMAGE_TYPES, CAMERA_INFO_TOPICS, RAW_INPUT_NAMESPACES, FULL_BODY_RAW_TOPICS, camera_selected, capture_data_check, verify_live_pico
from capture_profile import FACTORY_WEB_COMM, TELEOP_ENABLE, TELEOP_STATE_TOPICS
from control_socket import ControlSocket
from rejection_log import log_start_rejection

# Direct script and package CLI share this contract; no ROS dependency here.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cruzr_pico.training_profile import capture_contract
from cruzr_pico.recording.timing_diagnostics import unready_sources
from segment_identity import snapshot as identity_snapshot_base, compare as compare_base_identity
from input_channel import RawInputChannel, RAW_TOPIC, guard_status as input_guard_status
from native_reader_deploy import prepare_readers
from relay_recovery import RelayBackoff
from shared_native import NativeStreamHub
from clock_quality import BoardClockMonitor, ClockDiscontinuity, segment_quality
from cruzr_pico.dataset_runtime import dataset_python

SCHEMA = "cruzr_teleop_blackbox_v1"
NATIVE_PRIMARY = {"/cruzr/vendor_ik/candidate": "std_msgs/msg/String",
                  "/cruzr/vendor_ik/applied": "std_msgs/msg/String",
                  "/mc/whole_joint_states": "sensor_msgs/msg/JointState",
                  "/mc/sdk/robot_command": "mc_task_msgs/msg/RobotCommand"}
NATIVE_PRIMARY.update({f'/mc/{side}_arm/joint_command': 'mc_task_msgs/msg/RobotCommand'
                       for side in ('left', 'right')})
NATIVE_PRIMARY.update(COMMAND_TOPICS)
NATIVE_PRIMARY.update(FULL_BODY_RAW_TOPICS)
NATIVE_PRIMARY.update(TELEOP_STATE_TOPICS)


def atomic_json(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)


def camera_topic(topic):
    return topic.startswith("/sensor/camera/")


def primary_camera(topic):
    return any(topic.startswith("/sensor/camera/" + name + "/") for name in
               ("stereo", "wrist_left", "wrist_right", "chassis_front_rgbd", "waist_front_rgbd"))


def selected(topic):
    if camera_topic(topic):
        # Preserve camera image/depth CDR and calibration; avoid duplicate mixed
        # images and derived point clouds. Include new camera names automatically.
        return ((primary_camera(topic) or topic in IMAGE_TYPES or topic in CAMERA_INFO_TOPICS) and topic.endswith(("/raw", "/info", "/sn", "/firmware_version"))
                and "/pointcloud/" not in topic and "/mix/" not in topic)
    return topic in COMMAND_TOPICS or topic in STATE_TOPICS or topic.startswith(RAW_INPUT_NAMESPACES+('/sensor/imu/',))


def prune(root, keep):
    """Delete only directories owned by this recorder, never training episodes."""
    owned = []
    for path in Path(root).glob("teleop_*"):
        if path.is_symlink() or not path.is_dir():
            continue
        try:
            meta = json.loads((path / "session.json").read_text())
        except (OSError, ValueError):
            continue
        if meta.get("schema") == SCHEMA and meta.get("session") == path.name:
            owned.append((meta["started_wall_ns"], path))
    removed = []
    for _, path in sorted(owned)[:max(0, len(owned) - keep)]:
        shutil.rmtree(path)
        removed.append(path.name)
    return removed


class Prebuffer:
    def __init__(self, seconds=2, max_bytes=16 * 1024**2):
        self.seconds = seconds
        self.max_bytes = max_bytes
        self.items = collections.deque()
        self.size = 0

    def add(self, item):
        self.items.append(item)
        self.size += len(item[2])
        while self.items and (self.size > self.max_bytes or
                              item[4] - self.items[0][4] > self.seconds * 1e9):
            self.size -= len(self.items.popleft()[2])


class BagSink:
    """One disk worker; bounded queue and reserved capacity for small signals."""
    def __init__(self, path, limit=128 * 1024**2, storage='raw'):
        self.path = Path(path)
        self.limit = limit
        self.storage = storage
        self.pending = 0
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.drops = collections.Counter()
        self.stats = {}
        self.error = None
        self.cutoff_ns = None
        self.room_stop = threading.Event()
        self.room_stats = {"source": "http://127.0.0.1:8877/frame.jpg",
                           "representation": "existing_viewer_JPEG_not_native_camera_raw",
                           "frames": 0, "unavailable_polls": 0}
        self.thread = threading.Thread(target=self.run, name="blackbox-disk")
        self.thread.start()
        self.room_thread = threading.Thread(target=self.room_camera, name="blackbox-room-camera")
        # Only the agreed three robot cameras are recorded; no external room camera.

    def room_camera(self):
        """Reuse the existing viewer; never open or reconfigure a camera device."""
        last_capture = None
        directory = self.path / "room_camera"
        directory.mkdir()
        with (directory / "frames.jsonl").open("w") as index:
            while not self.room_stop.is_set():
                try:
                    with urllib.request.urlopen(self.room_stats["source"], timeout=1) as response:
                        capture = response.headers.get("X-Captured-At")
                        data = response.read(8 * 1024**2)
                    if capture and capture != last_capture:
                        wall = time.time_ns()
                        name = str(wall) + ".jpg"
                        (directory / name).write_bytes(data)
                        index.write(json.dumps({"file": name, "source_capture_unix_s": capture,
                            "receive_unix_ns": wall, "receive_monotonic_ns": time.monotonic_ns()}) + "\n")
                        index.flush()
                        self.room_stats["frames"] += 1
                        last_capture = capture
                except Exception as exc:
                    self.room_stats["unavailable_polls"] += 1
                    self.room_stats["last_error"] = str(exc)
                self.room_stop.wait(1 / 3)

    def put(self, item):
        if self.cutoff_ns is not None and item[3] > self.cutoff_ns:
            return
        size = len(item[2])
        with self.lock:
            limit = self.limit * .75 if camera_topic(item[0]) else self.limit
            if self.error or self.pending + size > limit:
                self.drops[item[0]] += 1
                return
            self.pending += size
        self.queue.put(item)

    def run(self):
        writer = None
        try:
            import rosbag2_py as bag
            writer = bag.SequentialWriter()
            options = bag.StorageOptions(uri=str(self.path / self.storage), storage_id="sqlite3",
                                         max_bagfile_size=1024**3,
                                         max_cache_size=32*1024**2,
                                         storage_preset_profile="resilient")
            writer.open(options, bag.ConverterOptions("", ""))
            topics = set()
            with (self.path / ("receive_timing.jsonl" if self.storage == 'raw' else 'camera_receive_timing.jsonl')).open("w", buffering=262144) as timing:
                while True:
                    item = self.queue.get()
                    if item is None:
                        break
                    topic, typ, data, wall, mono = item[:5]
                    if topic not in topics:
                        writer.create_topic(bag.TopicMetadata(name=topic, type=typ,
                                                             serialization_format="cdr"))
                        topics.add(topic)
                    writer.write(topic, data, wall)
                    stats = self.stats.setdefault(topic, {"count": 0, "bytes": 0,
                        "first_receive_wall_ns": wall, "last_receive_wall_ns": wall,
                        "last_receive_monotonic_ns": mono, "maximum_receive_gap_ms": 0})
                    stats["maximum_receive_gap_ms"] = max(stats["maximum_receive_gap_ms"],
                        (mono - stats["last_receive_monotonic_ns"]) / 1e6)
                    stats["last_receive_wall_ns"] = wall
                    stats["last_receive_monotonic_ns"] = mono
                    stats["count"] += 1
                    stats["bytes"] += len(data)
                    timing.write(json.dumps([topic, stats["count"], wall, mono, len(data),
                        item[5] if len(item) > 5 else {"host": "xjmy-p6000"}]) + "\n")
                    with self.lock:
                        self.pending -= len(data)
        except Exception as exc:
            self.error = repr(exc)
        finally:
            # Humble closes/finalizes metadata on writer destruction.
            if writer is not None:
                del writer

    def close(self):
        self.room_stop.set()
        self.queue.put(None)
        self.thread.join()
        return {"topics": self.stats, "queue_dropped_messages": dict(self.drops),
                "writer_error": self.error, "room_camera": dict(self.room_stats)}


class CaptureSink:
    """Independent camera and state writers prevent large frames blocking motion data."""
    def __init__(self, path, preview):
        self.motion = BagSink(path, 128*1024**2, 'raw')
        self.camera = BagSink(path, 384*1024**2, 'camera_raw')
        self.preview = preview
        self.cutoff_ns = None
        self.seen = {}

    @property
    def pending(self): return self.motion.pending+self.camera.pending

    @property
    def drops(self): return self.motion.drops+self.camera.drops

    @property
    def error(self): return self.motion.error or self.camera.error

    def put(self, item):
        if self.cutoff_ns is not None and item[3] > self.cutoff_ns: return
        self.seen[item[0]] = time.monotonic()
        (self.camera if camera_topic(item[0]) else self.motion).put(item)
        if self.preview is not None: self.preview.put(item)

    def close(self):
        # Drain both workers; each has been running independently throughout.
        a, b = self.motion.close(), self.camera.close()
        return {'topics': {**a['topics'], **b['topics']},
                'queue_dropped_messages': {**a['queue_dropped_messages'], **b['queue_dropped_messages']},
                'writer_error': a['writer_error'] or b['writer_error'],
                'storage_layout': {'motion': 'raw', 'cameras': 'camera_raw'}}


class LiveRouter:
    """Warm subscribers and previews before B; save raw frames only while recording."""
    def __init__(self, preview, clock_guard=None):
        self.clock_guard=clock_guard
        self.preview=preview;self.target=None;self.lock=threading.Lock()
        self.seen={};self.calibration={};self.source_health={}
        self.teleop_signals = collections.deque(maxlen=128)

    def take_teleop_signals(self):
        with self.lock:
            signals = list(self.teleop_signals)
            self.teleop_signals.clear()
        return signals

    def set_target(self,target):
        with self.lock:self.target=target

    def put(self,item):
        if self.clock_guard is not None:self.clock_guard.observe(item)
        with self.lock:
            self.seen[item[0]]=time.monotonic()
            if item[0] in TELEOP_STATE_TOPICS:
                self.teleop_signals.append(item[:5])
            if len(item)>5:
                origin=item[5];published=origin.get('dds_source_timestamp_ns',0)
                callback=origin.get('source_receive_wall_ns',0)
                self.source_health[item[0]]={'last_receive_monotonic':self.seen[item[0]],
                    'publication_to_callback_ns':callback-published if published>0 and callback>0 else None}
            if item[0].endswith('/info'):self.calibration[item[0]]=item
            if self.target is not None:self.target.put(item)
        if self.preview is not None:self.preview.put(item)


def identity_snapshot(project):
    files = ["scripts/robot_agent/pico_own_ik_canonical_v2.py",
             "scripts/robot_agent/pink_ik_backend.py", "scripts/robot_agent/sdk_joint_coordinates.py",
             "scripts/canonical_release_v2_manifest.json", "config/body_hold_reference.json",
             "config/command_hold_reference.json", "config/own_ik_ready_pose.json"]
    out = {}
    for relative in files:
        path = project / relative
        if path.is_file():
            out[relative] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            if path.suffix == ".json":
                out[relative]["content"] = json.loads(path.read_text())
    # Hash the unique model through its existing entry, without generating one.
    model = project / "scripts/robot_agent/assets/cruzr_s2.urdf"
    if model.is_file():
        out["model"] = {"resolved_path": str(model.resolve()),
                        "sha256": hashlib.sha256(model.read_bytes()).hexdigest()}
    out["clock"] = {"alignment_verified": False, "bag_time": "receiver_unix_ns",
        "sidecar_time": "receiver_unix_ns_and_monotonic_ns",
        "source_stamps": "untouched_inside_CDR; do not assume cross-host synchronization"}
    out['real_robot_backend'] = 'vendor_native_so'
    native = Path('/home/ubuntu/miaoyi/cruzr_native_manipulation')
    native_policy = native / 'execution_policy.json'
    if native_policy.is_file():
        policy = json.loads(native_policy.read_text())
        if policy.get('controller') == 'manipulation_controller':
            out['real_robot_backend'] = 'vendor_native_manipulation'
            for name in ('execution_policy.json', 'manifest.json'):
                path = native / name
                if path.is_file():
                    out['native_live_' + name] = {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                                                 'content': json.loads(path.read_text())}
    out['project_files_role'] = 'offline_description_and_analysis_identity_only_not_live_controller'
    receipt = Path(__file__).with_name('vendor_runtime_receipt.json')
    if receipt.is_file():
        out['vendor_runtime_receipt'] = json.loads(receipt.read_text())
        out['vendor_runtime_receipt_scope'] = 'dated deployment observation, not per-session loaded-module attestation'
    runtime = Path('/home/ubuntu/miaoyi/cruzr_vendor_teleop')
    for name in ('manifest.json', 'config.json'):
        path = runtime / name
        if path.is_file():
            out['vendor_live_' + name] = {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'content': json.loads(path.read_text())}
    return out


def save_interfaces(directory, catalog):
    """Keep available custom message definitions alongside serialized bytes."""
    from ament_index_python.packages import get_package_share_directory
    packages = {item["type"].split("/", 1)[0] for item in catalog.values()}
    failures = {}
    for package in packages:
        try:
            share = Path(get_package_share_directory(package))
            for kind in ("msg", "action"):
                source = share / kind
                if source.is_dir():
                    shutil.copytree(source, directory / package / kind, dirs_exist_ok=True)
        except Exception as exc:
            failures[package] = repr(exc)
    return failures


def sdk_start_intent(path, now_ns):
    """Read a short-lived recording trigger; this file grants no control permission."""
    try:
        value = json.loads(Path(path).read_text())
        token = value.get("request_id", "")
        if value.get("schema") == "cruzr_explicit_sdk_start_v1" and len(token) == 32 and all(c in "0123456789abcdef" for c in token) and 0 <= now_ns - value["issued_wall_ns"] <= 5_000_000_000:
            return token
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def recording_start_identity(isolated):
    if isolated:
        return {'verified': False, 'error': 'isolated domain; no robot query'}
    return identity_snapshot_base()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="/home/ubuntu/zihan/data/cruzr_pico/episodes")
    parser.add_argument("--project", default="/home/ubuntu/miaoyi/cruzr_s2_own_ik")
    parser.add_argument("--keep", type=int, default=0, help="0 retains all demonstrations; pruning is opt-in")
    parser.add_argument("--record-mode", choices=['manual-b', 'auto'], default='manual-b')
    parser.add_argument("--task", default='pico_demo')
    parser.add_argument("--operator", default='GAOZIHAN0401')
    parser.add_argument("--input-timeout", type=float, default=3.)
    parser.add_argument('--camera-profile', choices=['three-color', 'three-rgbd', 'all'], default='three-color')
    parser.add_argument('--live-pico-new', action='store_true', help='Verify the audited new-mode mapper before live recording')
    parser.add_argument('--camera-timeout', type=float, default=5.)
    parser.add_argument('--camera-startup-grace', type=float, default=12.)
    parser.add_argument('--camera-max-hz',type=float,default=0.,help='Raw transport ceiling; default 0 preserves source frames (wrists 30 Hz, head 12 Hz); training export is separately 10 Hz')
    parser.add_argument('--dataset-python', default=None, help='Pinned isolated dataset interpreter by default')
    parser.add_argument('--no-auto-export', action='store_true', help='Keep raw recording only; permit later offline export')
    parser.add_argument('--isolated-raw-input-root',type=Path,help=argparse.SUPPRESS)
    parser.add_argument("--idle-seconds", type=float, default=30)
    parser.add_argument("--duration", type=float, default=0)
    parser.add_argument("--probe-seconds", type=float, default=0,
                        help="force a bounded read-only validation capture, outside retained sessions")
    args = parser.parse_args()
    if args.keep < 0 or args.idle_seconds <= 0 or args.input_timeout <= 0 or args.camera_max_hz < 0:
        parser.error("keep must be nonnegative; timeout values must be positive")
    isolated = os.environ.get('ROS_DOMAIN_ID') == '193' and os.environ.get('ROS_LOCALHOST_ONLY') == '1'
    if args.isolated_raw_input_root and not isolated:parser.error('Synthetic raw input is restricted to isolated localhost domain 193')
    if not isolated and not args.probe_seconds and args.record_mode != 'manual-b':
        parser.error('Live recording requires the audited Pico B split')
    if not isolated and args.camera_profile=='all':
        parser.error('全量相机档超出当前链路资格，仅允许离线配置核对')
    if not isolated and args.camera_max_hz:
        parser.error('原始录制保留源频率，禁止设置相机降采样')
    args.dataset_python=args.dataset_python or dataset_python()
    if not isolated:prepare_readers()
    profile = {'runtime_mode_verified': False}
    if args.record_mode == 'manual-b' and not args.probe_seconds and not isolated:
        if not args.live_pico_new: parser.error('Live B recording requires --live-pico-new and audited mapper verification')
        profile = verify_live_pico()
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / ".recorder.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log_start_rejection(root, 'recorder_lock', '另一个录制器已占用目录',
                            'recorder_startup', contended_lock='.recorder.lock')
        lock.close()
        raise
    control = ControlSocket(root / 'control.sock')
    raw_input=RawInputChannel(root/'raw_input.sock') if not isolated and not args.probe_seconds and args.record_mode=='manual-b' else None
    if args.isolated_raw_input_root:
        raw_input=RawInputChannel(root/'raw_input.sock',status_reader=lambda:input_guard_status(args.isolated_raw_input_root))
    from preview import Preview
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from rclpy.serialization import deserialize_message
    from rosidl_runtime_py.utilities import get_message

    from dds_route import configure_live_profile
    if not isolated:
        configure_live_profile()
    rclpy.init()
    node = rclpy.create_node("cruzr_teleop_blackbox", enable_rosout=False,
                            start_parameter_services=False)
    preview = Preview(root / 'preview') if not isolated else None
    clock_watch=BoardClockMonitor(enabled=not isolated)
    clock_guard=ClockDiscontinuity()
    router = LiveRouter(preview,clock_guard)
    stream_hub=NativeStreamHub(root/'shared_native.sock') if not isolated else None
    relay_runtime = root/'relay_runtime';relay_runtime.mkdir(exist_ok=True)
    stopping = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())
    subscriptions = {}
    catalog = {}
    errors = {}
    live_counts = collections.Counter()
    last_receive = {}
    prebuffer = Prebuffer()
    transient = {}
    static_tf = collections.OrderedDict()
    static_tf_bytes = 0
    session = None
    sink = None
    relays = []
    completed_relays = collections.deque(maxlen=64)
    relay_backoff=RelayBackoff()
    native_topics = {}
    native_enabled = os.environ.get("ROS_DOMAIN_ID", "0") == "0"
    if native_enabled:
        native_topics["walker@192.168.11.2"] = dict(NATIVE_PRIMARY)
        native_topics['walker@192.168.11.3']={t:y for t,y in {**IMAGE_TYPES,**dict.fromkeys(CAMERA_INFO_TOPICS,'sensor_msgs/msg/CameraInfo')}.items()
                                                if camera_selected(t,args.camera_profile)}
    path = None
    last_activity = 0
    blocked_until = 0
    started = time.monotonic()
    next_discovery = 0
    last_health = 0
    buttons = BButtonToggle()
    button_subscription = None
    phase = 'waiting_for_b_release'
    last_finished = None
    last_button_receive = None
    last_button_pressed = False
    enabled = False
    teleop_state = TeleopState(args.input_timeout)
    recording_born = None
    activity_lock = None
    relay_start_counts = {}
    pending_start = None
    recorded_input_mode = None
    start_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture-identity")
    repository = Path(__file__).resolve().parents[3]
    release_file = repository / 'release.json'
    if release_file.exists():
        software = json.loads(release_file.read_text())
    else:
        def git_value(*command):
            return subprocess.check_output(['git', '-C', str(repository), *command], text=True).strip()
        software = {'git_commit': git_value('rev-parse', 'HEAD'),
                    'working_tree_dirty': bool(git_value('status', '--porcelain'))}

    def publish_status():
        now = time.monotonic()
        input_age_s = None if last_button_receive is None else now - last_button_receive
        input_fresh = input_age_s is not None and input_age_s < min(args.input_timeout, buttons.reconnect_s)
        status_phase = phase
        mode_notice = 'B 控制录制；X/Y 事件保留，实际遥操关闭或输入断开时保存当前段'
        if args.record_mode == 'manual-b' and phase in ('ready', 'waiting_for_b_release'):
            status_phase = 'waiting_for_b_release' if input_fresh and last_button_pressed else 'ready'
            if not input_fresh:
                mode_notice = '录制器待机，等待 PICO 手柄输入'
            elif not enabled and status_phase == 'ready':
                mode_notice = '录制器待机，等待开启原生遥操'
        atomic_json(root / 'status.json', {'schema': SCHEMA, 'pid': os.getpid(),
            'updated_wall_ns': time.time_ns(), 'recording': sink is not None and phase == 'recording',
            'phase': status_phase, 'record_mode': args.record_mode, 'software': software,
            'teleop_profile': profile, 'teleop_enabled': enabled,
            'pico_input_mode': raw_input.mode if raw_input is not None else None,
            'factory_main_mode': teleop_state.main_mode,
            'factory_web_comm_age_s': (now - teleop_state.observed_at
                                       if teleop_state.observed_at is not None else None),
            'mode_notice': mode_notice,
            'raw_input_channel':{'enabled':raw_input is not None,'rejected':raw_input.rejected if raw_input else 0},
            'started_wall_ns': session['started_wall_ns'] if session else None,
            'capture_age_s': {t: now-v for t,v in list(router.seen.items())},
            'camera_stats': {t: {'frames': v['count'],
                'average_fps': (v['count']-1)/max(.001,(v['last_receive_wall_ns']-v['first_receive_wall_ns'])/1e9),
                'max_gap_ms': v['maximum_receive_gap_ms']} for t,v in list(sink.camera.stats.items())
                if t.endswith('/raw')} if sink else {},
            'session': session['session'] if session else None, 'last_finished': last_finished,
            'button_armed': bool(input_fresh and buttons.armed), 'input_age_s': input_age_s,
            'received': dict(live_counts), 'errors': dict(errors),
            'last_receive_age_s': {t: now-v for t,v in last_receive.items()},
            'queue_bytes': sink.pending if sink else 0, 'queue_drops': dict(sink.drops) if sink else {},
            'native': [{'host': r.host, 'messages': r.report['messages'],
                       'queue_drops': r.report.get('stats', {}).get('queue_drops', {}),
                       'errors': r.report['errors'], 'resources':r.report.get('stats',{}).get('resources'),
                       'resource_limits':r.report.get('ready',{}).get('resource_limits')} for r in relays],
            'shared_native':stream_hub.status() if stream_hub else None,
            'clock_quality':{'boards':clock_watch.snapshot(),'discontinuities':clock_guard.report()},
            'free_bytes': shutil.disk_usage(root).free, 'control_publishers_created': 0})

    def ensure_relays():
        if not native_enabled:
            return
        from teleop_raw_relay import RawRemoteRelay
        for relay in list(relays):
            if relay.process.poll() is not None or not relay.thread.is_alive():
                failed=relay.close();completed_relays.append(failed)
                delay=relay_backoff.failed(relay.identity,time.monotonic())
                errors['native:'+relay.identity]='读取失败，'+str(delay)+'秒后重试：'+str(failed.get('errors',{}))
                if session is not None:session['native_reconnects']=session.get('native_reconnects',0)+1
                relays.remove(relay)
            elif relay.report['messages'] and time.monotonic()-relay.started_monotonic>30:
                relay_backoff.healthy(relay.identity);errors.pop('native:'+relay.identity,None)
        active_streams = {(relay.host,relay.stream_id) for relay in relays}
        for host, topics in native_topics.items():
            if host=='walker@192.168.11.2':
                # Separate executors/SSH pipes keep bulky telemetry from starving
                # 500 Hz native command subscriptions. No extra command publishers.
                fast={t:y for t,y in topics.items() if t in COMMAND_TOPICS or t=='/mc/whole_joint_states'}
                groups={'commands':fast,'telemetry':{t:y for t,y in topics.items() if t not in fast}}
            else:groups={'cameras':topics}
            for stream_id,stream_topics in groups.items():
                if not stream_topics or (host,stream_id) in active_streams:continue
                if not relay_backoff.allowed(host+'#'+stream_id,time.monotonic()):continue
                try:
                    relays.append(RawRemoteRelay(host, stream_topics, router,
                        relay_runtime / ("native_" + host.split("@")[-1].replace(".", "_") +
                                "_"+stream_id+"_" + str(len(completed_relays))),
                                camera_max_hz=args.camera_max_hz,stream_id=stream_id,hub=stream_hub))
                except Exception as exc:
                    delay=relay_backoff.failed(host+'#'+stream_id,time.monotonic())
                    errors['native:'+host+'#'+stream_id]=repr(exc)+'; retry '+str(delay)+'s'

    def graph_snapshot():
        result = {}
        for topic in catalog:
            result[topic] = [{"node": p.node_name, "namespace": p.node_namespace,
                              "gid": bytes(p.endpoint_gid).hex(),
                              "qos": str(p.qos_profile)}
                             for p in node.get_publishers_info_by_topic(topic)]
        return result

    def startup_unready():
        if isolated:return []
        # Match the offline age budgets, with the same-host callback clock.
        limits={t:50_000_000 for t in COMMAND_TOPICS if t.endswith('/joint_command')}
        limits.update({t:100_000_000 for t in COMMAND_TOPICS if not t.endswith('/joint_command')})
        limits['/mc/whole_joint_states']=70_000_000
        limits.update({t:100_000_000 for t in FULL_BODY_RAW_TOPICS if t in
            ('/mc/actuator_state','/mc/odom','/sensor/imu/x86','/sensor/imu/orin',
             '/mc/ft_states/L_hand_ft','/mc/ft_states/R_hand_ft')})
        limits.update({t:100_000_000 for t in IMAGE_TYPES if camera_selected(t,args.camera_profile)})
        # This IMU publishes from the other board. A single sample can
        # have a negative measured age even while the stream is current.
        deadline = time.monotonic() + .20
        while True:
            with router.lock:
                now = time.monotonic()
                unready = unready_sources(router.source_health, limits, now)
                if not unready:
                    return []
                if unready != ['/sensor/imu/orin'] or now >= deadline:
                    health = {topic: dict(router.source_health.get(topic, {}), budget_ns=limits[topic])
                              for topic in unready}
                    break
            time.sleep(min(.01, deadline - now))
        print(json.dumps({'event': 'capture_sources_unready', 'monotonic': now, 'sources': health}), flush=True)
        return unready

    def reject_start(message, *, code, trigger, disk=False, contended_lock=None):
        nonlocal phase
        errors['start']=message
        log_start_rejection(root, code, message, trigger, contended_lock=contended_lock)
        if disk:errors['disk']=message
        phase='waiting_for_b_release'
        buttons.reset(inhibit_until=time.monotonic()+.5)
        publish_status()
        return False

    def split_input_current():
        return raw_input is not None and raw_input.current()

    def start_session(reason, task_dataset=None, reply=None):
        nonlocal pending_start, phase
        def reject_session(message, *, code, **options):
            return reject_start(message, code=code, trigger=reason, **options)

        if sink is not None or pending_start is not None: return False
        if not args.probe_seconds and not isolated:
            if args.record_mode == 'manual-b' and not split_input_current():
                return reject_session('经核验的 Pico B 分流输入未就绪', code='pico_split_inactive')
            if last_button_receive is None or time.monotonic()-last_button_receive > args.input_timeout:
                return reject_session('PICO 未连接，无法开始录制', code='input_stale')
            if not enabled:
                return reject_session('请先开启厂商原生遥操', code='teleop_disabled')
            missing=[t for t in [*COMMAND_TOPICS,'/mc/whole_joint_states',*IMAGE_TOPICS]
                     if (not camera_topic(t) or camera_selected(t,args.camera_profile))
                     and time.monotonic()-router.seen.get(t,-1e20)>1.]
            if missing:
                return reject_session('全身/相机数据未就绪：'+', '.join(missing), code='missing_sources')
        if time.monotonic() < blocked_until:
            return reject_session('录制保护暂缓重试，请稍后松开 B 后重试', code='cooldown')
        unready=startup_unready()
        if unready:
            return reject_session('数据源尚未追平启动队列：'+', '.join(unready), code='sources_unready')
        phase = 'checking_identity'
        print(json.dumps({'event': 'capture_start_requested'}), flush=True)
        publish_status()
        pending_start = SimpleNamespace(
            reason=reason, dataset=task_dataset, reply=reply, started=time.monotonic(),
            input_source=raw_input.source if raw_input is not None else None,
            failure=None, identity=start_worker.submit(recording_start_identity, isolated))
        return True

    def complete_start(request, begin_identity):
        nonlocal recorded_input_mode
        nonlocal session, sink, path, last_activity, blocked_until, phase, recording_born, activity_lock, relay_start_counts
        reason, task_dataset = request.reason, request.dataset

        def reject_session(message, *, code, **options):
            return reject_start(message, code=code, trigger=reason, **options)

        base_identity_check_ms = round((time.monotonic() - request.started) * 1000, 1)
        if not begin_identity.get('verified') and not (isolated or args.probe_seconds):
            return reject_session('本段底盘身份校验失败：'+begin_identity.get('error','unknown'), code='base_identity')
        if shutil.disk_usage(root).free < 20 * 1024**3:
            errors['disk_reserve_warning']='磁盘可用空间不足20 GiB；按用户方案A继续录制，写入结果仍如实报告'
            print(json.dumps({'event':'disk_reserve_warning','enforcement':'advisory','phase':'start'}),flush=True)
        else:
            errors.pop('disk_reserve_warning',None)
        unready=startup_unready()
        if unready:
            return reject_session('身份查询后数据源尚未就绪：'+', '.join(unready), code='sources_unready_after_identity')
        clock_begin=clock_watch.snapshot()
        if not isolated and not clock_begin['verified']:
            return reject_session('板间时钟同步尚未确认，未开始录制', code='clock_unverified')
        clock_jump_index=clock_guard.report()['total_jump_count']
        activity_lock = (root / '.activity.lock').open('a')
        try: fcntl.flock(activity_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            activity_lock.close(); activity_lock = None
            return reject_session('回放或数据操作正在进行', code='activity_lock',
                                  contended_lock='.activity.lock')
        if not args.probe_seconds and args.keep:
            prune(root, args.keep - 1)
        now = time.time_ns()
        name = "teleop_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
        path = root / name
        path.mkdir()
        recorded_input_mode = input_mode()
        session = {"schema": SCHEMA, "session": name, "started_wall_ns": now,
                   "phase": "recording", "trigger": reason, "validation_only": bool(args.probe_seconds or isolated),
                   "record_mode": args.record_mode, "task": args.task, "operator": args.operator,
                   "software": software,
                   "camera_profile": args.camera_profile,
                   "camera_max_hz": args.camera_max_hz,
                   "capture_training_contract": capture_contract(),
                   "base_source_profile": begin_identity.get('profile',{}),
                   "base_identity_begin":begin_identity,
                   "native_reconnects":0,
                   "clock_quality":{"policy":"board_sync_and_wall_monotonic_steps_v1",
                                    "initial_boards":clock_begin,"start_jump_index":clock_jump_index},
                   "capture_start_source_health":copy.deepcopy(router.source_health),
                   "pre_roll_seconds": 2 if args.record_mode == 'auto' else 0, "camera_pre_roll": False,
                   "idle_end_seconds": args.idle_seconds,
                   "identity": identity_snapshot(Path(args.project))}
        if task_dataset is not None:
            session["task_dataset"] = task_dataset
        atomic_json(path / "session.json", session)
        atomic_json(path / "publishers_start.json", graph_snapshot())
        sink = CaptureSink(path, None)
        recording_born = time.monotonic()
        errors.pop('start', None);errors.pop('disk',None);errors.pop('clock',None)
        phase = 'recording'
        if preview is not None:preview.set_recording(path/'preview')
        relay_start_counts={r.identity:copy.deepcopy(r.report.get('stats',{}).get('queue_drops',{})) for r in relays}
        # Pre-capture outages are not failures of this new, fresh segment.
        completed_relays.clear()
        router.set_target(sink)
        for item in list(router.calibration.values()):
            # Calibration is static context; preserve its original receive timestamp.
            sink.put(item)
        for item in (*transient.values(), *static_tf.values()):
            sink.put(item)
        for item in prebuffer.items:
            sink.put(item)
        prebuffer.items.clear()
        prebuffer.size = 0
        last_activity = time.monotonic()
        print(json.dumps({"event": "capture_started", "session": name, "reason": reason,
                          "base_identity_check_ms": base_identity_check_ms}), flush=True)
        publish_status()
        return True

    def service_pending_start():
        nonlocal pending_start
        request = pending_start
        if request is None:
            return
        now = time.monotonic()
        if raw_input is not None and not args.probe_seconds and not isolated:
            if request.failure is None:
                if raw_input.source != request.input_source:
                    request.failure = ('input_source_changed', '底盘校验期间 PICO 输入会话已变化，请松开 B 后重试')
                elif not enabled:
                    request.failure = ('teleop_disabled', '底盘校验期间原生遥操已关闭')
                elif last_button_receive is None or now - last_button_receive >= args.input_timeout:
                    request.failure = ('input_stale', '底盘校验期间 PICO 输入断开，请重新连接后重试')
                elif not split_input_current():
                    request.failure = ('pico_split_inactive', 'Pico B 分流输入会话已结束')
        if not request.identity.done():
            return
        pending_start = None
        if request.failure is None and raw_input is not None and not isolated:
            if now - last_button_receive >= min(args.input_timeout, buttons.reconnect_s):
                request.failure = ('input_stale_after_identity', '身份查询后缺少新鲜 PICO 输入，请松开 B 后重试')
        if request.failure is not None:
            code, message = request.failure
            ok = reject_start(message, code=code, trigger=request.reason)
        else:
            ok = complete_start(request, request.identity.result())
        if request.reply is not None:
            request.reply.put({'ok': True, 'phase': phase, 'session': session['session']} if ok
                              else {'ok': False, 'error': errors.get('start', '暂时无法开始')})

    def finish(reason):
        nonlocal sink, session, blocked_until, phase, last_finished, button_subscription, activity_lock
        if sink is None:
            return
        phase = 'saving'
        session['stop_requested_wall_ns'] = time.time_ns()
        sink.cutoff_ns = session['stop_requested_wall_ns']
        print(json.dumps({'event': 'capture_stopping', 'reason': reason}), flush=True)
        publish_status()
        router.set_target(None)
        if preview is not None:preview.set_recording(None)
        native_reports=[]
        for relay in relays:
            report=copy.deepcopy(relay.report)
            now_drops=report.get('stats',{}).get('queue_drops',{})
            initial=relay_start_counts.get(relay.identity,{})
            report['stats']={**report.get('stats',{}),'queue_drops':{t:max(0,n-initial.get(t,0)) for t,n in now_drops.items()}}
            report['continuous_observer']=True
            report['returncode']=relay.process.poll()
            native_reports.append(report)
        native_reports += list(completed_relays)
        completed_relays.clear()
        if (relay_runtime/'native_interfaces').exists():
            shutil.copytree(relay_runtime/'native_interfaces',path/'native_interfaces',dirs_exist_ok=True)
        for report in native_reports:
            catalog.update(report.get("ready", {}).get("catalog", {}))
            for topic in report.get("ready", {}).get("catalog", {}):
                errors.pop(topic, None)
        result = sink.close()
        end_identity=identity_snapshot_base() if not isolated else {'verified':False,'error':'isolated domain; no robot query'}
        session['base_identity_check']=compare_base_identity(session['base_identity_begin'],end_identity)
        quality=session['clock_quality'];final_boards=clock_watch.snapshot()
        quality.update(segment_quality(quality['initial_boards'],final_boards,
            clock_guard.report(quality['start_jump_index']),reason))
        session["native_relays"] = native_reports
        session.update(result)
        session.update({"phase": "finished" if not result["writer_error"] else "writer_failed",
                        "finished_wall_ns": time.time_ns(), "stop_reason": reason,
                        "subscription_errors": dict(errors), "topic_catalog": dict(catalog),
                        })
        mode=recorded_input_mode
        coverage=capture_data_check(args.camera_profile, mode, result["topics"],catalog,result["queue_dropped_messages"])
        session["raw_topic_coverage"]=coverage
        session["missing_expected_topics"]=[name for name,value in coverage["required"].items()
                                            if value["state"] in ("no_sample","not_discovered")]
        session["interface_snapshot_errors"] = save_interfaces(path / "interfaces", catalog)
        session['demonstration_complete'] = reason in ('pico_b_button', 'web_stop') and not result['writer_error']
        session['data_complete'] = (session['demonstration_complete'] and not session['missing_expected_topics']
                                    and session['base_identity_check']['verified']
                                    and not session.get('native_reconnects',0)
                                    and session['clock_quality']['verified']
                                    and '/tf_static:cache' not in errors
                                    and not any(result['queue_dropped_messages'].values())
                                    and not any(r.get('errors') or r.get('finished',{}).get('queued_at_shutdown',0)
                                                or any(r.get('finished', r.get('stats', {})).get('queue_drops', {}).values())
                                                for r in native_reports))
        session["completeness"] = {
            "all_source_messages_guaranteed": False,
            "queue_drop_counter_scope": "local_disk_queue_only; DDS/network loss not measured",
            "subscription_qos": "best_effort; no backpressure on motion publishers",
            "camera_note": "native CDR of received frames; missing/slow cameras are not filled or duplicated"}
        atomic_json(path / "publishers_end.json", graph_snapshot())
        atomic_json(path / "session.json", session)
        print(json.dumps({"event": "capture_finished", "session": session["session"],
                          "reason": reason, "writer_error": result["writer_error"]}), flush=True)
        if result["writer_error"] or reason == "disk_reserve":
            blocked_until = time.monotonic() + 60
        last_finished = {'session': session['session'], 'phase': session['phase'],
                         'stop_reason': reason, 'demonstration_complete': session['demonstration_complete'],
                         'data_complete': session['data_complete'], 'missing_expected_topics': session['missing_expected_topics']}
        if not (isolated or args.probe_seconds) and session['phase'] == 'finished':
            try:
                subprocess.Popen(['/usr/bin/nice', '-n', '10', '/usr/bin/python3', '-B',
                    '/home/ubuntu/miaoyi/cruzr_native_replay/upper22_gateway.py', 'preview-auto', session['session']],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True)
            except OSError as error:
                print(json.dumps({'event': 'upper22_prepare_launch_failed', 'error': str(error)}), flush=True)
        sink = None
        session = None
        if activity_lock is not None: activity_lock.close(); activity_lock = None
        if not args.no_auto_export and not result['writer_error'] and last_finished['demonstration_complete']:
            try:
                log = (path/'lerobot_export_v5.log').open('ab')
                try:
                    subprocess.Popen([args.dataset_python, '-m', 'cruzr_pico.lerobot_export', str(path)],
                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                        env={**os.environ, 'PYTHONPATH':str(Path(__file__).resolve().parents[2]),
                             'HF_HUB_OFFLINE':'1', 'HF_DATASETS_OFFLINE':'1',
                             'OMP_NUM_THREADS':'1', 'OPENBLAS_NUM_THREADS':'1', 'MKL_NUM_THREADS':'1'})
                finally: log.close()
            except Exception as exc:
                atomic_json(path/'lerobot_export_v5.json', {'state':'failed', 'error':str(exc), 'fps':10})
        phase = 'waiting_for_b_release'
        buttons.reset(inhibit_until=time.monotonic() + .5)
        # Drop control samples accumulated during synchronous bag finalization.
        if button_subscription is not None:
            node.destroy_subscription(button_subscription)
            button_subscription = None
        publish_status()

    def workbench_task():
        catalog = root.parent / 'task_datasets.sqlite3'
        if not catalog.is_file():
            return None
        connection = sqlite3.connect(catalog.as_uri() + '?mode=ro', uri=True, timeout=.2)
        try:
            selection = connection.execute(
                'SELECT tasks.id, tasks.dataset FROM capture_selection '
                'JOIN tasks ON tasks.id = capture_selection.task WHERE slot=1'
            ).fetchone()
            return {'task': selection[0], 'dataset': selection[1]} if selection else None
        finally:
            connection.close()

    def on_buttons(msg):
        if len(msg.hands) != 2:
            errors['button_decode'] = 'Expected left/right PICO hands'
            return
        on_right_b(bool(msg.hands[1].b_button))

    def on_right_b(pressed):
        nonlocal last_button_receive, last_button_pressed, phase
        last_button_receive = time.monotonic()
        last_button_pressed = pressed
        errors.pop('button_decode', None)
        # X/Y remain raw events. Actual teleoperation disable (not the key edge)
        # ends a segment; X moving-mode changes no longer discard the recording.
        if buttons.update(last_button_pressed, last_button_receive, busy=pending_start is not None):
            if sink is None:
                task_dataset = None
                if not (isolated or args.probe_seconds):
                    try:
                        task_dataset = workbench_task()
                    except sqlite3.Error:
                        reject_start('无法读取实时工作台的当前任务，请重新选择数据集', code='task_selection', trigger='pico_b_button')
                        return
                    if task_dataset is None:
                        reject_start('请先在实时工作台选择一个任务数据集', code='task_selection', trigger='pico_b_button')
                        return
                start_session('pico_b_button', task_dataset)
            else:
                finish('pico_b_button')
        elif sink is None and buttons.armed:
            phase = 'ready'

    def input_mode():
        return raw_input.mode if raw_input is not None else None

    def stop_for_teleop(reason):
        if pending_start is not None and pending_start.failure is None:
            pending_start.failure = (reason, '录制启动前遥操状态已失效')
        if sink is not None and args.record_mode == 'manual-b':
            finish(reason)

    def refresh_teleop(now):
        nonlocal enabled
        mode = input_mode()
        enabled = teleop_state.enabled(mode, now)
        if mode == 'factory' and not enabled:
            stop_for_teleop(teleop_state.factory_stop_reason(now))

    def apply_teleop_sample(data, topic, cls, observed_at):
        decoded = deserialize_message(data, cls).data
        if topic == TELEOP_ENABLE:
            teleop_state.note_enable(bool(decoded), observed_at)
            if not decoded:
                stop_for_teleop('teleop_disabled')
            refresh_teleop(time.monotonic())
            return bool(decoded)
        if teleop_state.note_web_comm(decoded, observed_at):
            refresh_teleop(time.monotonic())
        return False

    def receive(data, topic, typ, cls):
        nonlocal last_activity, static_tf_bytes
        now = time.monotonic()
        item = (topic, typ, bytes(data), time.time_ns(), time.monotonic_ns())
        live_counts[topic] += 1
        last_receive[topic] = now
        active = False
        if topic == "/pico_vr/joy_data" and args.record_mode == "auto":
            try:
                msg = deserialize_message(data, cls)
                active = any(bool(h.squeeze) for h in msg.hands)
            except Exception as exc:
                errors["trigger_decode"] = repr(exc)
        elif topic in TELEOP_STATE_TOPICS:
            try:
                active = apply_teleop_sample(data, topic, cls, now)
                errors.pop(topic + ':decode', None)
            except Exception as exc:
                errors[topic + ':decode'] = repr(exc)
        if active and args.record_mode == 'auto' and not args.probe_seconds:
            last_activity = now
            if sink is None:
                start_session("pico_clutch" if topic.startswith("/pico") else "vendor_teleop_enable")
        if topic == "/tf_static":
            digest = hashlib.sha256(item[2]).digest()
            if digest not in static_tf:
                static_tf[digest] = item
                static_tf_bytes += len(item[2])
                while static_tf_bytes > 4*1024**2:
                    _, oldest = static_tf.popitem(last=False)
                    static_tf_bytes -= len(oldest[2])
                    errors['/tf_static:cache'] = '静态变换缓存容量不足，早期样本已淘汰'
        elif topic.endswith("/info"):
            transient[topic] = item
        if sink is not None:
            # The robot-local stream has its own receive clock and avoids
            # desktop/network scheduling being mistaken for servo jitter.
            native_fresh = native_enabled and topic in NATIVE_PRIMARY and any(
                now - r.report.get("last_received_monotonic", {}).get(topic, -1e20) < 1
                for r in relays)
            if not native_fresh:
                sink.put(item)
        elif not camera_topic(topic) and args.record_mode == 'auto':
            prebuffer.add(item)

    try:
        # Persist crash evidence; rosbag SQLite uses the resilient storage preset.
        # Do not treat interrupted bags as complete or delete non-owned folders.
        for old in root.glob("teleop_*/session.json"):
            try:
                meta = json.loads(old.read_text())
                if meta.get("schema") == SCHEMA and meta.get("phase") == "recording":
                    meta.update(phase="interrupted", recovery_noted_wall_ns=time.time_ns())
                    atomic_json(old, meta)
            except (OSError, ValueError):
                pass
        last_sdk_request = None
        next_sdk_check = 0.
        next_split_check = 0.
        while not stopping.is_set():
            now = time.monotonic()
            clock_guard.observe(('@capture_clock','',b'',time.time_ns(),time.monotonic_ns()))
            for topic, typ, data, _, received_ns in router.take_teleop_signals():
                try:
                    apply_teleop_sample(data, topic, get_message(typ), received_ns / 1e9)
                    last_receive[topic] = received_ns / 1e9
                    catalog[topic] = {'type': typ, 'transport': 'robot_local_raw_relay'}
                    errors.pop(topic + ':decode', None)
                except Exception as exc:
                    errors[topic + ':decode'] = repr(exc)
            refresh_teleop(time.monotonic())
            if sink is not None and not isolated:
                current_clock=clock_watch.snapshot();initial_clock=session['clock_quality']
                if not segment_quality(initial_clock['initial_boards'],current_clock,
                        clock_guard.report(initial_clock['start_jump_index']))['verified']:
                    errors['clock']='录制期间时钟异常或同步证据失效；本段禁止训练导出'
                    finish('clock_anomaly')
            if raw_input is not None:
                from std_msgs.msg import String
                from rclpy.serialization import serialize_message
                events = raw_input.poll()
                refresh_teleop(time.monotonic())
                for event in events:
                    if event['source_changed']:
                        if sink is not None and not isolated:
                            finish('pico_split_source_changed')
                        buttons.reset(inhibit_until=time.monotonic()+.5)
                    if event['sequence_gap']:
                        buttons.reset(inhibit_until=time.monotonic()+.5)
                    level = event['right_b'] if 'right_b' in event else bool(event['right']['b_button'])
                    on_right_b(level)
                    wire=serialize_message(String(data=json.dumps(event,separators=(',',':'))))
                    catalog[RAW_TOPIC]={'type':'std_msgs/msg/String','source':'physical Pico right B; robot B masked'}
                    router.put((RAW_TOPIC,'std_msgs/msg/String',wire,event['wall_ns'],event['monotonic_ns']))
            if raw_input is not None and not isolated and now >= next_split_check:
                next_split_check = now + .25
                if sink is not None and not split_input_current():
                    finish('pico_split_inactive')
                    buttons.reset(inhibit_until=time.monotonic()+.5)
            try: command = control.requests.get_nowait()
            except queue.Empty: command = None
            if command is not None:
                def command_error(code, message):
                    if command['action'] == 'start':
                        log_start_rejection(root, code, message, 'web_start')
                    return ValueError(message)

                try:
                    if now > command['deadline']:
                        raise command_error('request_expired', '请求已过期，请读取当前状态')
                    if args.record_mode != 'manual-b':
                        raise command_error('unsupported_record_mode', '网页控制仅支持手动录制模式')
                    if command['action'] == 'start':
                        if not (command.get('capture_confirmed') is True or command.get('stationary_confirmed') is True):
                            raise command_error('capture_unconfirmed', '请确认全身数采现场已就绪')
                        if sink is not None:
                            raise command_error('already_recording', '已经在录制')
                        if pending_start is not None:
                            raise command_error('start_in_progress', '已有录制请求正在校验')
                        task_dataset = command.get('task_dataset')
                        if task_dataset is not None and (
                                not isinstance(task_dataset, dict) or set(task_dataset) != {'task', 'dataset'}
                                or any(not isinstance(value, str) or len(value) != 32
                                       or any(char not in '0123456789abcdef' for char in value)
                                       for value in task_dataset.values())):
                            raise command_error('invalid_task_dataset', '任务或数据集编号无效')
                        ok = start_session('web_start', task_dataset, command['reply'])
                        if not ok: raise ValueError(errors.get('start', errors.get('disk', '暂时无法开始')))
                        continue  # The identity result owns this reply.
                    else:
                        if sink is None: raise ValueError('当前没有录制')
                        result_session = session['session']
                        if command.get('expected_session', result_session) != result_session:
                            raise ValueError('录制已变化，请重新查看状态')
                        finish('web_stop')
                    command['reply'].put({'ok': True, 'phase': phase, 'session': result_session})
                except Exception as error:
                    command['reply'].put({'ok': False, 'error': str(error)})
                publish_status()
            if args.record_mode == 'auto' and not args.probe_seconds and now >= next_sdk_check:
                next_sdk_check = now + .25
                request = sdk_start_intent('/home/ubuntu/miaoyi/cruzr_vendor_teleop/ui_start_intent.json', time.time_ns())
                if request and request != last_sdk_request:
                    last_sdk_request = request
                    last_activity = now
                    if sink is None:
                        start_session('explicit_sdk_start')
            if args.duration and now - started >= args.duration:
                break
            if now >= next_discovery:
                next_discovery = now + 2
                for topic, types in node.get_topic_names_and_types():
                    if not selected(topic) or len(types) != 1:
                        continue
                    typ = types[0]
                    if camera_topic(topic) and not camera_selected(topic, args.camera_profile): continue
                    if (isolated and topic == '/pico_vr/joy_data' and args.record_mode == 'manual-b'
                            and not args.probe_seconds and button_subscription is None):
                        try:
                            button_subscription = node.create_subscription(get_message(typ), topic, on_buttons,
                                QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                                           durability=DurabilityPolicy.VOLATILE))
                        except Exception as exc:
                            errors['button_subscription'] = repr(exc)
                    if native_enabled and camera_topic(topic):
                        native_topics.setdefault("walker@192.168.11.3", {})[topic] = typ
                        continue
                    if native_enabled and topic in NATIVE_PRIMARY:
                        catalog[topic]={'type':typ,'transport':'robot_local_raw_relay'}
                        continue
                    if topic in subscriptions:
                        continue
                    # Large image subscriptions exist only during a capture.
                    if camera_topic(topic) and sink is None and not topic.endswith("/info"):
                        continue
                    try:
                        cls = get_message(typ)
                        infos = node.get_publishers_info_by_topic(topic)
                        durable = infos and all(p.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL for p in infos)
                        qos = QoSProfile(depth=4 if camera_topic(topic) else 2048,
                                         reliability=ReliabilityPolicy.BEST_EFFORT,
                                         durability=DurabilityPolicy.TRANSIENT_LOCAL if durable else DurabilityPolicy.VOLATILE)
                        subscriptions[topic] = node.create_subscription(cls, topic,
                            lambda data,t=topic,y=typ,c=cls: receive(data,t,y,c), qos, raw=True)
                        catalog[topic] = {"type": typ, "fields": cls.get_fields_and_field_types()}
                        errors.pop(topic, None)
                    except Exception as exc:
                        errors[topic] = repr(exc)
                        if native_enabled and topic.startswith(("/mc/", "/ecat/")):
                            native_topics.setdefault("walker@192.168.11.2", {})[topic] = typ
                if args.probe_seconds and sink is None and now - started >= 8:
                    start_session("read_only_validation")
                ensure_relays()
                if sink is not None and shutil.disk_usage(root).free < 20 * 1024**3:
                    if 'disk_reserve_warning' not in errors:
                        print(json.dumps({'event':'disk_reserve_warning','enforcement':'advisory','phase':'recording'}),flush=True)
                    errors['disk_reserve_warning']='磁盘可用空间不足20 GiB；继续录制，已有数据保留'
                else:
                    errors.pop('disk_reserve_warning',None)
            if sink is not None:
                if sink.error:
                    finish("writer_error")
                elif (not isolated and not args.probe_seconds and now-recording_born > args.camera_startup_grace
                      and any(now-sink.seen.get(t, recording_born) > args.camera_timeout for t in IMAGE_TYPES
                              if camera_selected(t, args.camera_profile))):
                    finish('camera_input_lost')
                elif args.probe_seconds and now - last_activity >= args.probe_seconds:
                    finish("validation_complete")
                    break
                elif (not args.probe_seconds and args.record_mode == 'manual-b'
                      and last_button_receive is not None and now - last_button_receive >= args.input_timeout):
                    finish('pico_input_lost')
                elif not args.probe_seconds and args.record_mode == 'auto' and now - last_activity >= args.idle_seconds:
                    finish("clutch_inactive")
            else:
                for topic in list(subscriptions):
                    if camera_topic(topic) and not topic.endswith("/info"):
                        node.destroy_subscription(subscriptions.pop(topic))
            if now - last_health >= .5:
                last_health = now
                publish_status()
            rclpy.spin_once(node, timeout_sec=.01)
            if not stopping.is_set():
                service_pending_start()
    finally:
        if pending_start is not None and pending_start.reply is not None:
            pending_start.reply.put({'ok': False, 'error': '录制器已停止，启动请求未执行'})
        start_worker.shutdown(wait=False, cancel_futures=True)
        finish("recorder_shutdown")
        router.set_target(None)
        for relay in relays:relay.close()
        if stream_hub is not None:stream_hub.close()
        clock_watch.close()
        control.close()
        if raw_input is not None:raw_input.close()
        if preview is not None: preview.close()
        atomic_json(root / "status.json", {"schema": SCHEMA, "pid": os.getpid(),
                    "updated_wall_ns": time.time_ns(), "recording": False, "stopped": True})
        node.destroy_node()
        rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
