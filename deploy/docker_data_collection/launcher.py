"""Packaging adapter for the pinned production recorder. No control publisher or auto Start."""

import hashlib
import importlib.machinery
import importlib.util
import ipaddress
import json
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path("/opt/data-collection")
CONFIG = Path("/config")
APPROVAL = Path("/etc/sojourner/approved-release.json")
APPROVAL_SCHEMA = "sojourner_approved_release_v1"
PROFILE_ROLES = ("recorder", "web", "host_native")
HOST_SCHEMA = "sojourner_data_collection_host_v1"
LEGACY_HOST_SCHEMAS = {"cruzr_portable_host_v1", "sojourner_uv_data_collection_v1"}
DATA = Path("/data")
STATE = DATA / "portable-status.json"
SCHEMA = "sojourner_data_collection_status_v1"
DEPENDENCY_CHECK_INTERVAL = 30
CHILD_STOP_TIMEOUT = 70


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def read(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def validate_approval(value):
    if not isinstance(value, dict) or value.get("schema") != APPROVAL_SCHEMA:
        raise ValueError("Unknown approved release schema")
    pins = value["profiles"]
    if not isinstance(pins, dict) or set(pins) != set(PROFILE_ROLES):
        raise ValueError("Approved profile roles differ")
    qualified = value["qualified"]
    digests = (
        *pins.values(),
        value["canonical_urdf_sha256"],
        qualified["recorder_source_sha256"],
        qualified["guard_sha256"],
    )
    if not all(isinstance(item, str) and re.fullmatch(r"[0-9a-f]{64}", item) for item in digests):
        raise ValueError("Invalid approved digest")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value["base_image_id"]):
        raise ValueError("Base image must be an immutable image ID")
    if not re.fullmatch(r"(?:[^\s@]+@)?sha256:[0-9a-f]{64}", qualified["robot_app_image"]):
        raise ValueError("Expected robot_app image must be an immutable digest")
    fields = (value["release_id"], qualified["sdk"], value["observed_runtime"], value["target_sdk"])
    if not all(isinstance(item, str) and item.strip() == item and item for item in fields):
        raise ValueError("Missing approved release metadata")
    return value


def load_approval(path=None):
    path = APPROVAL if path is None else path
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("Approval needs an absolute, non-symlinked path")
    for directory in path.parents:
        metadata = directory.stat()
        if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_mode & 0o022:
            raise ValueError(f"Approval ancestor is not administrator-controlled: {directory}")
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_mode & 0o022:
        raise ValueError("Approval file is not administrator-controlled")
    return validate_approval(json.loads(path.read_bytes()))


def bundle_folder(root, role):
    if role != "host_native":
        return root / "profiles" / role
    current = root / "host_native"
    legacy = root / "native_p6000"
    if current.exists() and legacy.exists():
        raise ValueError("Ambiguous local host-native profile layout")
    return legacy if legacy.exists() else current


def checked_bytes(path, expected):
    if path.is_symlink() or not path.is_file() or path.resolve() != path:
        raise RuntimeError(f"Not a regular file at the authorized path: {path}")
    contents = path.read_bytes()
    if hashlib.sha256(contents).hexdigest() != expected:
        raise RuntimeError(f"Source identity differs: {path}")
    return contents


def verify_profile(folder, origin_digest):
    origin = folder / "SOURCE_ORIGIN.json"
    spec = json.loads(checked_bytes(origin, origin_digest))
    files = {name: item["sha256"] for name, item in spec["files"].items()}
    files[spec["manifest_name"]] = spec["online_manifest_sha256"]
    actual = set()
    for path in folder.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise RuntimeError(f"Unexpected profile entry: {path}")
        if path.is_file():
            actual.add(path.relative_to(folder).as_posix())
    if actual != set(files) | {"SOURCE_ORIGIN.json"}:
        raise RuntimeError(
            f"Profile file set differs at {folder}: "
            f"extra={sorted(actual - set(files) - {'SOURCE_ORIGIN.json'})}, "
            f"missing={sorted(set(files) - actual)}"
        )
    for name, digest in files.items():
        checked_bytes(folder / name, digest)
    return files


