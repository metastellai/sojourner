#!/usr/bin/env python3
"""Share P6000's existing recorder thumbnails through the dashboard cache."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import stat
import tempfile
import threading
import time

SOURCE_DIR = Path.home() / "zihan/data/cruzr_pico/episodes/preview"
FRAME_DIR = Path("/tmp/cruzr_dashboard_frames")
CAMERAS = {"stereo": "head", "wrist_left": "wrist_left", "wrist_right": "wrist_right"}
MAX_BYTES = 2 * 1024 * 1024
MAX_AGE_NS = 4_000_000_000


def identity(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns


def recent(info, now):
    return stat.S_ISREG(info.st_mode) and 0 <= now - info.st_mtime_ns < MAX_AGE_NS


class SharedCache:
    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.last_source = {}
        self.last_write = {}

    def transfer(self, camera, name, now):
        source = self.source / f"{camera}.jpg"
        target = self.target / f"{name}.jpg"
        existing = target.lstat() if target.exists() or target.is_symlink() else None
        if existing is not None and existing.st_uid != os.getuid():
            return
        if existing is not None and recent(existing, now) and identity(existing) != self.last_write.get(name):
            return  # Prefer a fresh frame already coming from the existing fanout.
        with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            key = identity(info)
            if not recent(info, now) or not 0 < info.st_size <= MAX_BYTES:
                return
            if self.last_source.get(name) == key and existing is not None and recent(existing, now):
                return
            jpeg = stream.read(MAX_BYTES + 1)
        if len(jpeg) != info.st_size or not (jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")):
            return
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.target, prefix=f".{name}-", delete=False) as stream:
                temp = Path(stream.name)
                stream.write(jpeg)
                stream.flush()
                os.utime(stream.fileno(), ns=(info.st_mtime_ns, info.st_mtime_ns))
                staged = identity(os.fstat(stream.fileno()))
            latest = target.lstat() if target.exists() or target.is_symlink() else None
            if latest is not None and recent(latest, time.time_ns()) and identity(latest) != self.last_write.get(name):
                return
            temp.replace(target)
            self.last_source[name], self.last_write[name] = key, staged
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def refresh(self):
        now = time.time_ns()
        for camera, name in CAMERAS.items():
            try:
                self.transfer(camera, name, now)
            except OSError:
                pass  # The recorder may be rotating or restarting its preview.


def main():
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    FRAME_DIR.mkdir(exist_ok=True)
    if FRAME_DIR.is_symlink() or FRAME_DIR.stat().st_uid != os.getuid():
        raise RuntimeError("Unexpected dashboard frame directory owner or symlink")
    bridge = SharedCache(SOURCE_DIR, FRAME_DIR)
    print("Dashboard JPEG cache: reuse the recorder's existing P6000 thumbnails, at most 2 Hz.", flush=True)
    while not stop.is_set():
        bridge.refresh()
        stop.wait(.5)


if __name__ == "__main__":
    main()
