"""No hardware, Docker daemon, ROS installation or network is required by these fakes."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from sojourner_data_collection import cli, context, process, runtime


def test_init_is_local_and_preserves_operator_config(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError("no process at init")))
    result = context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    assert not result["started"]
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
    fake = SimpleNamespace(
        verify_sources=lambda: True,
        doctor=Mock(),
        data_collection_contract=lambda: {},
        listen_config=lambda cfg: ("127.0.0.1", 8878),
    )
    monkeypatch.setattr(cli, "common", lambda *_: fake)
    result = cli.doctor(tmp_path, external=True)
    assert not result["ok"]
    assert result["target_sdk_ABI"] == "UNVERIFIED"
    fake.doctor.assert_not_called()


def test_ros_environment_does_not_inherit_unrelated_python_paths(tmp_path, monkeypatch):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    monkeypatch.setenv("PYTHONPATH", "/unreviewed/other-project")
    env = context.environment(tmp_path, cfg)
    assert "/unreviewed" not in env["PYTHONPATH"]
    assert env["ROS_DOMAIN_ID"] == "0"
    assert env["ROS_LOCALHOST_ONLY"] == "0"
    fixture = context.environment(tmp_path, cfg, fixture=True)
    assert fixture["ROS_DOMAIN_ID"] == "193" and fixture["ROS_LOCALHOST_ONLY"] == "1"
    assert fixture["CRUZR_DATA_COLLECTION_FIXTURE"] == "1"


def test_package_reuses_adapter_with_host_paths(tmp_path):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    module = runtime.common(tmp_path, cfg)
    assert module.CONFIG == tmp_path / "config"
    assert module.DATA == tmp_path / "data"
    assert module.ROOT == Path(cfg["bundle_root"])
    assert module.listen_config(cfg) == ("127.0.0.1", 8878)
    assert module.INPUT_ROOT == Path(cfg["native_input_root"])


def test_uv_and_adapter_contract_match(tmp_path, capsys):
    context.initialize(tmp_path)
    module = runtime.common(tmp_path, context.load(tmp_path))
    assert cli.main(["--root", str(tmp_path), "contract"]) == 0
    assert json.loads(capsys.readouterr().out) == module.data_collection_contract()


def test_uv_reads_previous_config_without_rewriting_it(tmp_path):
    context.initialize(tmp_path)
    cfg = context.load(tmp_path)
    cfg["schema"] = context.LEGACY_SCHEMA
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


def test_stale_status_never_claims_ready(tmp_path, monkeypatch, capsys):
    context.initialize(tmp_path)
    context.atomic(tmp_path / "data/portable-status.json", {"ready": True, "updated_wall_ns": 0})
    monkeypatch.setattr(cli, "owned", lambda _: {"pid": 7})
    assert cli.main(["--root", str(tmp_path), "status"]) == 0
    assert not json.loads(capsys.readouterr().out)["ready"]
