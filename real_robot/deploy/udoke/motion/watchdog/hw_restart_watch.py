"""Observe hardware generations and emit at most one operator notice per restart."""
import argparse
from datetime import datetime
import fcntl
import json
from pathlib import Path
import re
import subprocess
import time

OBSERVER = Path("/var/lib/cruzr_vendor_observer/latest.json")
STATE_DIR = Path("/var/lib/cruzr_hw_restart_watch")
MC_STATE = re.compile(
    r"^[A-Z](\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+).*"
    r"\[t800_mc_server\.cpp:\d+:isMcRunningCB\]: MC is (not running\.|running now !!!)\s*$"
)


def unix_time(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def read_mc_state(folder, newer_than, now):
    newest = None
    logs = sorted(folder.glob("t800_mc_server.*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:4]
    for path in logs:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 128 * 1024))
            for line in stream:
                match = MC_STATE.match(line.decode(errors="replace"))
                if match:
                    stamp = unix_time(match[1])
                    if newer_than <= stamp <= now and (newest is None or stamp > newest["time"]):
                        state = "not running" if match[2] == "not running." else "running"
                        newest = {"time": stamp, "state": state, "log": str(path)}
    return newest if newest and now - newest["time"] <= 15 else None


def evaluate(state, record, mc, now):
    hw = record["hardware"]
    current = [record["boot_id"], hw["id"], hw["StartedAt"], hw["restart_count"]]
    previous = state.get("generation")
    if not previous or previous[0] != current[0]:
        return {"generation": current, "pending": False}, None
    if previous != current:
        state = {"generation": current, "pending": True, "detected": now}
    if not state["pending"]:
        return state, None
    elapsed = now - state["detected"]
    if elapsed >= 15 and hw["Status"] == "running" and mc and mc["state"] == "not running":
        event = "operator_recovery_required"
    elif elapsed >= 15 and hw["Status"] == "running" and mc and mc["state"] == "running":
        event = "hardware_restarted_controller_inventory_unverified"
    elif elapsed >= 90:
        event = "hardware_restart_recovery_unverified"
    else:
        return state, None
    return {**state, "pending": False}, {
        "event": event, "hardware_generation": current, "passive_mc": mc,
        "controller_inventory": "unknown", "commands_sent": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, default=Path("/etc/walker/log/motion"))
    args = parser.parse_args()
    now = time.time()
    record = json.loads(OBSERVER.read_text())
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if record["boot_id"] != boot or not 0 <= now - record["wall_s"] <= 75:
        raise SystemExit("Missing fresh same-boot vendor observer report")
    mc = None
    try:
        raw = subprocess.check_output(
            ["docker", "inspect", "--format", "{{.State.Status}} {{.State.StartedAt}}",
             "walker-motion.t800_mc_server-1"], text=True, timeout=3, stderr=subprocess.DEVNULL)
        status, stamp = raw.split()
        if status == "running":
            since = max(unix_time(record["hardware"]["StartedAt"]), unix_time(stamp))
            mc = read_mc_state(args.logs, since, now)
    except (subprocess.SubprocessError, OSError, ValueError):
        # A missing t800 or log is unknown evidence; still track the HW generation.
        pass
    with (STATE_DIR / "watch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = STATE_DIR / "state.json"
        state = json.loads(path.read_text()) if path.exists() else {}
        result, event = evaluate(state, record, mc, now)
        if result != state:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result) + "\n")
            tmp.replace(path)
        if event:
            print(json.dumps(event), flush=True)


if __name__ == "__main__":
    main()
