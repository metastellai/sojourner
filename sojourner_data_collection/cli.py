"""Native uv CLI for isolated fixtures and offline data collection diagnostics."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .context import environment, initialize, load
from .process import owned, recovery, service_busy, status_identity, stop
from .runtime import common


def doctor(root, *, external=False):
    result = {"backend": "uv-native", "external_queried": False}
    try:
        cfg = load(root)
    except (OSError, ValueError, KeyError) as exc:
        return {**result, "ok": False, "issues": ["init/config required: " + str(exc)]}
    result.update(common(root, cfg).doctor())
    if external:
        result["issues"].append(
            "Board shell checks have been removed; external receipts unavailable"
        )
    return result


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
        "--external",
        action="store_true",
        help="Legacy flag; reports unavailable passive evidence without board I/O",
    )
    for cmd in ["run", "status", "stop", "fixture", "fixture-run", "direct-probe"]:
        sub.add_parser(cmd)
    args = parser.parse_args(argv)
    root = args.root.expanduser().resolve()
    if args.command == "init":
        print(json.dumps(initialize(root), indent=2))
        return 0
    if args.command == "doctor":
        result = doctor(root, external=args.external)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 2
    if args.command == "status":
        module = common(root, load(root))
        value = module.read(module.STATE)
        if not isinstance(value, dict) or not value:
            value = {"ready": False, "phase": "not_started"}
        supervisor = owned(root)
        value["owned_supervisor_alive"] = supervisor is not None
        value["owned_child_roles"] = list(recovery(root))
        reported = value.get("supervisor_identity")
        value["status_matches_supervisor"] = (
            supervisor is not None
            and value.get("schema") == module.SCHEMA
            and isinstance(reported, dict)
            and type(reported.get("pid")) is int
            and reported == status_identity(supervisor)
        )
        if supervisor is not None and not value["status_matches_supervisor"]:
            value["phase"] = "awaiting_supervisor_status"
        elif supervisor is None and value["owned_child_roles"]:
            value["phase"] = "orphaned_children"
        elif supervisor is None and value.get("phase") not in {
            "not_started",
            "stopped",
            "stopped_after_supervisor_loss",
            "failed",
            "stop_incomplete",
        }:
            value["phase"] = "supervisor_lost"
        updated = value.get("updated_wall_ns")
        value["status_fresh"] = (
            type(updated) is int and 0 <= time.time_ns() - updated < 10_000_000_000
        )
        value["ready"] = (
            value.get("ready") is True
            and value["status_fresh"]
            and value["status_matches_supervisor"]
        )
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    if args.command == "stop":
        result = stop(root)
        if result == 0:
            print("Owned uv service stopped or absent")
        else:
            print("Owned uv service stop incomplete; inspect process and session state")
        return result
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
    if service_busy(root):
        print("This uv root is active or has surviving children; stop it before run")
        return 2
    if args.command == "run":
        print(json.dumps(doctor(root), ensure_ascii=False, indent=2))
        return 2
    if sys.platform != "linux" or sys.version_info[:2] != (3, 10):
        parser.error("Use approved Linux system CPython 3.10; no interpreter auto-upgrade")
    env = environment(root, cfg)
    role = "fixture-supervisor" if args.command == "fixture-run" else args.command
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
