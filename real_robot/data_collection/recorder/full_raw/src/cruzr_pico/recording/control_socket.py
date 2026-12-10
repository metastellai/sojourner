"""Local request queue. Only the ROS thread changes recorder state."""
import json
import os
import queue
import socket
import threading
import time
import uuid
from pathlib import Path


class ControlSocket:
    def __init__(self, path):
        self.path = Path(path)
        self.requests = queue.Queue(maxsize=8)
        self.stop = threading.Event()
        self.path.unlink(missing_ok=True)
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self.sock.listen(8)
        self.sock.settimeout(.3)
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2)
                try:
                    raw = b''
                    while not raw.endswith(b'\n') and len(raw) < 4096:
                        chunk = conn.recv(4096)
                        if not chunk: break
                        raw += chunk
                    request = json.loads(raw)
                    if request.get('action') not in ('start', 'stop'):
                        raise ValueError('Unknown recording command')
                    request['deadline'] = time.monotonic()+3
                    request['reply'] = queue.Queue(1)
                    self.requests.put_nowait(request)
                    try:
                        reply = request['reply'].get(timeout=25)
                    except queue.Empty:
                        reply = {'ok': False, 'error': 'Outcome pending; read recorder status before retrying'}
                    conn.sendall(json.dumps(reply, ensure_ascii=False).encode()+b'\n')
                except Exception as error:
                    try: conn.sendall(json.dumps({'ok': False, 'error': str(error)}).encode()+b'\n')
                    except OSError: pass

    def close(self):
        self.stop.set()
        self.sock.close()
        self.thread.join(timeout=1)
        self.path.unlink(missing_ok=True)


def request(path, action, **fields):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(30)
        sock.connect(str(path))
        sock.sendall(json.dumps({'id': uuid.uuid4().hex, 'action': action, **fields}).encode()+b'\n')
        data = b''
        while not data.endswith(b'\n') and len(data) < 65536:
            chunk = sock.recv(65536)
            if not chunk: break
            data += chunk
        return json.loads(data)
