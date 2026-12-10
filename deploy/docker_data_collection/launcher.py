"""Packaging adapter for the pinned production recorder. No control publisher or auto Start."""

import hashlib
import importlib.machinery
import importlib.util
import ipaddress
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path("/opt/data-collection")
CONFIG = Path("/config")
LOCK = Path(__file__).with_name("external-inputs.lock.json")
HOST_SCHEMA = "sojourner_data_collection_host_v1"
LEGACY_HOST_SCHEMAS = {"cruzr_portable_host_v1", "sojourner_uv_data_collection_v1"}
DATA = Path("/data")
STATE = DATA / "portable-status.json"
REC = ROOT / "profiles/recorder"
WEB = ROOT / "profiles/web"
NATIVE = ROOT / "native_p6000"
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


def ssh(host, code):
    p = subprocess.run(
        [
            "ssh",
            "-n",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=4",
            host,
            "python3 -c " + __import__("shlex").quote(code),
        ],
        capture_output=True,
        text=True,
        timeout=12,
    )
    if p.returncode:
        raise RuntimeError("external SSH read failed: " + host)
    return json.loads(p.stdout)


def checked_bytes(path, expected):
    if path.is_symlink() or not path.is_file() or path.resolve() != path:
        raise RuntimeError(f"Not a regular file at the authorized path: {path}")
    contents = path.read_bytes()
    if hashlib.sha256(contents).hexdigest() != expected:
        raise RuntimeError(f"Source identity differs: {path}")
    return contents


def verify_profile(folder, pin):
    origin = folder / "SOURCE_ORIGIN.json"
    spec = json.loads(checked_bytes(origin, pin["origin_sha256"]))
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


def verify_bundle(root, folders=None, model=None):
    lock = json.loads(LOCK.read_text())
    checked_bytes(model or root / "model/cruzr_s2_v1.urdf", lock["canonical_urdf_sha256"])
    return {
        label: verify_profile(
            folders[label] if folders is not None else root / pin["bundle_path"], pin
        )
        for label, pin in lock["profiles"].items()
    }


def verify_sources():
    return verify_bundle(ROOT)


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


def use_profile(label, *, fixture=False):
    folder = ROOT / ("profiles/" + label)
    finder = ProfileImports(folder, verify_sources()[label], fixture=fixture)
    for current in sys.meta_path:
        # A native worker can call the adapter after mapping its input root.
        if isinstance(current, ProfileImports):
            if current.modules == finder.modules:
                return
            raise RuntimeError("Cannot switch external profile in an existing process")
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