def verify_release_profile(folder, role, approval):
    files = verify_profile(folder, approval["profiles"][role])
    if role == "recorder":
        record = json.loads(checked_bytes(folder / "release.json", files["release.json"]))
        if record.get("source_snapshot_sha256") != approval["qualified"]["recorder_source_sha256"]:
            raise ValueError("Recorder release manifest differs from the approved source identity")
    return files


def verify_bundle(root, approval, folders=None, model=None):
    checked_bytes(model or root / "model/cruzr_s2_v1.urdf", approval["canonical_urdf_sha256"])
    return {
        role: verify_release_profile(
            folders[role] if folders is not None else bundle_folder(root, role), role, approval
        )
        for role in PROFILE_ROLES
    }


def verify_sources(approval=None):
    return verify_bundle(ROOT, load_approval() if approval is None else approval)


class ProfileSource(importlib.machinery.SourceFileLoader):
    def __init__(self, name, path, digest):
        super().__init__(name, str(path))
        self.source_path = path
        self.digest = digest

    def get_code(self, fullname):
        return self.source_to_code(checked_bytes(self.source_path, self.digest), self.path)


class ProfileImports:
    def __init__(self, folder, files, *, fixture=False):
        self.modules = {}
        flat = [Path("src/cruzr_pico/recording")]
        if fixture:
            flat.append(Path("tests"))
        for relative, digest in files.items():
            path = Path(relative)
            if path.suffix != ".py":
                continue
            if path.parts[:2] == ("src", "cruzr_pico"):
                parts = path.relative_to("src").with_suffix("").parts
                package = parts[-1] == "__init__"
                self.modules[".".join(parts[:-1] if package else parts)] = folder / path, digest
            if path.parent in flat and path.stem != "__init__":
                self.modules[path.stem] = folder / path, digest

    def find_spec(self, fullname, path=None, target=None):
        if fullname in self.modules:
            file, digest = self.modules[fullname]
            loader = ProfileSource(fullname, file, digest)
            return importlib.util.spec_from_file_location(fullname, file, loader=loader)
        if fullname == "cruzr_pico" or fullname.startswith("cruzr_pico."):
            raise ModuleNotFoundError(f"Module outside the authorized profile: {fullname}")
        return None


def use_profile(label, *, fixture=False, verified_files=None):
    folder = bundle_folder(ROOT, label)
    for current in sys.meta_path:
        if isinstance(current, ProfileImports):
            if current.role == (label, folder, fixture):
                return
            raise RuntimeError("Cannot switch external profile in an existing process")
    if verified_files is None:
        verified_files = verify_release_profile(folder, label, load_approval())
    finder = ProfileImports(folder, verified_files, fixture=fixture)
    finder.role = (label, folder, fixture)
    cached = [
        name
        for name in sys.modules
        if name in finder.modules or name == "cruzr_pico" or name.startswith("cruzr_pico.")
    ]
    if cached:
        raise RuntimeError(f"External profile modules already loaded: {sorted(cached)}")
    sys.meta_path.insert(0, finder)


def listen_config(cfg):
    host = cfg.get("web_host", "127.0.0.1")
    port = cfg.get("web_port", 8878)
    if (
        not ipaddress.IPv4Address(host).is_loopback
        and cfg.get("web_external_access_approved") is not True
    ):
        raise ValueError("External web listener requires an authorized access boundary")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid web_port")
    return host, port


def data_collection_contract(approval=None):
    """One source for Docker/uv; a contract is not a live acceptance receipt."""
    if approval is None:
        try:
            approval = load_approval()
        except (OSError, TypeError, ValueError, KeyError):
            approval = {}
    qualified = approval.get("qualified", {})
    return {
        "schema": "sojourner_data_collection_contract_v1",
        "profile": "native_raw_manual_b",
        "approved_release": approval.get("release_id"),
        "recorder_source_sha256": qualified.get("recorder_source_sha256"),
        "expected_guard_sha256": qualified.get("guard_sha256"),
        "expected_robot_app_image": qualified.get("robot_app_image"),
        "qualified_adapter_baseline": qualified.get("sdk"),
        "observed_vendor_runtime": approval.get("observed_runtime"),
        "observed_runtime_ABI": "UNVERIFIED",
        "target_sdk": approval.get("target_sdk"),
        "target_sdk_ABI": "UNVERIFIED",
        "runtime_to_sdk_version_mapping": "UNVERIFIED",
        "live_capture_qualified": False,
        "controller": "manipulation_controller",
        "layout": ["session.json", "raw/*.db3", "camera_raw/*.db3"],
        "rgb_cameras": ["stereo", "wrist_left", "wrist_right"],
        "depth_promised": False,
        "raw_only": True,
        "automatic_Start_or_B": False,
        "standby_is_full_chain_acceptance": False,
        "foreign_sdk_bags": "different contract; no automatic conversion or acceptance",
    }


