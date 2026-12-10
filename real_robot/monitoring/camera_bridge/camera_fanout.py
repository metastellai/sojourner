#!/usr/bin/env python3
"""Single raw-camera subscriber and latest-frame fanout for Cruzr S2.

Each raw shm_msgs topic is subscribed exactly once.  The ROS callbacks only
replace a serialized latest sample; JPEG conversion happens in a worker
thread, so dashboard work cannot block the raw subscription.  Consumers use
the small CompressedImage topics or the atomic JPEG cache files.
"""
from __future__ import annotations

import io
import os
import threading
import time
import json
from pathlib import Path

import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from rclpy.serialization import deserialize_message
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import Header
from shm_msgs.msg import Image1m, Image2m
from latest_bgr_shm import LatestBGRWriter


FRAME_DIR = Path(os.environ.get("CRUZR_DASHBOARD_FRAME_DIR", "/tmp/cruzr_dashboard_frames"))
TOPICS = {
    "head": ("/sensor/camera/stereo/color/raw", Image2m),
    "waist": ("/sensor/camera/waist_front_rgbd/color/raw", Image1m),
    "wrist_left": ("/sensor/camera/wrist_left/color/raw", Image1m),
    "wrist_right": ("/sensor/camera/wrist_right/color/raw", Image1m),
}
DEPTH_TOPICS = {
    "head_depth": ("/sensor/camera/stereo/depth/raw", Image2m),
    "waist_depth": ("/sensor/camera/waist_front_rgbd/depth/raw", Image1m),
}


def _encoding(message) -> str:
    value = getattr(message.encoding, "data", message.encoding)
    size = int(getattr(message.encoding, "size", len(value)))
    return bytes(value[:size]).decode(errors="ignore").rstrip("\0").lower()


def to_bgr(message):
    h, w, step = int(message.height), int(message.width), int(message.step)
    raw = np.frombuffer(bytes(message.data)[: h * step], dtype=np.uint8).reshape(h, step)
    enc = _encoding(message)
    if enc.startswith("bgr8"):
        return raw[:, : w * 3].reshape(h, w, 3)
    if enc in {"yuv422_yuy2", "yuyv", "yuy2"}:
        packed = raw[:, : w * 2].reshape(h, w * 2).astype(np.float32)
        y0, u = packed[:, 0::4] - 16, packed[:, 1::4] - 128
        y1, v = packed[:, 2::4] - 16, packed[:, 3::4] - 128
        bgr = np.empty((h, w, 3), dtype=np.uint8)
        for col, y in ((0, y0), (1, y1)):
            bgr[:, col::2, 0] = np.clip(1.164 * y + 2.017 * u, 0, 255)
            bgr[:, col::2, 1] = np.clip(1.164 * y - 0.392 * u - 0.813 * v, 0, 255)
            bgr[:, col::2, 2] = np.clip(1.164 * y + 1.596 * v, 0, 255)
        return bgr
    raise ValueError(f"unsupported camera encoding {enc!r}")


def jpeg_from_message(message, quality=55):
    from PIL import Image
    bgr = to_bgr(message)
    output = io.BytesIO()
    Image.fromarray(bgr[:, :, ::-1], mode="RGB").save(
        output, format="JPEG", quality=int(quality))
    return output.getvalue()


class CameraFanout(Node):
    def __init__(self):
        super().__init__("cruzr_camera_fanout", enable_rosout=False,
                         start_parameter_services=False)
        self._latest = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._last_jpeg = {name: 0.0 for name in TOPICS}
        self._metrics = {name: {"raw_received": 0, "bgr_written": 0,
                                "jpeg_written": 0, "last_raw_ns": 0,
                                "last_bgr_ns": 0} for name in TOPICS}
        self._metrics_path = Path(os.environ.get(
            "CRUZR_FANOUT_METRICS", "/tmp/cruzr_camera_fanout_metrics.json"))
        self._pub = {name: self.create_publisher(CompressedImage,
                    f"/cruzr/camera/{name}/compressed", 1)
                     for name in TOPICS}
        self._bgr = {name: LatestBGRWriter(f"cruzr_{name}_bgr_shm")
                     for name in TOPICS}
        self._depth_pub = {name: self.create_publisher(typ,
                           f"/cruzr/camera/{name}/latest", 1)
                           for name, (_, typ) in DEPTH_TOPICS.items()}
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                         history=HistoryPolicy.KEEP_LAST)
        for name, (topic, typ) in TOPICS.items():
            # raw=True avoids constructing a second large Python shm message in
            # the callback; this is the only subscription to the raw topic.
            self.create_subscription(typ, topic,
                lambda data, key=name: self._on_raw(key, data), qos, raw=True)
        for name, (topic, typ) in DEPTH_TOPICS.items():
            self.create_subscription(typ, topic,
                lambda data, key=name: self._on_raw(key, data), qos, raw=True)
        self._worker = threading.Thread(target=self._worker_loop,
                                         name="camera-jpeg-fanout", daemon=True)
        self._worker.start()

    def _on_raw(self, key, data):
        with self._lock:
            self._latest[key] = bytes(data)
            metric = self._metrics.get(key)
            if metric is not None:
                metric["raw_received"] += 1
                metric["last_raw_ns"] = time.time_ns()
        self._wake.set()

    def _worker_loop(self):
        while not self._stop.is_set():
            self._wake.wait(0.05)
            self._wake.clear()
            self._drain_latest()

    def _drain_latest(self):
        with self._lock:
            samples = self._latest
            self._latest = {}
        if not samples:
            return
        FRAME_DIR.mkdir(parents=True, exist_ok=True)
        for key, serialized in samples.items():
            try:
                if key in DEPTH_TOPICS:
                    message = deserialize_message(serialized, DEPTH_TOPICS[key][1])
                    self._depth_pub[key].publish(message)
                    continue
                message = deserialize_message(serialized, TOPICS[key][1])
                bgr = to_bgr(message)
                self._bgr[key].write(bgr)
                with self._lock:
                    metric = self._metrics[key]
                    metric["bgr_written"] += 1
                    metric["last_bgr_ns"] = time.time_ns()
                now = time.monotonic()
                # Dashboard is deliberately low-rate. Never let JPEG work
                # reduce the BGR latest-frame rate consumed by inference.
                if now - self._last_jpeg[key] < 0.10:
                    continue
                self._last_jpeg[key] = now
                jpg = jpeg_from_message(message, 40 if key == "head" else 55)
                if not jpg:
                    continue
                out = CompressedImage()
                out.header = Header()
                out.header.stamp = message.header.stamp
                out.format = "jpeg"
                out.data = jpg
                self._pub[key].publish(out)
                target = FRAME_DIR / f"{key}.jpg"
                tmp = target.with_name(target.name + f".{os.getpid()}.tmp")
                tmp.write_bytes(jpg)
                tmp.replace(target)
                with self._lock:
                    self._metrics[key]["jpeg_written"] += 1
            except Exception as exc:
                self.get_logger().warning(f"fanout {key} skipped: {type(exc).__name__}: {exc}")
        try:
            with self._lock:
                snapshot = {k: dict(v) for k, v in self._metrics.items()}
            tmp = self._metrics_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snapshot, sort_keys=True))
            tmp.replace(self._metrics_path)
        except OSError:
            pass

    def destroy_node(self):
        self._stop.set()
        self._wake.set()
        worker = getattr(self, "_worker", None)
        if worker is not None:
            worker.join(timeout=2.0)
        for writer in getattr(self, "_bgr", {}).values():
            writer.close()
        return super().destroy_node()


def main():
    rclpy.init()
    node = CameraFanout()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