def data_collection_contract():
    """One source for Docker/uv; a contract is not a live acceptance receipt."""
    return {
        "schema": "sojourner_data_collection_contract_v1",
        "profile": "native_raw_manual_b",
        "recorder_source_sha256": (
            "d26aa2de8124e82a2a6ee45407f78e1d853385e44ff977da4f7817b61e5e6aa1"
        ),
        "qualified_adapter_baseline": "0.3.0",
        "observed_vendor_runtime": "0.4.0",
        "observed_runtime_ABI": "UNVERIFIED",
        "target_sdk": "0.4.1",
        "target_sdk_ABI": "UNVERIFIED",
        "runtime_to_sdk_version_mapping": "UNVERIFIED",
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


def guard_process_id(record, pid_key):
    pid = record.get(pid_key)
    ticks = record.get("start_ticks")
    # The guard writes Linux pid_t and unsigned 64-bit /proc ticks as JSON integers.
    if type(pid) is int and 0 < pid < 2**31 and type(ticks) is int and 0 < ticks < 2**64:
        return pid, ticks
    return None


def doctor():
    cfg = read(CONFIG / "host.json")
    issues = []
    result = {
        "configuration_present": bool(cfg),
        "data_collection_contract": data_collection_contract(),
        "full_chain_accepted": False,
        "target_sdk": "0.4.1",
        "target_sdk_compatibility": "UNVERIFIED",
        "production_control": "vendor_so/manipulation_controller",
        "auto_start": False,
    }
    if not cfg:
        return {"ok": False, "issues": ["config/host.json missing"], **result}
    if cfg.get("schema") not in LEGACY_HOST_SCHEMAS | {HOST_SCHEMA}:
        return {"ok": False, "issues": ["unknown host config schema"], **result}
    if cfg.get("installed_sdk") != "0.3.0":
        issues.append(
            "unverified_vendor_ABI: current pinned profile supports only audited 0.3.0; "
            "0.4.1 must be qualified separately"
        )
    try:
        listen_config(cfg)
    except (TypeError, ValueError) as exc:
        issues.append(str(exc))
    if issues:
        return {**result, "ok": False, "issues": issues}
    try:
        verify_sources()
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        return {**result, "ok": False, "issues": [f"Invalid external sources: {exc}"]}
    # No native_session import, ROSA client, service call, docker start, or remote write.
    code = """import json,subprocess,hashlib,time;from pathlib import Path
app='walker-motion.manipulation_robot_app-1'
p=subprocess.run(['docker','inspect',app,'--format','{{json .State}}'],
                 capture_output=True,text=True)
g=Path('/tmp/cruzr_native_motion_guard/status.json');i=Path('/tmp/cruzr_native_motion_guard/identity.json')
def read(p):
 try:return json.loads(p.read_text())
 except (OSError,ValueError):return {}
image=subprocess.run(['docker','inspect',app,'--format','{{.Config.Image}}'],
                     capture_output=True,text=True).stdout.strip()
print(json.dumps({'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                  'now_monotonic_ns':time.monotonic_ns(),
                  'app':json.loads(p.stdout) if p.returncode==0 else {},
                  'image':image,'guard':read(g),'identity':read(i)}))"""
    try:
        motion = ssh("walker@192.168.11.2", code)
        result["motion"] = motion
        if motion.get("image", "").rsplit(":", 1)[-1] != "v0.3.0":
            issues.append("external factory image version not the audited 0.3.0")
        guard = motion["guard"]
        identity = motion["identity"]
        if not isinstance(guard, dict) or not isinstance(identity, dict):
            raise ValueError("invalid guard records")
        guard_process = guard_process_id(guard, "pid")
        expected_process = guard_process_id(identity, "namespace_pid")
        age = motion["now_monotonic_ns"] - guard.get("monotonic_ns", 0)
        if not motion["app"].get("Running"):
            issues.append("external robot_app not running")
        if (
            identity.get("boot_id") != motion["boot_id"]
            or identity.get("runtime_guard_sha256")
            != "ea3e4530dc687563e634888a3c242a7075f955a804fcfad3193512bd55cbac4d"
        ):
            issues.append(
                "external current-boot/guard release identity differs from audited ac013b profile"
            )
        if not (
            0 <= age < 1_000_000_000
            and guard.get("writer_ready") is True
            and guard_process is not None
            and expected_process is not None
            and guard_process == expected_process
        ):
            issues.append("external guarded writer identity/readiness unverified")
        if guard.get("fault") is True:
            issues.append("external guard reports fault; no clearing attempted")
        result["vision"] = ssh(
            "walker@192.168.11.3",
            "import json;from pathlib import Path;"
            "print(json.dumps({'boot_id':"
            "Path('/proc/sys/kernel/random/boot_id').read_text().strip()}))",
        )
        attestation = read(CONFIG / "external-readiness.json")
        result["factory_self_check_evidence"] = attestation
        if not (
            attestation.get("schema") == "cruzr_external_factory_confirmation_v1"
            and attestation.get("verification_method") == "operator_factory_UI_confirmation"
            and attestation.get("self_check") == "passed"
            and attestation.get("motion_boot_id") == motion["boot_id"]
            and attestation.get("vision_boot_id") == result["vision"]["boot_id"]
        ):
            issues.append(
                "factory self-check not confirmed for the current board boots; "
                "SSH alone is not a pass"
            )
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        issues.append("external board evidence unavailable")
    try:
        source = input_guard_status()
        result["input_source_id"] = source["source_id"]
        age = time.monotonic_ns() - source["updated_monotonic_ns"]
        if not 0 <= age < 2_000_000_000:
            issues.append("host guarded input backend status stale")
    except (ImportError, OSError, ValueError, KeyError, TypeError):
        issues.append("host guarded input backend identity unavailable")
    return {**result, "ok": not issues, "issues": issues}


INPUT_ROOT = Path("/host-native")


def input_guard_status():
    use_profile("recorder")
    from input_channel import guard_status

    return guard_status(INPUT_ROOT)


def readonly_reader_adapter():
    import native_reader_deploy as deploy

    def check():
        spec = read(REC / "src/cruzr_pico/recording/native_reader_manifest.json")
        deploy.validate_manifest_sources(spec)
        for host, entry in spec["hosts"].items():
            path = deploy.runtime_binary(entry)
            expected = entry["binary_sha256"]
            ans = ssh(
                host,
                "import json,hashlib;from pathlib import Path;"
                'print(json.dumps({"sha256":hashlib.sha256(Path('
                + repr(path)
                + ").read_bytes()).hexdigest()}))",
            )
            if ans.get("sha256") != expected:
                raise RuntimeError("preinstalled reader differs; auto-restore disabled")
        return spec

    def launch(entry, inner):
        path = deploy.runtime_binary(entry)
        return (
            "import os,hashlib;from pathlib import Path\nassert hashlib.sha256(Path("
            + repr(path)
            + ").read_bytes()).hexdigest()=="
            + repr(entry["binary_sha256"])
            + "\nos.execvp('docker',['docker','exec','-i','walker-ros.ros2-1','bash','-lc',"
            + repr(inner)
            + "])"
        )

    deploy.prepare_readers = check
    deploy.launch_code = launch
    return check


def recorder():
    use_profile("recorder")
    from input_channel import guard_status

    guard_status.__defaults__ = (INPUT_ROOT,)
    readonly_reader_adapter()
    import teleop_blackbox

    class RawOnlyProcesses:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        def Popen(self, args, *a, **kw):
            if "/home/ubuntu/miaoyi/cruzr_native_replay/upper22_gateway.py" in args:
                print(
                    json.dumps(
                        {
                            "event": "portable_raw_only",
                            "derived_preview": "not_launched",
                            "reason": "offline export is a separate host workflow",
                        }
                    ),
                    flush=True,
                )
                return None
            return subprocess.Popen(args, *a, **kw)

    teleop_blackbox.subprocess = RawOnlyProcesses()
    original_identity = teleop_blackbox.identity_snapshot

    def mapped_identity(project):
        value = original_identity(project)
        model = ROOT / "model/cruzr_s2_v1.urdf"
        value["model"] = {
            "resolved_path": str(model),
            "sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
        }
        value["portable_adapter"] = {
            "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "raw_only": True,
            "model_role": "unchanged canonical URDF identity, no IK/FK or reference reset",
        }
        return value

    teleop_blackbox.identity_snapshot = mapped_identity
    # Source remains byte-identical. Adapter adds no trigger, publisher or mode switch.
    sys.argv = [
        "teleop_blackbox",
        "--root",
        str(DATA / "episodes"),
        "--project",
        str(ROOT / "model"),
        "--record-mode",
        "manual-b",
        "--keep",
        "0",
        "--camera-profile",
        "three-color",
        "--live-pico-new",
        "--no-auto-export",
        "--dataset-python",
        "/usr/bin/python3",
    ]
    teleop_blackbox.main()


def restrict_web_jobs(console):
    start_job = console.start_job

    def raw_only(self, action, *args, **kwargs):
        if action != "check":
            raise ValueError("Replay and derived jobs require the separate offline workflow")
        return start_job(self, action, *args, **kwargs)

    console.start_job = raw_only


def web():
    use_profile("web")
    # Original dashboard's remote status query is replaced with the supervisor's read-only snapshot.
    import cruzr_pico.native_dashboard_status as status

    status.read_robot_status = lambda: (
        read(STATE).get("dependencies", {}).get("motion", {}).get("guard", {})
    )
    status.NativeStatusCache.__init__.__defaults__ = (status.read_robot_status, time.monotonic)
    from cruzr_pico.web import Console, serve

    restrict_web_jobs(Console)
    serve(DATA / "episodes", *listen_config(read(CONFIG / "host.json")))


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


def supervise(start_child=None, *, supervisor_identity=None):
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
                    result = doctor()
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
                    "profile": "recorder_d26aa2de_web_eae99338",
                    "readiness_scope": "processes and external prerequisites; "
                    "input/topic coverage and episode completeness are separate",
                    "raw_source_age_s": record_status.get("capture_age_s", {}),
                    "target_sdk_compatibility": "UNVERIFIED",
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
    if os.environ.get("ROS_DOMAIN_ID") != "193" or os.environ.get("ROS_LOCALHOST_ONLY") != "1":
        raise SystemExit("fixture requires isolated localhost domain193")
    use_profile("recorder", fixture=True)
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
        if os.environ.get("ROS_DOMAIN_ID") != "193" or os.environ.get("ROS_LOCALHOST_ONLY") != "1":
            raise SystemExit("fixture recorder requires isolated localhost domain193")
        globals()["ROOT"] = Path(sys.argv[2]).resolve()
        use_profile("recorder")
        import teleop_blackbox

        sys.argv = [teleop_blackbox.__file__, *sys.argv[3:]]
        teleop_blackbox.main()
    elif mode == "fixture-supervise":
        if os.environ.get("ROS_DOMAIN_ID") != "193" or os.environ.get("ROS_LOCALHOST_ONLY") != "1":
            raise SystemExit("simulation standby requires isolated localhost domain193")
        os.environ["CRUZR_DATA_COLLECTION_FIXTURE"] = "1"
        globals()["doctor"] = lambda: {
            "ok": True,
            "simulation_only": True,
            "robot_connected": False,
            "issues": [],
            "source": "explicit fixture, no external check claimed",
        }
        supervise()
    elif mode == "supervise":
        supervise()
    else:
        raise SystemExit("unknown mode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
