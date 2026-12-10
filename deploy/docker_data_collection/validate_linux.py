#!/usr/bin/env python3
"""Isolated integration without live Compose, host network, devices or credentials."""

import argparse
import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import time
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--work", type=Path, required=True)
p.add_argument("--image", required=True)
a = p.parse_args()
W = a.work.resolve()
E = W / "evidence"
E.mkdir(exist_ok=True)
A = W / "artifacts"
A.mkdir(exist_ok=True)
DATA = W / ("test-data-final-" + time.strftime("%H%M%S"))
DATA.mkdir(exist_ok=True)
results = []


def sha(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(8 * 1024**2), b""):
            h.update(b)
    return h.hexdigest()


def run(label, cmd, timeout=120, allowed_rc=(0,)):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    d = {
        "name": label,
        "command": cmd,
        "rc": r.returncode,
        "stdout": r.stdout,
        "stderr": r.stderr,
        "passed": r.returncode in allowed_rc,
    }
    (E / (label + ".json")).write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    results.append(d)
    (E / "integration_progress.json").write_text(
        json.dumps({"latest": label, "passed": d["passed"], "completed": len(results)}, indent=2)
        + "\n"
    )
    if not d["passed"]:
        raise RuntimeError(label + ": " + r.stderr[-1200:] + r.stdout[-1200:])
    return r.stdout.strip()


def hashes():
    return {str(p.relative_to(DATA)): sha(p) for p in DATA.rglob("*.db3")}


def image_run(mode):
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--ipc",
        "private",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,size=128m,mode=1777",
        "--pids-limit",
        "256",
        "--memory",
        "2g",
        "--cpus",
        "2",
        "-e",
        "ROS_DOMAIN_ID=193",
        "-e",
        "ROS_LOCALHOST_ONLY=1",
        "-e",
        "FASTRTPS_DEFAULT_PROFILES_FILE=/opt/data-collection/fixture_dds.xml",
        "-v",
        str(DATA) + ":/data",
        a.image,
        mode,
    ]


env = os.environ.copy()
env.update(DATA_COLLECTION_IMAGE=a.image, DATA_COLLECTION_TEST_DATA_DIR=str(DATA))
override = W / "compose.test-only.yaml"


def compose(*args):
    return [
        "docker",
        "compose",
        "-p",
        "cruzr-portable-isolation-final",
        "-f",
        str(W / "context/compose.fixture.yaml"),
        "-f",
        str(override),
        *args,
    ]


def c_run(label, *args):
    r = subprocess.run(compose(*args), env=env, capture_output=True, text=True, timeout=120)
    d = {
        "name": label,
        "command": compose(*args),
        "rc": r.returncode,
        "stdout": r.stdout,
        "stderr": r.stderr,
        "passed": r.returncode == 0,
    }
    (E / (label + ".json")).write_text(json.dumps(d, indent=2) + "\n")
    results.append(d)
    if r.returncode:
        raise RuntimeError(label + ": " + r.stderr[-1500:])
    return r.stdout.strip()


