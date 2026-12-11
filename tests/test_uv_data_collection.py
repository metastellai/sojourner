"""No hardware, Docker daemon, ROS installation or network is required by these fakes."""

import json
import subprocess
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from sojourner_data_collection import cli, context, process, runtime


def test_init_is_local_and_preserves_operator_config(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError("no process at init")))
    result = context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    assert not result["started"]
    assert not (tmp_path / "ssh").exists()
    assert (tmp_path / "config/dds.xml").is_file()
    cfg["operator_note"] = "keep this"
    context.atomic(tmp_path / "config/host.json", cfg)
    context.initialize(tmp_path)
    assert context.load(tmp_path)["operator_note"] == "keep this"


def test_missing_config_doctor_does_not_contact_anything(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError("no external query")))
    result = cli.doctor(tmp_path, external=True)
    assert not result["ok"]
    assert not result["external_queried"]


def test_unknown_sdk_and_missing_native_abi_cannot_look_ready(tmp_path, monkeypatch):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    cfg["installed_sdk"] = "0.4.1"
    context.atomic(tmp_path / "config/host.json", cfg)
    real_common = runtime.common

    def no_approval(root, cfg):
        module = real_common(root, cfg)
        module.load_approval = Mock(side_effect=FileNotFoundError("fixture"))
        return module

    monkeypatch.setattr(cli, "common", no_approval)
    result = cli.doctor(tmp_path, external=True)
    assert not result["ok"]
    assert result["data_collection_contract"]["target_sdk_ABI"] == "UNVERIFIED"
    assert not result["external_queried"]
    assert not result["live_capture_qualified"]


def test_ros_environment_does_not_inherit_unrelated_python_paths(tmp_path, monkeypatch):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    monkeypatch.setenv("PYTHONPATH", "/unreviewed/other-project")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/unreviewed/agent")
    env = context.environment(tmp_path, cfg)
    assert "/unreviewed" not in env["PYTHONPATH"]
    assert env["ROS_DOMAIN_ID"] == "193"
    assert env["ROS_LOCALHOST_ONLY"] == "1"
    assert env["CRUZR_DATA_COLLECTION_FIXTURE"] == "1"
    assert "SSH_AUTH_SOCK" not in env


def test_package_reuses_adapter_with_host_paths(tmp_path):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    module = runtime.common(tmp_path, cfg)
    assert module.CONFIG == tmp_path / "config"
    assert module.DATA == tmp_path / "data"
    assert module.ROOT == Path(cfg["bundle_root"])
    assert module.listen_config(cfg) == ("127.0.0.1", 8878)
    assert module.APPROVAL == Path("/etc/sojourner/approved-release.json")


def test_uv_and_adapter_contract_match(tmp_path, capsys):
    context.initialize(tmp_path)
    module = runtime.common(tmp_path, context.load(tmp_path))
    assert cli.main(["--root", str(tmp_path), "contract"]) == 0
    assert json.loads(capsys.readouterr().out) == module.data_collection_contract()


def test_uv_reads_previous_config_without_rewriting_it(tmp_path):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    cfg["schema"] = context.LEGACY_SCHEMA
    cfg["ssh_dir"] = "/unused/legacy/ssh"
    cfg["native_input_root"] = "/unused/legacy/native"
    context.atomic(tmp_path / "config/host.json", cfg)
    context.initialize(tmp_path)
    assert context.load(tmp_path) == cfg


def test_reused_pid_is_not_owned(tmp_path, monkeypatch):
    (tmp_path / "run").mkdir()
    old = {
        "pid": 7,
        "boot_id": "fixture",
        "start_ticks": "10",
        "argv": [
            "python",
            "-m",
            "sojourner_data_collection.worker",
            "--root",
            str(tmp_path),
            "--role",
            "supervisor",
        ],
    }
    context.atomic(tmp_path / "run/process.json", old)
    monkeypatch.setattr(process, "identity", lambda _: {**old, "start_ticks": "20"})
    assert process.owned(tmp_path) is None
    monkeypatch.setattr(process, "identity", lambda _: old)
    assert process.owned(tmp_path) == old


def test_stop_without_matching_identity_never_signals(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "owned", lambda _: None)
    signal = Mock(side_effect=AssertionError("unrelated process must not be signalled"))
    monkeypatch.setattr(process.os, "pidfd_open", signal, raising=False)
    assert cli.main(["--root", str(tmp_path), "stop"]) == 0
    signal.assert_not_called()
    assert "stopped or absent" in capsys.readouterr().out


@pytest.mark.parametrize(
    "case, expected_ready, expected_bound, expected_fresh",
    [
        ("current", True, True, True),
        ("old-boot", False, False, True),
        ("old-pid", False, False, True),
        ("old-start-ticks", False, False, True),
        ("boolean-pid", False, False, True),
        ("legacy-unbound", False, False, True),
        ("legacy-schema", False, False, True),
        ("no-first-report", False, False, False),
        ("no-owner", False, False, True),
        ("stale", False, True, False),
        ("future", False, True, False),
        ("invalid-timestamp", False, True, False),
        ("unready", False, True, True),
    ],
)
def test_status_ready_requires_current_supervisor_report(
    tmp_path, monkeypatch, capsys, case, expected_ready, expected_bound, expected_fresh
):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    module = runtime.common(tmp_path, cfg)
    current = {"pid": 1, "boot_id": "boot", "start_ticks": "101", "argv": ["internal"]}
    reported = process.status_identity(current)
    value = {
        "schema": module.SCHEMA,
        "phase": "data_collection_standby_manual_Start_B",
        "ready": True,
        "updated_wall_ns": time.time_ns(),
        "supervisor_identity": reported,
    }
    if case == "old-boot":
        reported["boot_id"] = "old"
    elif case == "old-pid":
        reported["pid"] = 9
    elif case == "old-start-ticks":
        reported["start_ticks"] = "100"
    elif case == "boolean-pid":
        reported["pid"] = True
    elif case == "legacy-unbound":
        del value["supervisor_identity"]
    elif case == "legacy-schema":
        value["schema"] = "cruzr_docker_data_collection_v1"
    elif case == "stale":
        value["updated_wall_ns"] -= 11_000_000_000
    elif case == "future":
        value["updated_wall_ns"] += 11_000_000_000
    elif case == "invalid-timestamp":
        value["updated_wall_ns"] = "invalid"
    elif case == "unready":
        value["ready"] = False

    if case != "no-first-report":
        context.atomic(module.STATE, value)
    monkeypatch.setattr(cli, "owned", lambda _: None if case == "no-owner" else current)
    assert cli.main(["--root", str(tmp_path), "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["ready"] is expected_ready
    assert status["status_matches_supervisor"] is expected_bound
    assert status["status_fresh"] is expected_fresh
    if not expected_bound and case != "no-owner":
        assert status["phase"] == "awaiting_supervisor_status"


def test_uv_run_blocks_without_any_exec(tmp_path, monkeypatch, capsys):
    context.initialize(tmp_path)
    execve = Mock(side_effect=AssertionError("live worker must never launch"))
    monkeypatch.setattr(cli.os, "execve", execve)
    assert cli.main(["--root", str(tmp_path), "run"]) == 2
    assert not json.loads(capsys.readouterr().out)["live_capture_qualified"]
    execve.assert_not_called()
