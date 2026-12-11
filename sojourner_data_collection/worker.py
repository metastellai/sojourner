"""Native worker. An inherited lease and per-role identities survive supervisor loss."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .context import load
from .process import journal, record, service_lock, status_identity
from .runtime import common


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--role",
        choices=[
            "supervisor",
            "recorder",
            "web",
            "fixture-supervisor",
            "fixture",
            "direct-probe",
        ],
        required=True,
    )
    args = parser.parse_args()
    root = args.root.resolve()
    cfg = load(root)
    if args.role == "supervisor":
        raise SystemExit("Live collection is blocked pending passive qualification")
    if os.environ.get("CRUZR_DATA_COLLECTION_FIXTURE") != "1":
        raise SystemExit("No child without explicit isolated fixture environment")
    module = common(root, cfg)
    module.require_fixture()
    if args.role == "direct-probe":
        print(json.dumps(module.direct_probe(), indent=2))
        return
    if args.role in {"recorder", "web"}:
        # The supervisor passes the same open file description. A successful spawn
        # holds the lease even if the parent dies before this identity is published.
        fd = int(os.environ.pop("SOJOURNER_SERVICE_LOCK_FD", "-1"))
        if fd < 0 or not os.path.samestat(os.fstat(fd), (root / "run/service.lock").stat()):
            raise SystemExit("Worker requires the supervisor's service lease")
        os.set_inheritable(fd, False)
        record(root, args.role)
        getattr(module, args.role)()
        return
    try:
        lock = service_lock(root)
    except BlockingIOError:
        raise SystemExit("This uv root is active or has surviving children") from None
    with lock:
        for role in ("supervisor", "recorder", "web"):
            journal(root, role).unlink(missing_ok=True)
        module.mark_fixture_data()
        if args.role == "fixture":
            module.fixture()
            return
        supervisor = record(root, args.role)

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

        module.supervise(
            start_child,
            health_check=module.fixture_health,
            supervisor_identity=status_identity(supervisor),
        )


if __name__ == "__main__":
    main()