def wait_status(predicate, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            d = json.loads((DATA / "portable-status.json").read_text())
            if predicate(d):
                return d
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise RuntimeError("status timeout: " + (DATA / "portable-status.json").read_text())


try:
    identity = json.loads(run("image_identity", ["docker", "image", "inspect", a.image]))[0]
    export = A / "cruzr-data-collection-host.docker.tar.gz"
    run(
        "offline_export",
        [
            "bash",
            "-o",
            "pipefail",
            "-c",
            "docker save " + shlex.quote(a.image) + " | gzip -1 > " + shlex.quote(str(export)),
        ],
        timeout=300,
    )
    run("remove_release_before_import", ["docker", "image", "rm", a.image])
    run("assert_release_absent", ["docker", "image", "inspect", a.image], allowed_rc=(1,))
    run("clean_offline_import", ["docker", "load", "-i", str(export)], timeout=180)
    loaded = json.loads(run("loaded_identity", ["docker", "image", "inspect", a.image]))[0]
    assert loaded["Id"] == identity["Id"], "import changed image ID"
    run("loaded_source_verification", image_run("verify"))
    run("B_recording_fixture", image_run("fixture"), timeout=130)
    sessions = list(DATA.glob("cruzr-pico-isolated-*/teleop_*/session.json"))
    assert len(sessions) == 4, len(sessions)
    for f in sessions:
        assert (f.parent.parent / "SIMULATION_ONLY.json").is_file()
    db_checks = []
    for f in DATA.rglob("*.db3"):
        with sqlite3.connect("file:" + str(f) + "?mode=ro&immutable=1", uri=True) as c:
            check = c.execute("PRAGMA quick_check").fetchone()
            count = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        assert check == ("ok",)
        db_checks.append({"path": str(f.relative_to(DATA)), "quick_check": "ok", "messages": count})
    before = hashes()
    assert before, "no raw SQLite produced"
    override.write_text("services:\n  data-collection:\n    command: [supervise]\n")
    c_run("unconfigured_clean_start", "up", "-d", "--no-build")
    s = wait_status(lambda d: d["phase"] == "dependency_wait")
    assert not s["ready"]
    cid = c_run("first_container_identity", "ps", "-q", "data-collection")
    inspection = json.loads(run("isolated_container_config", ["docker", "inspect", cid]))[0]
    assert (
        inspection["HostConfig"]["NetworkMode"] == "none"
        and inspection["HostConfig"]["PidMode"] != "host"
    )
    c_run("repeat_up", "up", "-d", "--no-build")
    assert c_run("repeated_container_identity", "ps", "-q", "data-collection") == cid
    c_run("normal_stop_unconfigured", "down", "--timeout", "90")
    override.write_text("services:\n  data-collection:\n    command: [fixture-supervise]\n")
    c_run("simulated_dependencies_start", "up", "-d", "--no-build")
    s = wait_status(lambda d: d.get("ready") is True and d.get("simulation_only") is True)
    cid = c_run("simulated_cid", "ps", "-q", "data-collection")
    run(
        "web_read_only_status",
        [
            "docker",
            "exec",
            cid,
            "/usr/bin/python3",
            "-c",
            "import json,urllib.request;d=json.load(urllib.request.urlopen('http://127.0.0.1:8878/api/status'));print(json.dumps(d))",
        ],
    )
    (E / "simulated_standby_status.json").write_text(json.dumps(s, indent=2) + "\n")
    c_run("graceful_compose_stop", "down", "--timeout", "90")
    s = wait_status(lambda d: d["phase"] == "stopped")
    assert hashes() == before, "finished raw data changed on stop"
    c_run("container_rebuild_from_same_image", "up", "-d", "--force-recreate", "--no-build")
    s = wait_status(lambda d: d.get("ready") and d.get("simulation_only"))
    assert c_run("recreated_container_identity", "ps", "-q", "data-collection") != cid
    assert hashes() == before, "raw data did not persist"
    c_run("graceful_recreated_stop", "down", "--timeout", "90")
    result = {
        "passed": True,
        "image_id": loaded["Id"],
        "repo_tags": loaded["RepoTags"],
        "platform": loaded["Os"] + "/" + loaded["Architecture"],
        "image_archive": str(export),
        "image_archive_bytes": export.stat().st_size,
        "image_archive_sha256": sha(export),
        "clean_import": "release tag/image absent before docker load; full exported image, "
        "fresh containers and test data; shared authorized Docker daemon, "
        "not a newly installed host",
        "fixture_sessions": len(sessions),
        "sqlite": db_checks,
        "persistent_raw_sha256": before,
        "repeat_up_same_container": True,
        "recreated_container_changed": True,
        "normal_stop_state": "stopped",
        "external_connections": 0,
        "real_robot_writes": 0,
        "live_compose_executed": False,
        "host_services_enabled": False,
        "simulation_only": True,
        "commands_passed": len(results),
    }
    (E / "INTEGRATION_RESULT.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(result, ensure_ascii=False), flush=True)
except BaseException as e:
    (E / "INTEGRATION_RESULT.json").write_text(
        json.dumps({"passed": False, "error": str(e), "commands_completed": len(results)}, indent=2)
        + "\n"
    )
    try:
        c_run("failed_test_logs", "logs", "--tail", "100")
    except Exception:
        pass
    try:
        c_run("failed_test_cleanup", "down", "--timeout", "90")
    except Exception:
        pass
    raise
