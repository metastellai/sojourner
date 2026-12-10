"""Actual Linux uv worker lifetimes with fake, harmless role bodies."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sojourner_data_collection import cli, context, process

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not hasattr(os, "pidfd_open"),
    reason="Linux pidfds required",
)

HELPER = """
import signal
import sys
import time

from sojourner_data_collection import runtime

real_common = runtime.common

def common(root, cfg):
    module = real_common(root, cfg)
    module.verify_sources = lambda: None

    def body(role):
        def stop(*_):
            (root / (role + ".closed")).write_text("graceful")
            sys.exit(0)

        signal.signal(signal.SIGTERM, stop)
        (root / (role + ".ready")).touch()
        while True:
            time.sleep(0.05)

    module.recorder = lambda: body("recorder")
    module.web = lambda: body("web")
    return module

runtime.common = common
"""


def wait_for(check):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.025)
    pytest.fail("timed out waiting for fixture processes")


def test_orphaned_real_children_block_run_and_stop_is_pid_safe(tmp_path, capsys):
    context.initialize(tmp_path)
    helper = tmp_path / "helper"
    helper.mkdir()
    (helper / "sitecustomize.py").write_text(HELPER)
    repo = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(helper), str(repo))),
        "CRUZR_DATA_COLLECTION_FIXTURE": "1",
        "ROS_DOMAIN_ID": "193",
        "ROS_LOCALHOST_ONLY": "1",
    }
    command = [
        sys.executable,
        "-B",
        "-m",
        "sojourner_data_collection.worker",
        "--root",
        str(tmp_path),
        "--role",
        "fixture-supervisor",
    ]
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    supervisor = subprocess.Popen(command, env=env, cwd=repo)
    replacement = None
    child_fds = []
    try:
        wait_for(lambda: all((tmp_path / f"{role}.ready").exists() for role in ("web", "recorder")))
        children = process.recovery(tmp_path)
        assert set(children) == {"recorder", "web"}
        for item in children.values():
            child_fds.append(os.pidfd_open(item["pid"]))
        supervisor.kill()
        assert supervisor.wait(timeout=8) == -signal.SIGKILL
        assert process.owned(tmp_path) is None
        assert cli.main(["--root", str(tmp_path), "status"]) == 0
        status = json.loads(capsys.readouterr().out)
        assert status["phase"] == "orphaned_children" and status["ready"] is False
        assert cli.main(["--root", str(tmp_path), "run"]) == 2
        assert "surviving children" in capsys.readouterr().out

        # Simulate a reused PID: a real unrelated sleeper occupies the recorded PID.
        path = process.journal(tmp_path, "web")
        context.atomic(path, {**children["web"], "pid": unrelated.pid})
        assert cli.main(["--root", str(tmp_path), "stop"]) == 2
        assert unrelated.poll() is None
        assert (tmp_path / "recorder.closed").read_text() == "graceful"
        assert not (tmp_path / "web.closed").exists()
        context.atomic(path, children["web"])
        assert cli.main(["--root", str(tmp_path), "stop"]) == 0
        assert (tmp_path / "web.closed").read_text() == "graceful"
        assert not process.service_busy(tmp_path)
        assert json.loads((tmp_path / "data/portable-status.json").read_text())["phase"] == (
            "stopped_after_supervisor_loss"
        )
        replacement = subprocess.Popen(command, env=env, cwd=repo)
        wait_for(lambda: len(process.recovery(tmp_path)) == 2)
        assert cli.main(["--root", str(tmp_path), "stop"]) == 0
        assert replacement.wait(timeout=8) == 0
        assert unrelated.poll() is None
        print("SIGKILL supervisor; refused run; rejected reused PID; stopped orphans; restarted")
    finally:
        process.stop(tmp_path, timeout=2)
        for p in (replacement, supervisor, unrelated):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait(timeout=4)
        for fd in child_fds:
            try:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.close(fd)
