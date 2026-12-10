"""Native worker. An inherited lease and per-role identities survive supervisor loss."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from .context import atomic, load
from .process import journal, record, service_lock, status_identity
from .runtime import common, ssh_wrapper


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--role",
        choices=["supervisor", "recorder", "web", "fixture-supervisor", "fixture"],
        required=True,
    )
    args = parser.parse_args()
    root = args.root.resolve()
    cfg = load(root)
    fixture = os.environ.get("CRUZR_DATA_COLLECTION_FIXTURE") == "1"
    if fixture and (
        os.environ.get("ROS_DOMAIN_ID") != "193" or os.environ.get("ROS_LOCALHOST_ONLY") != "1"
    ):
        raise SystemExit("Explicit fixture requires localhost domain193")
    if args.role.startswith("fixture") and not fixture:
        raise SystemExit("No fixture without explicit isolated environment")
    if args.role in {"recorder", "web"}:
        # The supervisor passes the same open file description. A successful spawn
        # holds the lease even if the parent dies before this identity is published.
        fd = int(os.environ.pop("SOJOURNER_SERVICE_LOCK_FD", "-1"))
        if fd < 0 or not os.path.samestat(os.fstat(fd), (root / "run/service.lock").stat()):
            raise SystemExit("Worker requires the supervisor's service lease")
        os.set_inheritable(fd, False)
        record(root, args.role)
        module = common(root, cfg)
        if not fixture:
            ssh_wrapper(root, cfg)
        getattr(module, args.role)()
        return
    try:
        lock = service_lock(root)
    except BlockingIOError:
        raise SystemExit("This uv root is active or has surviving children") from None
    with lock:
        for role in ("supervisor", "recorder", "web"):
            journal(root, role).unlink(missing_ok=True)
        module = common(root, cfg)
        data = Path(cfg["data_root"])
        marker = data / "SIMULATION_ONLY.json"
        if not fixture and marker.exists():
            raise SystemExit("Live data collection requires an unmarked data directory")
        if fixture:
            if not marker.exists() and any(data.rglob("*.db3")):
                raise SystemExit("Refusing to mix synthetic input with existing unmarked data")
            atomic(marker, {"simulation_only": True, "not_training_data": True})
        if args.role == "fixture":
            module.fixture()
            return
        supervisor = record(root, args.role)
        if not fixture:
            ssh_wrapper(root, cfg)

        def start_child(role):
            env = {**os.environ, "SOJOURNER_SERVICE_LOCK_FD": str(lock.fileno())}
            return subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "sojourner_data_collection.worker",
                    "--root",
                    str(root),
                    "--role",
                    role,
                ],
                env=env,
                pass_fds=(lock.fileno(),),
                start_new_session=True,
            )

        if fixture:
            module.doctor = lambda: {
                "ok": True,
                "simulation_only": True,
                "robot_connected": False,
                "issues": [],
                "source": "explicit isolated fixture, no external acceptance claimed",
            }
        module.supervise(start_child, supervisor_identity=status_identity(supervisor))


if __name__ == "__main__":
    main()
