"""Bounded local fan-out of existing native CDR frames; never opens a robot connection."""
from collections import deque
import json
import os
from pathlib import Path
import socket
import stat
import struct
import threading
import time

DEFAULT_SOCKET = '/home/ubuntu/zihan/data/cruzr_pico/episodes/shared_native.sock'
MAX_HEADER = 8 * 1024**2
MAX_PAYLOAD = 32 * 1024**2


def frame(event, payload=b''):
    header=json.dumps({**event,'compressed_bytes':len(payload)},separators=(',',':')).encode()
    return struct.pack('<I',len(header))+header+payload


def exact(sock, size):
    chunks=[]
    while size:
        data=sock.recv(size)
        if not data:raise EOFError('Shared native source disconnected')
        chunks.append(data);size-=len(data)
    return b''.join(chunks)


class Subscriber:
    def __init__(self,sock,host,topics,budget):
        self.sock=sock;self.host=host;self.topics=set(topics);self.budget=budget
        self.queue=deque();self.pending=0;self.condition=threading.Condition();self.closed=False

    def close(self):
        with self.condition:
            self.closed=True;self.queue.clear();self.pending=0;self.condition.notify_all()
        try:self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        self.sock.close()

    def offer(self,data):
        with self.condition:
            if self.closed:return False
            if self.pending+len(data)>self.budget:return False
            self.queue.append(data);self.pending+=len(data);self.condition.notify()
        return True

    def run(self):
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda:self.closed or self.queue,timeout=1)
                    if self.closed:return
                    if not self.queue:continue
                    data=self.queue.popleft()
                self.sock.sendall(data)
                with self.condition:self.pending=max(0,self.pending-len(data))
        except OSError:pass
        finally:self.close()


class NativeStreamHub:
    def __init__(self,path,*,budget=16*1024**2,max_clients=4):
        self.path=Path(path);self.budget=budget;self.max_clients=max_clients
        self.lock=threading.Lock();self.clients=[];self.ready={};self.stopped=threading.Event()
        self.history={};self.history_bytes={};self.history_budget=8*1024**2
        self.stats={'accepted':0,'slow_disconnects':0,'rejected':0,'frames_shared':0,'bytes_shared':0}
        if self.path.exists() or self.path.is_symlink():
            info=self.path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid():raise RuntimeError('Unsafe shared socket path')
            self.path.unlink()  # Caller holds the recorder root singleton lock.
        self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.socket.bind(str(self.path));self.path.chmod(0o600)
        self.socket.listen(max_clients);self.socket.settimeout(.5)
        self.thread=threading.Thread(target=self.accept,name='native-local-hub',daemon=True);self.thread.start()

    def accept(self):
        while not self.stopped.is_set():
            try:sock,_=self.socket.accept()
            except socket.timeout:continue
            except OSError:break
            try:
                sock.settimeout(2)
                _,uid,_=struct.unpack('3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid!=os.getuid():raise ValueError('Shared reader must have recorder UID')
                size=struct.unpack('<I',exact(sock,4))[0]
                if not 0<size<65536:raise ValueError('Invalid subscription')
                request=json.loads(exact(sock,size));host=request['host'];topics=request['topics']
                if not isinstance(topics,dict) or len(topics)>256:raise ValueError('Invalid topics')
                with self.lock:
                    self.clients=[c for c in self.clients if not c.closed]
                    ready=[v for (h,_),v in self.ready.items() if h==host]
                    catalog={k:v for r in ready for k,v in r.get('catalog',{}).items() if k in topics and topics[k]==v.get('type')}
                    if not catalog:raise ValueError('Requested shared source not ready')
                    if len(self.clients)>=self.max_clients:raise ValueError('Shared subscriber limit')
                    missing={t:'Not covered by shared native source' for t in topics if t not in catalog}
                    definitions={k:v for r in ready for k,v in r.get('definitions',{}).items()}
                    client=Subscriber(sock,host,catalog,self.budget)
                    assert client.offer(frame({'event':'ready','catalog':catalog,'definitions':definitions,
                        'errors':missing,'control_publishers':0,'transport':'local_shared_native_cdr',
                        'shared_source_streams':[s for (h,s) in self.ready if h==host],
                        'pre_roll_scope':'up to 2s motion only; bounded 8MiB; no camera pre-roll',
                        'pre_roll_available_s':min(2,time.monotonic()-self.history[host][0][0]) if self.history.get(host) else 0}))
                    for when,topic,data in self.history.get(host,()):
                        if time.monotonic()-when<=2 and topic in client.topics and not client.offer(data):raise ValueError('Diagnostic pre-roll exceeds budget')
                    self.clients.append(client);self.stats['accepted']+=1
                threading.Thread(target=client.run,name='native-local-subscriber',daemon=True).start()
            except (OSError,ValueError,KeyError,TypeError,EOFError):
                with self.lock:self.stats['rejected']+=1
                sock.close()

    def publish(self,host,stream,event,payload=b'',packet=None):
        # Called only by relay reader threads, never blocks on subscriber I/O.
        with self.lock:
            if event.get('event')=='ready':self.ready[(host,stream)]=event.copy()
            topic=event.get('topic')
            clients=[c for c in self.clients if not c.closed and c.host==host and topic in c.topics]
            cache=bool(topic and host.endswith('192.168.11.2'))
            if not clients and not cache:return
            data=b''.join(packet) if packet is not None else frame(event,payload)
            if cache:
                now=time.monotonic();history=self.history.setdefault(host,deque())
                history.append((now,topic,data));self.history_bytes[host]=self.history_bytes.get(host,0)+len(data)
                while history and (now-history[0][0]>2 or self.history_bytes[host]>self.history_budget):
                    self.history_bytes[host]-=len(history.popleft()[2])
            for c in clients:
                if not c.offer(data):
                    self.stats['slow_disconnects']+=1;c.close()
                else:self.stats['frames_shared']+=1;self.stats['bytes_shared']+=len(data)

    def disconnect(self,host,stream):
        with self.lock:
            self.ready.pop((host,stream),None)
            self.history.pop(host,None);self.history_bytes.pop(host,None)
            for c in self.clients:
                if c.host==host:c.close()

    def status(self):
        with self.lock:
            return {**self.stats,'clients':sum(not c.closed for c in self.clients),
                    'pending_bytes':sum(c.pending for c in self.clients if not c.closed),
                    'motion_pre_roll_bytes':sum(self.history_bytes.values()),
                    'socket':str(self.path),'extra_robot_readers':0}

    def close(self):
        self.stopped.set();self.socket.close()
        with self.lock:
            for c in self.clients:c.close()
        self.thread.join(timeout=2)
        self.path.unlink(missing_ok=True)


class SocketProcess:
    """The existing relay API, backed by a local socket rather than a subprocess."""
    def __init__(self,path,host,topics):
        self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.returncode=None
        try:
            self.socket.settimeout(3);self.socket.connect(str(path))
            request=json.dumps({'host':host,'topics':topics}).encode()
            self.socket.sendall(struct.pack('<I',len(request))+request)
            self.socket.settimeout(10);self.stdout=self.socket.makefile('rb')
        except BaseException:self.socket.close();raise

    def poll(self):return self.returncode

    def close(self):
        self.returncode=0
        try:self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        self.socket.close()