def inspect_episode(folder):
    """Explicit local-only inspection. Never imports ROS or opens a network socket."""
    import sqlite3
    from contextlib import closing

    folder = Path(folder).resolve()
    meta = read(folder / "session.json")
    report = {
        "contract": data_collection_contract(),
        "metadata_present": bool(meta),
        "metadata_claims": {
            k: meta.get(k)
            for k in [
                "phase",
                "data_complete",
                "demonstration_complete",
                "stop_reason",
                "writer_error",
            ]
        },
        "storage": [],
        "issues": [],
        "full_chain_accepted": False,
        "evidence_scope": "local metadata and SQLite only; no self-check/Start/B/boot acceptance",
    }
    if meta.get("phase") != "finished":
        report["issues"].append("not a confirmed finished native episode; no database scan")
        report["ok"] = False
        return report
    groups = {name: sorted((folder / name).glob("*.db3")) for name in ["raw", "camera_raw"]}
    for group, files in groups.items():
        if not files:
            report["issues"].append("missing " + group + " SQLite files")
        for path in files:
            row = {"group": group, "file": path.name, "bytes": path.stat().st_size}
            wal = path.with_name(path.name + "-wal")
            if wal.exists() and wal.stat().st_size:
                row["error"] = "uncheckpointed_wal"
                report["issues"].append(group + "/" + path.name + " has WAL; closed state unproven")
                report["storage"].append(row)
                continue
            try:
                with closing(
                    sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)
                ) as db:
                    deadline = time.monotonic() + 30
                    db.set_progress_handler(
                        lambda deadline=deadline: time.monotonic() > deadline, 20000
                    )
                    row["integrity"] = db.execute("PRAGMA quick_check").fetchone()[0]
                    row["topics"] = [
                        {"name": name, "count": count, "first_ns": first, "last_ns": last}
                        for name, count, first, last in db.execute(
                            "SELECT t.name,count(m.id),min(m.timestamp),max(m.timestamp) "
                            "FROM topics t LEFT JOIN messages m ON t.id=m.topic_id GROUP BY t.id"
                        )
                    ]
                    if row["integrity"] != "ok":
                        report["issues"].append(group + "/" + path.name + " integrity failed")
            except sqlite3.Error as exc:
                row["error"] = type(exc).__name__
                report["issues"].append(group + "/" + path.name + " scan failed or timed out")
            report["storage"].append(row)
    report["ok"] = not report["issues"]
    report["metadata_is_storage_proof"] = False
    return report


def doctor():
    cfg = read(CONFIG / "host.json")
    issues = []
    approval = {}
    result = {
        "configuration_present": bool(cfg),
        "full_chain_accepted": False,
        "auto_start": False,
        "live_capture_qualified": False,
        "fixed_source_verified": False,
        "passive_evidence": {
            "factory_boot_ids": "UNAVAILABLE",
            "robot_app_image_identity": "UNAVAILABLE",
            "guard_identity_and_readiness": "UNAVAILABLE",
            "reader_abi_and_coverage": "UNQUALIFIED",
        },
    }
    if not isinstance(cfg, dict) or cfg.get("schema") not in LEGACY_HOST_SCHEMAS | {HOST_SCHEMA}:
        issues.append("missing or unknown host config schema")
    else:
        try:
            listen_config(cfg)
        except (TypeError, ValueError) as exc:
            issues.append(str(exc))
    try:
        approval = load_approval()
        verify_sources(approval)
        result["fixed_source_verified"] = True
    except (OSError, TypeError, ValueError, KeyError, RuntimeError) as exc:
        issues.append(f"Approved external sources unavailable: {exc}")
    if approval and isinstance(cfg, dict):
        qualified = approval["qualified"]
        result["expected_guard_sha256"] = qualified["guard_sha256"]
        result["expected_robot_app_image"] = qualified["robot_app_image"]
        if cfg.get("installed_sdk", qualified["sdk"]) != qualified["sdk"]:
            issues.append("Host SDK claim differs from independent approved baseline")
    result["data_collection_contract"] = data_collection_contract(approval)
    issues.append(
        "Live collection blocked: passive identity, ABI and direct capture coverage unqualified"
    )
    return {**result, "ok": False, "issues": issues}


