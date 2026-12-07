"""Explicit RGB simulation for the unchanged production recorder; domain193/localhost only."""

import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path

if os.environ.get("ROS_DOMAIN_ID") != "193" or os.environ.get("ROS_LOCALHOST_ONLY") != "1":
    raise SystemExit("isolated localhost domain193 required")
import rclpy
from quest_msgs.msg import Joysticks
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image
from std_msgs.msg import Bool

root = Path("/data")
root.mkdir(exist_ok=True)
(root / "SIMULATION_ONLY.json").write_text(
    json.dumps({"simulation_only": True, "not_training_data": True, "robot_connected": False})
    + "\n"
)
log = (root / "simulated_rgb_recorder.log").open("w")
proc = subprocess.Popen(
    ["/bin/bash", "/opt/data-collection/entrypoint.sh", "recorder"],
    stdout=log,
    stderr=subprocess.STDOUT,
)
rclpy.init()
node = rclpy.create_node("portable_simulated_rgb_pico")
joy = node.create_publisher(Joysticks, "/pico_vr/joy_data", qos_profile_sensor_data)
enable = node.create_publisher(Bool, "/mc/teleoperation/enable", qos_profile_sensor_data)
cameras = {
    name: node.create_publisher(
        Image, "/sensor/camera/" + name + "/color/raw", qos_profile_sensor_data
    )
    for name in ["stereo", "wrist_left", "wrist_right"]
}
counter = 0
last_camera = 0


def pump(seconds, b=False):
    global counter, last_camera
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise RuntimeError((root / "simulated_rgb_recorder.log").read_text())
        msg = Joysticks()
        msg.hands[1].b_button = b
        joy.publish(msg)
        enable.publish(Bool(data=True))
        if time.monotonic() - last_camera > 0.1:
            for name, pub in cameras.items():
                im = Image(
                    height=12,
                    width=16,
                    encoding="rgb8",
                    step=48,
                    data=[counter % 256, 0, 128] * (12 * 16),
                )
                im.header.frame_id = "SIMULATION_ONLY_" + name
                im.header.stamp = node.get_clock().now().to_msg()
                pub.publish(im)
            counter += 1
            last_camera = time.monotonic()
        rclpy.spin_once(node, timeout_sec=0.02)


try:
    pump(5)
    pump(1, True)
    pump(2)
    st = json.loads((root / "episodes/status.json").read_text())
    assert st["recording"], st
    pump(1, True)
    pump(1)
    # Begin a second simulated segment, then exercise SIGTERM flush while recording.
    pump(1, True)
    pump(1)
    active = json.loads((root / "episodes/status.json").read_text())
    assert active["recording"], active
    proc.terminate()
    assert proc.wait(timeout=30) == 0
    sessions = sorted((root / "episodes").glob("teleop_*/session.json"))
    assert len(sessions) == 2
    shutdown = json.loads(sessions[1].read_text())
    assert shutdown["stop_reason"] == "recorder_shutdown" and shutdown["writer_error"] is None, (
        shutdown
    )
    session = sessions[0]
    meta = json.loads(session.read_text())
    assert meta["phase"] == "finished" and meta["stop_reason"] == "pico_b_button", meta
    assert not meta["data_complete"], "Synthetic partial data must not claim robot-complete data"
    assert (
        meta["identity"]["model"]["sha256"]
        == "06083544f182b9336ad6f40040a5a79955c19897cb0b78d9f597888dce0c2fa0"
    )
    assert meta["identity"]["portable_adapter"]["raw_only"] is True
    camera_db = next((session.parent / "camera_raw").glob("*.db3"))
    with sqlite3.connect("file:" + str(camera_db) + "?mode=ro&immutable=1", uri=True) as db:
        check = db.execute("PRAGMA quick_check").fetchone()
        rows = db.execute(
            "SELECT t.name,t.type,COUNT(m.id) FROM topics t "
            "JOIN messages m ON t.id=m.topic_id GROUP BY t.id"
        ).fetchall()
    assert check == ("ok",)
    assert len(rows) == 3 and all(n > 0 for _, _, n in rows), rows
    result = {
        "passed": True,
        "simulation_only": True,
        "session": str(session),
        "camera_topics": rows,
        "sqlite_quick_check": "ok",
        "stop_reason": meta["stop_reason"],
        "active_SIGTERM_stop_reason": shutdown["stop_reason"],
        "active_SIGTERM_writer_error": shutdown["writer_error"],
        "data_complete": meta["data_complete"],
        "external_connections": 0,
        "note": "synthetic sensor_msgs/Image; real robot shm_msgs/ImageXm "
        "and camera bandwidth not tested",
    }
    (root / "SIMULATED_RGB_RESULT.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result), flush=True)
finally:
    if proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=30)
    log.close()
    node.destroy_node()
    rclpy.shutdown()
