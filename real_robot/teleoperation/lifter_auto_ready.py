#!/usr/bin/env python3
"""进入厂商遥操后，若升降架不在“弯下且上身直立”位姿，等厂商初始化和播报结束后，
切 auto_task 用厂商 WaistMotion 调好再切回遥操，避免和进遥操时的播报重叠。
只读 /mc/joint_states 与 CC 状态；同一状态只触发一次，失败不重试，冷却 60 s。
"""
import fcntl
import json, os, subprocess, threading, time
from pathlib import Path
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState

HERE = str(Path.home() / "miaoyi/runs/teleop_reenter_20261205")
DASHBOARD = Path.home() / ".local/share/cruzr-dashboard"
TARGET = {"lifter_pitch_1_joint": 0.762, "lifter_pitch_2_joint": -1.608, "lifter_pitch_3_joint": 0.843}
TOL, COOLDOWN = 0.3, 60.0  # 只在明显没弯下（如开机复位直立）时调；遥操中全身映射会让各节小幅偏移，不能当成未到位
TELEOP_SETTLE = 25.0  # 遥操初始化约 12 s + 控制中心与初始化播报
ENV = dict(os.environ, LD_LIBRARY_PATH=os.path.expanduser("~/sino_sim_lab/.deps/cruzr_cc_sdk/cc_api_client_lib/amd64/lib"))


def log(msg):
    print(time.strftime("%F %T"), msg, flush=True)


def cc_status():
    out = subprocess.run([f"{HERE}/cc_request", "cc.api.status.get", '{"list":["workMode","isMcRunning"]}'],
                         env=ENV, capture_output=True, text=True, timeout=15).stdout
    body = out[out.find("{"):] if "{" in out else "{}"
    d = json.loads(body)
    return d.get("workMode"), bool(d.get("isMcRunning"))


def dashboard_adjusted_recently():
    try:
        data = json.loads((DASHBOARD / "dashboard-lifter-trigger.json").read_bytes())
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        return data["boot"] == boot and 0 <= time.monotonic() - float(data["mono"]) < COOLDOWN
    except (OSError, KeyError, TypeError, ValueError):
        return False


class Watch(Node):
    def __init__(self):
        super().__init__("lifter_auto_ready")
        self.lifter, self.stamp = None, 0.0
        self.create_subscription(JointState, "/mc/joint_states", self.on_js, 10)

    def on_js(self, msg):
        m = dict(zip(msg.name, msg.position))
        if all(k in m for k in TARGET):
            self.lifter, self.stamp = {k: m[k] for k in TARGET}, time.monotonic()

    def ready(self):
        if self.lifter is None or time.monotonic() - self.stamp > 2:
            return None
        return all(abs(self.lifter[k] - v) < TOL for k, v in TARGET.items())


def main():
    cfg = json.load(open("/home/ubuntu/sino_sim_lab/.deps/cruzr_connection.json"))
    for k in ("SINO_CRUZR_CC_ADDRESS", "SINO_CRUZR_API_ID", "SINO_CRUZR_TOKEN_FILE"):
        ENV[k] = cfg[k]
    rclpy.init()
    node = Watch()
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    prev, since, last_fire, fired_for = None, time.monotonic(), -1e9, None
    log("started")

    def fire(back, reason):
        nonlocal last_fire
        last_fire = time.monotonic()
        log(f"{reason}, lifter {node.lifter}, adjusting then back to {back}")
        r = subprocess.run([f"{HERE}/ready_lifter.sh", back], env=ENV, capture_output=True, text=True, timeout=150)
        log(f"ready_lifter rc={r.returncode} {r.stdout.strip()!r} {r.stderr.strip()[-300:]!r}")

    while True:
        try:
            mode, mc = cc_status()
        except Exception as e:
            mode, mc = None, False
            log(f"status error {e!r}")
        now = time.monotonic()
        if mode != prev:
            since, prev = now, mode
            fired_for = None
        ok = node.ready()
        if mode == "teleop" and dashboard_adjusted_recently():
            if fired_for != mode:
                log("dashboard entry handled lifter")
            fired_for = mode
        if mc and ok is False and fired_for != mode and now - last_fire > COOLDOWN:
            if mode == "teleop" and now - since > TELEOP_SETTLE:
                with (DASHBOARD / "lifter-action.lock").open("a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        fired_for = mode
                        if not dashboard_adjusted_recently():
                            fire("teleop", "teleop entered with lifter not in place")
        time.sleep(2)


if __name__ == "__main__":
    main()