def require_fixture():
    if os.environ.get("ROS_DOMAIN_ID") != "193" or os.environ.get("ROS_LOCALHOST_ONLY") != "1":
        raise SystemExit("Requires isolated localhost ROS domain 193")
    for name in ("SSH_AUTH_SOCK", "SSH_AGENT_PID", "GIT_SSH", "GIT_SSH_COMMAND"):
        os.environ.pop(name, None)


def mark_fixture_data():
    marker = DATA / "SIMULATION_ONLY.json"
    if not marker.exists() and any(DATA.rglob("*.db3")):
        raise SystemExit("Fixture requires separate test data")
    atomic(marker, {"simulation_only": True, "robot_connected": False, "not_training_data": True})


def recorder():
    require_fixture()
    mark_fixture_data()
    use_profile("recorder")
    from teleop_blackbox import main

    sys.argv = [
        "teleop_blackbox",
        "--root",
        str(DATA / "episodes"),
        "--project",
        str(ROOT / "model"),
        "--record-mode",
        "manual-b",
        "--camera-profile",
        "three-color",
        "--no-auto-export",
    ]
    main()


def restrict_web_jobs(console):
    start_job = console.start_job

    def raw_only(self, action, *args, **kwargs):
        if action != "check":
            raise ValueError("Replay and derived jobs require the separate offline workflow")
        return start_job(self, action, *args, **kwargs)

    console.start_job = raw_only


def web():
    require_fixture()
    host, port = listen_config(read(CONFIG / "host.json"))
    if not ipaddress.IPv4Address(host).is_loopback:
        raise SystemExit("Fixture web listener requires loopback")
    use_profile("web")
    # Original dashboard's remote status query is replaced with the supervisor's read-only snapshot.
    import cruzr_pico.native_dashboard_status as status

    status.read_robot_status = dict
    status.NativeStatusCache.__init__.__defaults__ = (status.read_robot_status, time.monotonic)
    from cruzr_pico.web import Console, serve

    restrict_web_jobs(Console)
    serve(DATA / "episodes", host, port)


def stop_children(children):
    deadline = time.monotonic() + CHILD_STOP_TIMEOUT
    try:
        for child in children:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        for child in children:
            try:
                child.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
    finally:
        children[:] = [child for child in children if child.poll() is None]


def write_status(value, supervisor_identity):
    if supervisor_identity is not None:
        value["supervisor_identity"] = supervisor_identity
    atomic(STATE, value)


def write_shutdown_state(phase, children, supervisor_identity=None):
    write_status(
        {
            "schema": SCHEMA,
            "phase": phase,
            "ready": False,
            "updated_wall_ns": time.time_ns(),
            "auto_start": False,
            "children": [child.pid for child in children],
        },
        supervisor_identity,
    )


def drain_children(phase, children, supervisor_identity):
    try:
        write_shutdown_state(phase, children, supervisor_identity)
    finally:
        stop_children(children)


