"""Share the existing P6000 camera-fanout JPEG snapshots across all clients."""
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import threading
import time

FANOUT_DIR = Path("/tmp/cruzr_dashboard_frames")
FANOUT_NAMES = {"stereo": "head", "wrist_left": "wrist_left", "wrist_right": "wrist_right"}
MAX_BYTES = 2 * 1024 * 1024
MAX_AGE = 4.0


@dataclass(frozen=True, slots=True)
class JPEG:
    stamp: int
    inode: int
    data: bytes

    @property
    def version(self):
        return f"{self.stamp:x}-{self.inode:x}"

    def fresh(self, now):
        return 0 <= now - self.stamp / 1e9 < MAX_AGE


class PreviewCache:
    def __init__(self, folder=FANOUT_DIR):
        self.folder = folder
        self.lock = threading.Lock()
        self.checked = float("-inf")
        self.frames = {}

    def refresh(self):
        """At most one local cache scan per 500 ms, independent of browser count."""
        with self.lock:
            now = time.monotonic()
            if now - self.checked >= .5:
                self.checked = now
                for camera, name in FANOUT_NAMES.items():
                    fresh = self._read(name, self.frames.get(camera))
                    if fresh is None:
                        self.frames.pop(camera, None)
                    else:
                        self.frames[camera] = fresh
            now_wall = time.time()
            return {camera: frame.version for camera, frame in self.frames.items() if frame.fresh(now_wall)}

    def get(self, camera):
        with self.lock:
            frame = self.frames.get(camera)
            return frame if frame and frame.fresh(time.time()) else None

    def _read(self, name, previous):
        path = self.folder / f"{name}.jpg"
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
                    return None
                if previous and (previous.stamp, previous.inode) == (info.st_mtime_ns, info.st_ino):
                    return previous
                value = stream.read(MAX_BYTES + 1)
            if len(value) == info.st_size and value.startswith(b"\xff\xd8") and value.endswith(b"\xff\xd9"):
                return JPEG(info.st_mtime_ns, info.st_ino, value)
        except OSError:
            return None
        return None
