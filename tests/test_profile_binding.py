"""Manifest pinning and process cleanup with offline inputs."""

import hashlib
import importlib
import json
import os
import select
import signal
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

DEPLOY = Path(__file__).resolve().parents[1] / "deploy/docker_data_collection"
spec = importlib.util.spec_from_file_location("binding_adapter", DEPLOY / "launcher.py")
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def profile(tmp_path):
    folder = tmp_path / "profile"
    pkg = folder / "src/cruzr_pico"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "web.py").write_text("IDENTITY = 'pinned-web'\n")
    release = folder / "release.json"
    release.write_text('{"version":1}')
    files = {
        path.relative_to(folder).as_posix(): {"sha256": digest(path.read_bytes())}
        for path in pkg.iterdir()
    }
    origin = folder / "SOURCE_ORIGIN.json"
    origin.write_text(
        json.dumps(
            {
                "files": files,
                "manifest_name": release.name,
                "online_manifest_sha256": digest(release.read_bytes()),
            }
        )
    )
    return folder, {"origin_sha256": digest(origin.read_bytes())}


@pytest.mark.parametrize("change", ["changed_source", "new_manifest", "extra", "symlink"])
def test_profile_rejects_changes(profile, change):
    folder, pin = profile
    web = folder / "src/cruzr_pico/web.py"
    if change == "changed_source":
        web.write_text("IDENTITY = 'tampered'\n")
    elif change == "new_manifest":
        web.write_text("IDENTITY = 'another-release'\n")
        origin = folder / "SOURCE_ORIGIN.json"
        manifest = json.loads(origin.read_text())
        manifest["files"]["src/cruzr_pico/web.py"]["sha256"] = digest(web.read_bytes())
        origin.write_text(json.dumps(manifest))
    elif change == "extra":
        web.with_suffix(".so").write_bytes(b"synthetic")
    else:
        payload = folder.parent / "web.py"
        web.rename(payload)
        web.symlink_to(payload)
    with pytest.raises(RuntimeError):
        adapter.verify_profile(folder, pin["origin_sha256"])


def test_import_uses_verified_origin_even_with_same_name_on_search_path(profile, tmp_path):
    folder, pin = profile
    shadow = tmp_path / "shadow/cruzr_pico"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text("raise RuntimeError('shadow import')\n")
    code = """
import importlib.util, pathlib, sys
spec = importlib.util.spec_from_file_location("adapter", sys.argv[1])
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
folder = pathlib.Path(sys.argv[2])
sys.path.insert(0, sys.argv[4])
files = adapter.verify_profile(folder, sys.argv[3])
sys.meta_path.insert(0, adapter.ProfileImports(folder, files))
import cruzr_pico.web
assert pathlib.Path(cruzr_pico.web.__file__) == folder / "src/cruzr_pico/web.py"
assert cruzr_pico.web.IDENTITY == "pinned-web"
"""
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            code,
            str(DEPLOY / "launcher.py"),
            str(folder),
            pin["origin_sha256"],
            str(shadow.parent),
        ],
        check=True,
    )


def test_second_spawn_failure_reaps_first_and_marks_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(adapter, "verify_sources", lambda: None)

    monkeypatch.setattr(adapter, "DATA", tmp_path)
    monkeypatch.setattr(adapter, "STATE", tmp_path / "status.json")
    child = None

    def spawn(role):
        nonlocal child
        if role == "web":
            raise OSError("synthetic second spawn failure")
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            start_new_session=True,
        )
        return child

    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with pytest.raises(OSError, match="second spawn"):
            adapter.supervise(spawn, health_check=lambda: {"ok": True})
        assert child.poll() == -signal.SIGTERM
        assert adapter.read(adapter.STATE)["phase"] == "failed"
        assert adapter.read(adapter.STATE)["ready"] is False
        assert adapter.read(adapter.STATE)["children"] == []
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        if child and child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()


def test_web_defaults_and_external_acknowledgement():
    assert adapter.listen_config({}) == ("127.0.0.1", 8878)
    with pytest.raises(ValueError, match="authorized"):
        adapter.listen_config({"web_host": "0.0.0.0"})
    assert adapter.listen_config(
        {"web_host": "192.0.2.1", "web_external_access_approved": True}
    ) == ("192.0.2.1", 8878)


