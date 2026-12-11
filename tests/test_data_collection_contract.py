"""Shared Docker/uv contract: local-only metadata versus actual stored messages."""

import importlib.util
import json
import sqlite3
from pathlib import Path
from unittest.mock import Mock

LAUNCHER = Path(__file__).resolve().parents[1] / "deploy/docker_data_collection/launcher.py"


def adapter():
    spec = importlib.util.spec_from_file_location("contract_adapter", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_contract_separates_runtime_sdk_and_acceptance():
    m = adapter()
    c = m.data_collection_contract(
        {
            "observed_runtime": "0.4.0",
            "target_sdk": "0.4.1",
            "qualified": {"sdk": "0.3.0"},
        }
    )
    assert c["observed_vendor_runtime"] == "0.4.0"
    assert c["target_sdk"] == "0.4.1"
    assert c["runtime_to_sdk_version_mapping"] == "UNVERIFIED"
    assert c["qualified_adapter_baseline"] == "0.3.0"
    assert not c["standby_is_full_chain_acceptance"]


def test_metadata_complete_does_not_hide_missing_sqlite(tmp_path):
    m = adapter()
    episode = tmp_path / "episode"
    episode.mkdir()
    (episode / "session.json").write_text(json.dumps({"phase": "finished", "data_complete": True}))
    r = m.inspect_episode(episode)
    assert not r["ok"] and r["metadata_claims"]["data_complete"]
    assert not r["full_chain_accepted"]


def test_inspection_is_readonly_and_reports_actual_empty_topics(tmp_path):
    m = adapter()
    episode = tmp_path / "episode"
    episode.mkdir()
    (episode / "session.json").write_text(json.dumps({"phase": "finished", "data_complete": True}))
    for group in ["raw", "camera_raw"]:
        p = episode / group
        p.mkdir()
        with sqlite3.connect(p / "bag.db3") as db:
            db.execute("create table topics(id integer primary key,name text)")
            db.execute(
                "create table messages(id integer primary key,topic_id integer,timestamp integer)"
            )
            db.execute("insert into topics values(1,'synthetic'),(2,'empty')")
            db.execute("insert into messages values(1,1,123),(2,1,456)")
    before = {str(p): p.read_bytes() for p in episode.rglob("*") if p.is_file()}
    r = m.inspect_episode(episode)
    assert r["ok"] and not r["full_chain_accepted"]
    assert r["storage"][0]["topics"] == [
        {"name": "synthetic", "count": 2, "first_ns": 123, "last_ns": 456},
        {"name": "empty", "count": 0, "first_ns": None, "last_ns": None},
    ]
    assert before == {str(p): p.read_bytes() for p in episode.rglob("*") if p.is_file()}


def test_unfinished_episode_does_not_scan_database(tmp_path):
    m = adapter()
    (tmp_path / "session.json").write_text('{"phase":"recording"}')
    r = m.inspect_episode(tmp_path)
    assert not r["ok"] and not r["storage"]


def test_doctor_missing_guard_identity_is_reported_not_crashed(monkeypatch):
    m = adapter()
    monkeypatch.setattr(m, "read", lambda _: {"schema": m.HOST_SCHEMA, "installed_sdk": "0.3.0"})
    monkeypatch.setattr(m, "verify_sources", lambda: True)
    monkeypatch.setattr(m, "load_approval", Mock(side_effect=FileNotFoundError))
    r = m.doctor()
    assert r["passive_evidence"]["guard_identity_and_readiness"] == "UNAVAILABLE"
    assert not r["ok"] and not r["full_chain_accepted"]


def test_docker_doctor_returns_failure_exit_status(monkeypatch):
    m = adapter()
    monkeypatch.setattr(m.sys, "argv", ["launcher.py", "doctor"])
    monkeypatch.setattr(m, "doctor", Mock(return_value={"ok": False, "issues": ["unqualified"]}))
    assert m.main() == 2


def test_finished_metadata_cannot_hide_uncheckpointed_wal(tmp_path):
    m = adapter()
    (tmp_path / "session.json").write_text('{"phase":"finished"}')
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "bag.db3").write_bytes(b"not scanned")
    (raw / "bag.db3-wal").write_bytes(b"pending frames")
    result = m.inspect_episode(tmp_path)
    assert not result["ok"]
    assert result["storage"][0]["error"] == "uncheckpointed_wal"