def supervise(start_child=None, *, health_check, supervisor_identity=None):
    verify_sources()
    DATA.mkdir(exist_ok=True)
    (DATA / "episodes").mkdir(exist_ok=True)
    stopping = threading.Event()
    children = []
    if start_child is None:

        def start_child(role):
            return subprocess.Popen([sys.executable, "-B", __file__, role], start_new_session=True)

    for sig in [signal.SIGINT, signal.SIGTERM]:
        signal.signal(sig, lambda *_: stopping.set())
    result = {"ok": False, "issues": ["checking external dependencies"]}
    next_check = 0
    children_started_wall_ns = 0
    phase = "stopped"
    drain_attempted = False
    # Live mode is never used in isolation tests. Deployment performs read-only prerequisites only.
    try:
        while not stopping.is_set():
            if time.monotonic() >= next_check:
                try:
                    result = health_check()
                except Exception as e:
                    result = {
                        "ok": False,
                        "issues": ["dependency check failed: " + type(e).__name__],
                    }
                next_check = time.monotonic() + DEPENDENCY_CHECK_INTERVAL
            if stopping.is_set():
                break
            if result["ok"] and not children:
                drain_attempted = False
                children_started_wall_ns = time.time_ns()
                for role in ("recorder", "web"):
                    if stopping.is_set():
                        break
                    children.append(start_child(role))
            elif not result["ok"] and children:
                drain_attempted = True
                drain_children("dependency_draining", children, supervisor_identity)
                if children:
                    raise RuntimeError(
                        "Dependency loss: graceful stop incomplete; inspect session.json"
                    )
            dead = [p.returncode for p in children if p.poll() is not None]
            if dead:
                raise RuntimeError("data collection child exited: " + str(dead))
            record_status = read(DATA / "episodes/status.json")
            recorder_ready = bool(
                children
                and record_status.get("pid") == children[0].pid
                and children_started_wall_ns <= record_status.get("updated_wall_ns", 0)
                and 0 <= time.time_ns() - record_status.get("updated_wall_ns", 0) < 5_000_000_000
            )
            write_status(
                {
                    "schema": SCHEMA,
                    "updated_wall_ns": time.time_ns(),
                    "phase": "data_collection_standby_manual_Start_B"
                    if recorder_ready and result["ok"]
                    else "dependency_wait"
                    if not children
                    else "recorder_starting"
                    if result["ok"]
                    else "dependency_degraded",
                    "ready": bool(recorder_ready and result["ok"]),
                    "dependencies": result,
                    "recording": read(DATA / "episodes/status.json").get("recording", False),
                    "auto_start": False,
                    "children": [p.pid for p in children],
                    "profile": "isolated_fixture",
                    "readiness_scope": "processes and external prerequisites; "
                    "input/topic coverage and episode completeness are separate",
                    "raw_source_age_s": record_status.get("capture_age_s", {}),
                    "simulation_only": os.environ.get("CRUZR_DATA_COLLECTION_FIXTURE") == "1",
                },
                supervisor_identity,
            )
            stopping.wait(1)
    except BaseException:
        phase = "failed"
        raise
    finally:
        try:
            if children and not drain_attempted:
                drain_children("draining", children, supervisor_identity)
        finally:
            write_shutdown_state(
                "stop_incomplete" if children else phase, children, supervisor_identity
            )
    if children:
        raise RuntimeError("Graceful stop incomplete; preserve data and inspect session.json")


def fixture():
    require_fixture()
    mark_fixture_data()
    use_profile("recorder", fixture=True, verified_files=verify_sources()["recorder"])
    import tempfile

    import isolated_recording

    class FixtureProcesses:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        def Popen(self, args, *positional, **options):
            recorder_path = ROOT / "profiles/recorder/src/cruzr_pico/recording/teleop_blackbox.py"
            if args[:2] == [sys.executable, str(recorder_path)]:
                args = [sys.executable, "-B", __file__, "fixture-recorder", str(ROOT), *args[2:]]
            return subprocess.Popen(args, *positional, **options)

    isolated_recording.subprocess = FixtureProcesses()
    original = tempfile.mkdtemp

    def marked_temp(**kw):
        folder = original(dir=DATA, **kw)
        atomic(
            Path(folder) / "SIMULATION_ONLY.json",
            {"simulation_only": True, "robot_connected": False, "not_training_data": True},
        )
        return folder

    tempfile.mkdtemp = marked_temp
    isolated_recording.main()


def fixture_health():
    return {
        "ok": True,
        "simulation_only": True,
        "robot_connected": False,
        "issues": [],
        "source": "explicit isolated fixture, no external check claimed",
    }


