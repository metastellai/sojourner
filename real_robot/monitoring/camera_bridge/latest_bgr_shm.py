"""Lock-free-ish double-buffer latest BGR frame shared memory."""
from __future__ import annotations

import struct
from multiprocessing import shared_memory

HEADER = struct.Struct("<QIIII")  # sequence, height, width, channels, bytes
MAX_BYTES = 1920 * 1080 * 3
SLOT_BYTES = HEADER.size + MAX_BYTES
TOTAL_BYTES = SLOT_BYTES * 2


class LatestBGRWriter:
    def __init__(self, name: str):
        self.name = name
        try:
            self.shm = shared_memory.SharedMemory(name=name)
            if self.shm.size < TOTAL_BYTES:
                self.shm.close()
                self.shm.unlink()
                raise FileNotFoundError
        except FileNotFoundError:
            self.shm = shared_memory.SharedMemory(name=name, create=True,
                                                  size=TOTAL_BYTES)
        self.seq = 0

    def write(self, bgr) -> None:
        height, width, channels = map(int, bgr.shape)
        payload = bgr.tobytes(order="C")
        if channels != 3 or len(payload) > MAX_BYTES:
            return
        self.seq += 1
        slot = self.seq & 1
        offset = slot * SLOT_BYTES
        # Payload first; publishing the sequence in the header makes the slot
        # visible only after the complete BGR copy is present.
        self.shm.buf[offset + HEADER.size:offset + HEADER.size + len(payload)] = payload
        self.shm.buf[offset:offset + HEADER.size] = HEADER.pack(
            self.seq, height, width, channels, len(payload))

    def close(self):
        self.shm.close()


class LatestBGRReader:
    def __init__(self, name: str):
        self.name = name
        self.shm = None
        self.last_seq = 0

    def _open(self):
        if self.shm is None:
            try:
                self.shm = shared_memory.SharedMemory(name=self.name)
                # This process is a reader. Do not let its resource_tracker
                # unlink the producer-owned segment when inference exits.
                from multiprocessing import resource_tracker
                resource_tracker.unregister(self.shm._name, "shared_memory")
            except FileNotFoundError:
                return False
        return True

    def read(self):
        import numpy as np
        if not self._open():
            return None
        best = None
        for slot in (0, 1):
            offset = slot * SLOT_BYTES
            seq, height, width, channels, size = HEADER.unpack(
                self.shm.buf[offset:offset + HEADER.size])
            if seq <= self.last_seq or channels != 3 or size != height * width * channels:
                continue
            if height <= 0 or width <= 0 or size > MAX_BYTES:
                continue
            payload = bytes(self.shm.buf[offset + HEADER.size:offset + HEADER.size + size])
            seq2 = HEADER.unpack(self.shm.buf[offset:offset + HEADER.size])[0]
            if seq == seq2 and (best is None or seq > best[0]):
                best = (seq, height, width, payload)
        if best is None:
            return None
        seq, height, width, payload = best
        self.last_seq = seq
        return np.frombuffer(payload, dtype=np.uint8).reshape(height, width, 3).copy()

    def close(self):
        if self.shm is not None:
            self.shm.close()
            self.shm = None
