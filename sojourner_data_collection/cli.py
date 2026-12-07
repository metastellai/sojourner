"""uv host CLI. Production run is native; Docker deployment remains a separate entry."""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .context import atomic, environment, initialize, load
from .process import owned
from .runtime import common, input_context, ssh_wrapper

PROBE = """import importlib,json,sys
names=['rclpy','quest_msgs.msg','sensor_msgs.msg','rosidl_runtime_py','numpy','PIL']
result={};details={}
for name in names:
 try:
  module=importlib.import_module(name);result[name]=True
  details[name]={'file':getattr(module,'__file__',None),
                 'version':getattr(module,'__version__',None)}
 except (ImportError,OSError):result[name]=False
print(json.dumps({'python':list(sys.version_info[:2]),'modules':result,'details':details}))
"""


def doctor(root, *, external=False):
    issues = []
    result = {
        "backend": "uv-native",
        "external_queried": False,
        "auto_Start": False,
        "target_sdk": "0.4.1",
        "target_sdk_ABI": "UNVERIFIED",
        "full_chain_accepted": False,
    }
    try:
        cfg = load(root)
    except (OSError, ValueError, KeyError) as exc:
        return {**result, "ok": False, "issues": ["init/config required: " + str(exc)]}
    if sys.platform != "linux" or sys.version_info[:2] != (3, 10):
        issues.append("Native ROS Humble requires Linux and the approved system CPython 3.10")
    if cfg.get("installed_sdk") != "0.3.0":
        issues.append(
            "Target vendor/guard/reader ABI not qualified; config cannot grant acceptance"
        )
    module = common(root, cfg)
    result["data_collection_contract"] = module.data_collection_contract()
    try:
        module.verify_sources()
        result["fixed_source_verified"] = True
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        issues.append("fixed external inputs unavailable: " + str(exc))
    if not issues:
        try:
            probe = subprocess.run(
                [sys.executable, "-B", "-c", PROBE],
                env=environment(root, cfg),
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            )
            result["runtime"] = json.loads(probe.stdout)
            if not all(result["runtime"]["modules"].values()):
                issues.append(
                    "external ROS/native Python modules missing; uv.lock is not a ROS lock"
                )
        except (OSError, ValueError, subprocess.SubprocessError):
            issues.append("external ROS import probe failed")
    if external and not issues:
        input_context(module, cfg)
        ssh_wrapper(root, cfg)
        result["external_queried"] = True
        details = module.doctor()
        result["external"] = details
        issues.extend(details.get("issues", []))
    return {**result, "ok": not issues, "issues": issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path.home() / ".local/share/sojourner-data-collection"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sub.add_parser("contract")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("episode", type=Path)
    check = sub.add_parser("doctor")
    check.add_argument(
        "--external", action="store_true", help="Explicit bounded read-only board checks"
    )
    for cmd in ["run", "status", "stop", "fixture", "fixture-run"]:
        sub.add_parser(cmd)
    confirm = sub.add_parser("confirm-external")
    confirm.add_argument("--motion-boot", type=uuid.UUID, required=True)
    confirm.add_argument("--vision-boot", type=uuid.UUID, required=True)
    confirm.add_argument("--operator", required=True)
    confirm.add_argument("--confirm-passed", action="store_true", required=True)
    args = parser.parse_args(argv)
    root = args.root.expanduser().resolve()
    if args.command == "init":
        print(json.dumps(initialize(root), indent=2))
        return 0
    if args.command == "doctor":
        result = doctor(root, external=args.external)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 2
    if args.command == "confirm-external":
        atomic(
            root / "config/external-readiness.json",
            {
                "schema": "cruzr_external_factory_confirmation_v1",
                "verification_method": "operator_factory_UI_confirmation",
                "self_check": "passed",
                "motion_boot_id": str(args.motion_boot),
                "vision_boot_id": str(args.vision_boot),
                "operator": args.operator,
                "confirmed_wall_ns": time.time_ns(),
            },
        )
        print("Recorded operator evidence only; no robot request or Start sent")
        return 0
    if args.command == "status":
        cfg = load(root)
        path = Path(cfg["data_root"]) / "portable-status.json"
        value = (
            json.loads(path.read_text())
            if path.exists()
            else {"ready": False, "phase": "not_started"}
        )
        value["owned_supervisor_alive"] = owned(root) is not None
        value["status_fresh"] = (
            0 <= time.time_ns() - value.get("updated_wall_ns", 0) < 10_000_000_000
        )
        if not value["owned_supervisor_alive"] or not value["status_fresh"]:
            value["ready"] = False
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    if args.command == "stop":
        proc = owned(root)
        if not proc:
            print("No matching owned uv supervisor; no signal sent")
            return 0
        if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
            print("pidfd stop unavailable; use Ctrl-C on the foreground service; no signal sent")
            return 2
        fd = os.pidfd_open(proc["pid"])
        try:
            if owned(root) != proc:
                print("Process identity changed; no signal sent")
                return 2
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        finally:
            os.close(fd)
        print("SIGTERM sent to matching owned uv supervisor; wait for stopped status")
        return 0
    cfg = load(root)
    if args.command in ["contract", "inspect"]:
        module = common(root, cfg)
        result = (
            module.data_collection_contract()
            if args.command == "contract"
            else module.inspect_episode(args.episode)
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok", True) else 2
    fixture = args.command in ["fixture", "fixture-run"]
    if sys.platform != "linux" or sys.version_info[:2] != (3, 10):
        parser.error("Use approved Linux system CPython 3.10; no interpreter auto-upgrade")
    if not fixture:
        checked = doctor(root)
        if not checked["ok"]:
            print(json.dumps(checked, indent=2))
            return 2
    if fixture:
        data = Path(cfg["data_root"])
        marker = data / "SIMULATION_ONLY.json"
        if not marker.exists() and any(data.rglob("*.db3")):
            parser.error("Refusing to mix synthetic input with existing unmarked data")
        atomic(marker, {"simulation_only": True, "not_training_data": True})
    env = environment(root, cfg, fixture=fixture)
    role = (
        "fixture"
        if args.command == "fixture"
        else "fixture-supervisor"
        if fixture
        else "supervisor"
    )
    command = [
        sys.executable,
        "-B",
        "-m",
        "sojourner_data_collection.worker",
        "--root",
        str(root),
        "--role",
        role,
    ]
    os.execve(sys.executable, command, env)


if __name__ == "__main__":
    raise SystemExit(main())