DIRECT_TOPICS = {
    "/mc/actuator_state": "mc_state_msgs/msg/ActuatorState",
    "/ecat/left_grip/state": "ecat_task_msgs/msg/GripStatus",
    "/ecat/right_grip/state": "ecat_task_msgs/msg/GripStatus",
    "/tf_static": "tf2_msgs/msg/TFMessage",
    "/sensor/camera/stereo/color/raw": "shm_msgs/msg/Image2m",
    "/sensor/camera/wrist_left/color/raw": "shm_msgs/msg/Image1m",
    "/sensor/camera/wrist_right/color/raw": "shm_msgs/msg/Image1m",
}


def sample_direct_topics(node, spin_once, get_message, qos_for, *, seconds=3):
    rows = {
        topic: {"expected_type": expected, "advertised_types": [], "samples": 0}
        for topic, expected in DIRECT_TOPICS.items()
    }
    subscriptions = set()
    deadline = time.monotonic() + seconds

    def receive(payload, row):
        row["samples"] += 1
        if row["samples"] == 1:
            row["first_cdr_bytes"] = len(payload)
            row["first_cdr_sha256"] = hashlib.sha256(payload).hexdigest()

    while time.monotonic() < deadline:
        graph = dict(node.get_topic_names_and_types())
        for topic, row in rows.items():
            types = sorted(graph.get(topic, ()))
            row["advertised_types"] = types
            if topic in subscriptions or "error" in row or types != [row["expected_type"]]:
                continue
            try:
                node.create_subscription(
                    get_message(types[0]),
                    topic,
                    lambda data, row=row: receive(data, row),
                    qos_for(topic),
                    raw=True,
                )
                subscriptions.add(topic)
            except (AttributeError, ImportError, LookupError, RuntimeError, ValueError) as exc:
                row["error"] = type(exc).__name__
        spin_once(max(0, min(0.1, deadline - time.monotonic())))
    return {
        "simulation_only": True,
        "full_chain_accepted": False,
        "semantics_verified": False,
        "scope": "local subscriber CDR reception only; graph names do not prove publisher identity",
        "topics": rows,
    }


def direct_probe():
    require_fixture()
    import rclpy
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from rosidl_runtime_py.utilities import get_message

    def qos_for(topic):
        return QoSProfile(
            depth=4,
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.TRANSIENT_LOCAL
            if topic == "/tf_static"
            else DurabilityPolicy.VOLATILE,
        )

    rclpy.init(args=[])
    node = None
    try:
        node = rclpy.create_node(
            "sojourner_direct_probe", enable_rosout=False, start_parameter_services=False
        )
        return sample_direct_topics(
            node, lambda timeout: rclpy.spin_once(node, timeout_sec=timeout), get_message, qos_for
        )
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.shutdown()


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "supervise"
    if mode == "contract":
        print(json.dumps(data_collection_contract(), indent=2))
        return 0
    if mode == "inspect":
        if len(sys.argv) != 3:
            raise SystemExit("inspect requires a local finished episode directory")
        result = inspect_episode(sys.argv[2])
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 2
    if mode == "health":
        s = read(STATE)
        return (
            0
            if s.get("ready") is True
            and 0 <= time.time_ns() - s.get("updated_wall_ns", 0) < 10_000_000_000
            else 1
        )
    if mode == "doctor":
        result = doctor()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 2
    if mode == "verify":
        verify_sources()
        print("fixed source SHA256 verified")
        return 0
    if mode == "recorder":
        recorder()
    elif mode == "web":
        web()
    elif mode == "fixture":
        fixture()
    elif mode == "fixture-recorder":
        require_fixture()
        globals()["ROOT"] = Path(sys.argv[2]).resolve()
        use_profile("recorder")
        import teleop_blackbox

        sys.argv = [teleop_blackbox.__file__, *sys.argv[3:]]
        teleop_blackbox.main()
    elif mode == "fixture-supervise":
        require_fixture()
        mark_fixture_data()
        os.environ["CRUZR_DATA_COLLECTION_FIXTURE"] = "1"
        supervise(health_check=fixture_health)
    elif mode == "direct-probe":
        try:
            result = direct_probe()
        except (ImportError, OSError, RuntimeError) as exc:
            print(json.dumps({"simulation_only": True, "error": str(exc)}))
            return 2
        print(json.dumps(result, indent=2))
    elif mode == "supervise":
        result = doctor()
        write_shutdown_state("live_blocked", [])
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2
    else:
        raise SystemExit("unknown mode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
