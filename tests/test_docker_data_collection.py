import importlib.util
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

GUARD_SHA = "ea3e4530dc687563e634888a3c242a7075f955a804fcfad3193512bd55cbac4d"

spec = importlib.util.spec_from_file_location(
    "portable_launcher",
    Path(__file__).resolve().parents[1] / "deploy/docker_data_collection/launcher.py",
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Dependencies(unittest.TestCase):
    def test_no_config_never_queries_external_hosts(self):
        with patch.object(m, "read", return_value={}), patch.object(m, "ssh") as remote:
            self.assertFalse(m.doctor()["ok"])
            remote.assert_not_called()

    def test_041_cannot_be_claimed_compatible_by_config(self):
        with (
            patch.object(
                m, "read", return_value={"schema": m.HOST_SCHEMA, "installed_sdk": "0.4.1"}
            ),
            patch.object(m, "ssh") as remote,
        ):
            s = m.doctor()
            remote.assert_not_called()
            self.assertFalse(s["ok"])
            self.assertTrue(any("unverified_vendor_ABI" in x for x in s["issues"]))

    @patch.object(m, "verify_sources")
    def test_verified_fixture_inputs_do_not_send_control(self, _verify):
        now = time.monotonic_ns()
        motion = {
            "boot_id": "b",
            "image": "factory:v0.3.0",
            "app": {"Running": True},
            "now_monotonic_ns": now,
            "guard": {"monotonic_ns": now, "writer_ready": True, "pid": 87, "start_ticks": 123},
            "identity": {
                "boot_id": "b",
                "namespace_pid": 87,
                "start_ticks": 123,
                "runtime_guard_sha256": GUARD_SHA,
            },
        }
        with (
            patch.object(
                m,
                "read",
                side_effect=lambda p: (
                    {"schema": m.HOST_SCHEMA, "installed_sdk": "0.3.0"}
                    if str(p).endswith("host.json")
                    else {
                        "schema": "cruzr_external_factory_confirmation_v1",
                        "verification_method": "operator_factory_UI_confirmation",
                        "self_check": "passed",
                        "motion_boot_id": "b",
                        "vision_boot_id": "v",
                    }
                ),
            ),
            patch.object(m, "ssh", side_effect=[motion, {"boot_id": "v"}]) as remote,
            patch.object(
                m,
                "input_guard_status",
                return_value={"source_id": "fixture", "updated_monotonic_ns": now},
            ),
        ):
            s = m.doctor()
            self.assertTrue(s["ok"], s)
            self.assertFalse(s["auto_start"])
            self.assertEqual(remote.call_count, 2)
            for call in remote.call_args_list:
                code = call.args[1]
                compile(code, "read_only_remote_probe", "exec")
                self.assertNotIn("start_mc", code)
                self.assertNotIn("native_session", code)
                self.assertNotIn("docker exec", code)

    @patch.object(m, "verify_sources")
    def test_previous_boot_cannot_be_ready(self, _verify):
        now = time.monotonic_ns()
        motion = {
            "boot_id": "new",
            "image": "factory:v0.3.0",
            "app": {"Running": True},
            "now_monotonic_ns": now,
            "guard": {"monotonic_ns": now, "writer_ready": True, "pid": 87, "start_ticks": 123},
            "identity": {
                "boot_id": "old",
                "namespace_pid": 87,
                "start_ticks": 123,
                "runtime_guard_sha256": GUARD_SHA,
            },
        }
        with (
            patch.object(
                m,
                "read",
                side_effect=lambda p: (
                    {"schema": m.HOST_SCHEMA, "installed_sdk": "0.3.0"}
                    if str(p).endswith("host.json")
                    else {
                        "schema": "cruzr_external_factory_confirmation_v1",
                        "verification_method": "operator_factory_UI_confirmation",
                        "self_check": "passed",
                        "motion_boot_id": "b",
                        "vision_boot_id": "v",
                    }
                ),
            ),
            patch.object(m, "ssh", side_effect=[motion, {}]),
            patch.object(
                m,
                "input_guard_status",
                return_value={"source_id": "fixture", "updated_monotonic_ns": now},
            ),
        ):
            self.assertFalse(m.doctor()["ok"])


MISSING = object()


@pytest.mark.parametrize(
    "status_values, identity_values",
    [
        pytest.param((87, 123), (87, 123), id="valid-baseline"),
        pytest.param((MISSING, MISSING), (MISSING, MISSING), id="both-missing"),
        pytest.param((MISSING, 123), (MISSING, 123), id="both-missing-pid"),
        pytest.param((87, MISSING), (87, MISSING), id="both-missing-start-ticks"),
        pytest.param((MISSING, 123), (87, 123), id="status-missing-pid"),
        pytest.param((87, MISSING), (87, 123), id="status-missing-start-ticks"),
        pytest.param((87, 123), (MISSING, 123), id="identity-missing-pid"),
        pytest.param((87, 123), (87, MISSING), id="identity-missing-start-ticks"),
        pytest.param((None, None), (None, None), id="nulls"),
        pytest.param((0, 0), (0, 0), id="zeroes"),
        pytest.param((-1, -1), (-1, -1), id="negatives"),
        pytest.param((True, True), (1, 1), id="status-bools-equal-integers"),
        pytest.param((1, 1), (True, True), id="identity-bools-equal-integers"),
        pytest.param((87.0, 123), (87, 123), id="pid-float-equals-integer"),
        pytest.param((87, 123), (87, 123.0), id="ticks-float-equals-integer"),
        pytest.param(("87", "123"), ("87", "123"), id="numeric-strings"),
        pytest.param((2**31, 123), (2**31, 123), id="pid-out-of-range"),
        pytest.param((87, 2**64), (87, 2**64), id="ticks-out-of-range"),
        pytest.param((87, 123), (88, 123), id="mismatched-pid"),
        pytest.param((87, 123), (87, 124), id="mismatched-start-ticks"),
    ],
)
def test_guard_process_identity_gates_doctor(status_values, identity_values):
    now = time.monotonic_ns()

    def process_fields(keys, values):
        return {key: value for key, value in zip(keys, values, strict=True) if value is not MISSING}

    boot = "motion-boot"
    guard = process_fields(("pid", "start_ticks"), status_values)
    identity = process_fields(("namespace_pid", "start_ticks"), identity_values)
    motion = {
        "boot_id": boot,
        "image": "factory:v0.3.0",
        "app": {"Running": True},
        "now_monotonic_ns": now,
        "guard": {**guard, "monotonic_ns": now, "writer_ready": True},
        "identity": {**identity, "boot_id": boot, "runtime_guard_sha256": GUARD_SHA},
    }
    attestation = {
        "schema": "cruzr_external_factory_confirmation_v1",
        "verification_method": "operator_factory_UI_confirmation",
        "self_check": "passed",
        "motion_boot_id": boot,
        "vision_boot_id": "vision-boot",
    }
    with (
        patch.object(m, "verify_sources"),
        patch.object(
            m,
            "read",
            side_effect=[
                {"schema": m.HOST_SCHEMA, "installed_sdk": "0.3.0"},
                attestation,
            ],
        ),
        patch.object(m, "ssh", side_effect=[motion, {"boot_id": "vision-boot"}]),
        patch.object(
            m,
            "input_guard_status",
            return_value={
                "source_id": "fixture",
                "updated_monotonic_ns": now,
            },
        ),
    ):
        result = m.doctor()
    valid = all(
        type(value) is int for value in (*status_values, *identity_values)
    ) and status_values == identity_values == (87, 123)
    assert result["ok"] is valid
    assert result["issues"] == (
        [] if valid else ["external guarded writer identity/readiness unverified"]
    )


if __name__ == "__main__":
    unittest.main()
