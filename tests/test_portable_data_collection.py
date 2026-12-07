import importlib.util
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

GUARD_SHA = "ea3e4530dc687563e634888a3c242a7075f955a804fcfad3193512bd55cbac4d"

spec = importlib.util.spec_from_file_location(
    "portable_launcher",
    Path(__file__).resolve().parents[1] / "deploy/portable_data_collection/launcher.py",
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
            patch.object(m, "read", return_value={"installed_sdk": "0.4.1"}),
            patch.object(m, "ssh", side_effect=OSError()),
            patch.dict(
                sys.modules,
                {
                    "input_channel": types.SimpleNamespace(
                        guard_status=lambda: (_ for _ in ()).throw(ValueError())
                    )
                },
            ),
        ):
            s = m.doctor()
            self.assertFalse(s["ok"])
            self.assertTrue(any("unverified_vendor_ABI" in x for x in s["issues"]))

    def test_verified_fixture_inputs_do_not_send_control(self):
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
        stub = types.SimpleNamespace(
            guard_status=lambda: {
                "source_id": "fixture",
                "updated_monotonic_ns": time.monotonic_ns(),
            }
        )
        with (
            patch.object(
                m,
                "read",
                side_effect=lambda p: (
                    {"installed_sdk": "0.3.0"}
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
            patch.dict(sys.modules, {"input_channel": stub}),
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

    def test_previous_boot_cannot_be_ready(self):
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
                    {"installed_sdk": "0.3.0"}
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
            patch.dict(
                sys.modules,
                {
                    "input_channel": types.SimpleNamespace(
                        guard_status=lambda: {"source_id": "fixture", "updated_monotonic_ns": now}
                    )
                },
            ),
        ):
            self.assertFalse(m.doctor()["ok"])


if __name__ == "__main__":
    unittest.main()