def test_dependency_loss_drains_without_touching_existing_data(tmp_path, monkeypatch):
    verify = Mock()
    data = tmp_path / "episodes"
    data.mkdir()
    session = data / "session.json"
    session.write_text('{"phase":"recording","data_complete":false}')
    monkeypatch.setattr(adapter, "verify_sources", verify)
    monkeypatch.setattr(adapter, "DATA", tmp_path)
    monkeypatch.setattr(adapter, "STATE", tmp_path / "status.json")
    monkeypatch.setattr(adapter, "DEPENDENCY_CHECK_INTERVAL", 0)
    calls = iter((True, False, False))
    states = []
    processes = []

    def doctor():
        ready = next(calls)
        if len(states) == 3:
            os.kill(os.getpid(), signal.SIGTERM)
        return {"ok": ready}

    def start(role):
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
        )
        processes.append(child)
        return child

    monkeypatch.setattr(adapter, "atomic", lambda _path, value: states.append(value))
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        adapter.supervise(start, health_check=doctor)
        verify.assert_called_once_with()
        assert [item["phase"] for item in states] == [
            "recorder_starting",
            "dependency_draining",
            "dependency_wait",
            "stopped",
        ]
        assert len(processes) == 2 and all(p.poll() == -signal.SIGTERM for p in processes)
        assert session.read_text() == '{"phase":"recording","data_complete":false}'
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        for child in processes:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


def test_dependency_timeout_signals_once_and_reports_only_survivors(tmp_path, monkeypatch):
    monkeypatch.setattr(adapter, "verify_sources", lambda: None)
    monkeypatch.setattr(adapter, "DATA", tmp_path)
    monkeypatch.setattr(adapter, "STATE", tmp_path / "status.json")
    monkeypatch.setattr(adapter, "DEPENDENCY_CHECK_INTERVAL", 0)
    monkeypatch.setattr(adapter, "CHILD_STOP_TIMEOUT", 0.15)
    checks = iter((True, False))

    processes = []
    signals = []
    waits = []
    states = []
    killpg = os.killpg
    atomic = adapter.atomic

    def send(pid, sig):
        signals.append((pid, sig))
        killpg(pid, sig)

    def write(path, value):
        states.append(value)
        atomic(path, value)

    def start(role):
        setup = "signal.signal(signal.SIGTERM, signal.SIG_IGN); " if role == "recorder" else ""
        child = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                "import signal, time; " + setup + "print('started'); time.sleep(60)",
            ],
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        processes.append(child)
        assert select.select([child.stdout], [], [], 5)[0]
        assert child.stdout.readline() == b"started\n"
        wait = child.wait

        def tracked_wait(timeout=None):
            waits.append((child.pid, timeout))
            return wait(timeout=timeout)

        monkeypatch.setattr(child, "wait", tracked_wait)
        return child

    monkeypatch.setattr(adapter.os, "killpg", send)
    monkeypatch.setattr(adapter, "atomic", write)
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with pytest.raises(RuntimeError, match="Dependency loss: graceful stop incomplete"):
            adapter.supervise(start, health_check=lambda: {"ok": next(checks)})

        recorder, web = processes
        assert signals == [(recorder.pid, signal.SIGTERM), (web.pid, signal.SIGTERM)]
        assert [pid for pid, _ in waits] == [recorder.pid, web.pid]
        assert 0 < waits[0][1] <= adapter.CHILD_STOP_TIMEOUT
        assert waits[1][1] == 0
        assert recorder.poll() is None and web.poll() == -signal.SIGTERM
        assert [item["phase"] for item in states] == [
            "recorder_starting",
            "dependency_draining",
            "stop_incomplete",
        ]
        final = adapter.read(adapter.STATE)
        assert final["ready"] is False and final["children"] == [recorder.pid]
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        for child in processes:
            if child.poll() is None:
                killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
            child.stdout.close()


def test_import_rehashes_loaded_python_bytes(profile):
    folder, pin = profile
    files = adapter.verify_profile(folder, pin["origin_sha256"])
    finder = adapter.ProfileImports(folder, files)
    spec = finder.find_spec("cruzr_pico.web")
    (folder / "src/cruzr_pico/web.py").write_text("synthetic tamper after scan")
    with pytest.raises(RuntimeError, match="Source identity differs"):
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
