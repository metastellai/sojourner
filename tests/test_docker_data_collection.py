import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location(
    "portable_launcher",
    Path(__file__).resolve().parents[1] / "deploy/docker_data_collection/launcher.py",
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def make_bundle(root, *, revision, old_layout=False):
    model = root / "model/cruzr_s2_v1.urdf"
    model.parent.mkdir(parents=True)
    model.write_text("synthetic model")
    approval = {
        "schema": m.APPROVAL_SCHEMA,
        "release_id": revision,
        "base_image_id": "sha256:" + digest(b"test image"),
        "canonical_urdf_sha256": digest(model.read_bytes()),
        "qualified": {
            "sdk": "0.3.0",
            "robot_app_image": "sha256:" + digest(b"test app"),
            "guard_sha256": digest(b"test guard"),
            "recorder_source_sha256": digest(revision.encode()),
        },
        "observed_runtime": "0.4.0",
        "target_sdk": "0.4.1",
        "profiles": {},
    }
    for label in m.PROFILE_ROLES:
        folder = (
            root / "native_p6000"
            if old_layout and label == "host_native"
            else m.bundle_folder(root, label)
        )
        folder.mkdir(parents=True)
        release = folder / "release.json"
        release.write_text(
            json.dumps(
                {
                    "source_snapshot_sha256": approval["qualified"]["recorder_source_sha256"],
                }
            )
        )
        payload = folder / "module.py"
        payload.write_text(revision)
        origin = folder / "SOURCE_ORIGIN.json"
        origin.write_text(
            json.dumps(
                {
                    "manifest_name": release.name,
                    "online_manifest_sha256": digest(release.read_bytes()),
                    "files": {payload.name: {"sha256": digest(payload.read_bytes())}},
                }
            )
        )
        approval["profiles"][label] = digest(origin.read_bytes())
    return m.validate_approval(approval)


def test_approved_bundle_rejects_coordinated_package_replacement(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    trusted = make_bundle(old, revision="first", old_layout=True)
    replacement = make_bundle(new, revision="second")
    (new / "approved-release.json").write_text(json.dumps(replacement))
    assert set(m.verify_bundle(old, trusted)) == set(m.PROFILE_ROLES)
    with pytest.raises(RuntimeError, match="Source identity differs"):
        m.verify_bundle(new, trusted)
    assert set(m.verify_bundle(new, replacement)) == set(m.PROFILE_ROLES)
    (new / "profiles/web/undeclared.py").write_text("synthetic")
    with pytest.raises(RuntimeError, match="Profile file set differs"):
        m.verify_bundle(new, replacement)


def test_approval_rejects_untrusted_or_symlinked_path(tmp_path):
    approval = tmp_path / "release.json"
    approval.write_text(json.dumps(make_bundle(tmp_path / "bundle", revision="example")))
    with pytest.raises(ValueError, match="not administrator-controlled|non-symlinked"):
        m.load_approval(approval)
    alias = tmp_path / "alias.json"
    alias.symlink_to(approval)
    with pytest.raises(ValueError, match="non-symlinked"):
        m.load_approval(alias)


def test_approval_rejects_tag_in_place_of_digest(tmp_path):
    approval = make_bundle(tmp_path / "bundle", revision="example")
    approval["base_image_id"] = "runtime:latest"
    with pytest.raises(ValueError, match="immutable image ID"):
        m.validate_approval(approval)


@pytest.mark.parametrize("version", ["0.3.0", "0.4.0", "0.4.1"])
def test_doctor_never_promotes_host_config_to_live(tmp_path, monkeypatch, version):
    approval = make_bundle(tmp_path / "bundle", revision="example")
    monkeypatch.setattr(m, "ROOT", tmp_path / "bundle")
    monkeypatch.setattr(m, "CONFIG", tmp_path)
    monkeypatch.setattr(m, "load_approval", lambda: approval)
    monkeypatch.setattr(m.subprocess, "Popen", Mock(side_effect=AssertionError("no subprocess")))
    (tmp_path / "host.json").write_text(
        json.dumps(
            {
                "schema": m.HOST_SCHEMA,
                "installed_sdk": version,
                "approved_release": approval,
                "live_capture_qualified": True,
            }
        )
    )
    result = m.doctor()
    assert result["fixed_source_verified"]
    assert not result["ok"] and not result["live_capture_qualified"]
    assert result["passive_evidence"]["robot_app_image_identity"] == "UNAVAILABLE"
    assert result["expected_robot_app_image"] == approval["qualified"]["robot_app_image"]
    assert any("SDK claim" in issue for issue in result["issues"]) == (version != "0.3.0")


def test_live_child_roles_block_before_import(monkeypatch):
    monkeypatch.setenv("ROS_DOMAIN_ID", "0")
    monkeypatch.setenv("ROS_LOCALHOST_ONLY", "0")
    load = Mock()
    monkeypatch.setattr(m, "use_profile", load)
    for entry in (m.recorder, m.web, m.direct_probe):
        with pytest.raises(SystemExit, match="isolated localhost"):
            entry()
    load.assert_not_called()


def test_direct_probe_reports_exact_cdr_and_unqualified_topics():
    callbacks = {}

    class Graph:
        def get_topic_names_and_types(self):
            return [
                ("/tf_static", ["tf2_msgs/msg/TFMessage"]),
                ("/mc/actuator_state", ["other_msgs/msg/Other"]),
                ("/sensor/camera/stereo/color/raw", ["shm_msgs/msg/Image2m"]),
                ("/unreviewed", ["std_msgs/msg/String"]),
            ]

        def create_subscription(self, message, topic, callback, qos, *, raw):
            assert raw and qos == topic
            callbacks[topic] = callback

    def get_message(name):
        if name == "shm_msgs/msg/Image2m":
            raise ImportError("no local camera typesupport")
        return name

    def spin(timeout):
        assert 0 <= timeout <= 0.1
        if "/tf_static" in callbacks:
            callbacks.pop("/tf_static")(b"synthetic CDR")

    result = m.sample_direct_topics(Graph(), spin, get_message, lambda topic: topic, seconds=0.01)
    assert result["simulation_only"] and not result["semantics_verified"]
    assert not result["full_chain_accepted"]
    rows = result["topics"]
    assert rows["/tf_static"]["first_cdr_sha256"] == digest(b"synthetic CDR")
    assert rows["/tf_static"]["samples"] == 1
    assert rows["/mc/actuator_state"]["samples"] == 0
    assert rows["/sensor/camera/stereo/color/raw"]["error"] == "ImportError"
    assert "/unreviewed" not in rows


def test_fixture_web_rejects_external_bind_before_import(monkeypatch):
    monkeypatch.setenv("ROS_DOMAIN_ID", "193")
    monkeypatch.setenv("ROS_LOCALHOST_ONLY", "1")
    monkeypatch.setattr(
        m,
        "read",
        lambda _: {
            "web_host": "192.0.2.1",
            "web_external_access_approved": True,
        },
    )
    load = Mock()
    monkeypatch.setattr(m, "use_profile", load)
    with pytest.raises(SystemExit, match="requires loopback"):
        m.web()
    load.assert_not_called()
