"""Native worker; roles import hardware code only after explicit invocation."""

import argparse
import fcntl
import os
import subprocess
import sys
from pathlib import Path

from .context import atomic, load
from .process import current_identity
from .runtime import common, input_context, ssh_wrapper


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
    module = common(root, cfg)
    module.verify_sources()
    input_context(module, cfg)
    if not fixture:
        ssh_wrapper(root, cfg)
    if args.role == "recorder":
        module.recorder()
        return
    if args.role == "web":
        module.web()
        return
    if args.role == "fixture":
        import tempfile

        sys.path[:0] = [str(module.REC / "tests"), str(module.REC / "src")]
        import isolated_recording

        original = tempfile.mkdtemp

        def marked_temp(**kw):
            path = Path(original(dir=module.DATA, **kw))
            atomic(
                path / "SIMULATION_ONLY.json",
                {"simulation_only": True, "not_training_data": True, "robot_connected": False},
            )
            return str(path)

        tempfile.mkdtemp = marked_temp
        isolated_recording.main()
        return
    lock = (root / "run/service.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("This uv data collection root already has a supervisor") from None
    atomic(root / "run/process.json", current_identity())
    real_popen = subprocess.Popen

    class NativeProcesses:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        def Popen(self, argv, *a, **kw):
            if (
                len(argv) == 4
                and argv[:3] == [sys.executable, "-B", module.__file__]
                and argv[3] in ["recorder", "web"]
            ):
                argv = [
                    sys.executable,
                    "-B",
                    "-m",
                    "sojourner_data_collection.worker",
                    "--root",
                    str(root),
                    "--role",
                    argv[3],
                ]
            return real_popen(argv, *a, **kw)

    module.subprocess = NativeProcesses()
    if fixture:
        module.doctor = lambda: {
            "ok": True,
            "simulation_only": True,
            "robot_connected": False,
            "issues": [],
            "source": "explicit isolated fixture, no external acceptance claimed",
        }
    try:
        module.supervise()
    finally:
        lock.close()


if __name__ == "__main__":
    main()
