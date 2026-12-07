"""Lossless CDR transport from a robot-local ROS subscriber over SSH.

No ROS publishers, service clients, camera/device configuration, or files on the
robot. Camera CDR is compressed for transport only and restored byte for byte.
"""
import json
from pathlib import Path
import shlex
import subprocess
import struct
import threading
import time
from cpp_reader_bootstrap import BOOTSTRAP
from motion_aux_watchdog import guarded_command


ZSTD_HELPER = r'''
import ctypes
_zstd=ctypes.CDLL('libzstd.so.1')
_zstd.ZSTD_compressBound.argtypes=[ctypes.c_size_t];_zstd.ZSTD_compressBound.restype=ctypes.c_size_t
_zstd.ZSTD_compress.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int];_zstd.ZSTD_compress.restype=ctypes.c_size_t
_zstd.ZSTD_decompress.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t];_zstd.ZSTD_decompress.restype=ctypes.c_size_t
_zstd.ZSTD_isError.argtypes=[ctypes.c_size_t];_zstd.ZSTD_isError.restype=ctypes.c_uint
def zstd_compress(data):
 out=ctypes.create_string_buffer(_zstd.ZSTD_compressBound(len(data)))
 size=_zstd.ZSTD_compress(out,len(out),data,len(data),1)
 if _zstd.ZSTD_isError(size):raise RuntimeError('zstd compression failed')
 return out.raw[:size]
def zstd_decompress(data,raw_size):
 if not 0<raw_size<32*1024**2:raise ValueError('invalid raw frame size')
 out=ctypes.create_string_buffer(raw_size)
 size=_zstd.ZSTD_decompress(out,raw_size,data,len(data))
 if _zstd.ZSTD_isError(size) or size!=raw_size:raise RuntimeError('zstd CDR restoration failed')
 return out.raw[:size]
'''


class RawRemoteRelay:
    def __init__(self, host, topics, sink, directory, camera_max_hz=0., stream_id='all', hub=None):
        self.hub=hub
        self._closing=False
        self.started_monotonic=time.monotonic()
        self.host = host
        self.stream_id = stream_id
        self.identity = host+'#'+stream_id
        self.sink = sink
        self.path = Path(directory)
        self.report = {"host": host, "stream_id":stream_id, "topics_requested": topics, "messages": 0,
                       "transport": "ssh_zstd_lossless_native_CDR", "errors": {}}
        namespace = {}
        exec(ZSTD_HELPER, namespace)
        self.decompress = namespace["zstd_decompress"]
        reader_manifest=Path(__file__).with_name('native_reader_manifest.json')
        if not reader_manifest.exists() or camera_max_hz!=0:
            raise RuntimeError('Live Python raw relay retired; pinned native reader and unlimited raw capture required')
        if stream_id not in ('commands','telemetry','cameras'):
            raise ValueError('Explicit singleton reader stream required')
        manifest=json.loads(reader_manifest.read_text())
        from native_reader_deploy import runtime_binary, validate_manifest_sources
        validate_manifest_sources(manifest)
        entry=manifest['hosts'][host]
        expected=entry['binary_sha256']
        binary=runtime_binary(entry)
        motion=host=='walker@192.168.11.2'
        code=(f'TOPICS={topics!r}\nEXPECTED_BINARY_SHA={expected!r}\nSTREAM_ID={stream_id!r}\n'
              f'NATIVE_BINARY={binary!r}\nMOTION_PROJECT={motion!r}\n'+BOOTSTRAP)
        self.report['transport']='ssh_native_cpp_cdr_with_dds_publication_time'
        worker = ['python3', '-B', '-u', '-c', code]
        if motion:
            worker = guarded_command(worker, rss_mib=384, address_mib=1536, lifetime=24*60*60,
                                     ready_executable=binary)
        inner = 'source /opt/ros/humble/setup.bash && exec ' + shlex.join(worker)
        from native_reader_deploy import launch_code
        remote='python3 -c '+shlex.quote(launch_code(manifest['hosts'][host],inner))
        self.stderr = self.path.with_suffix(".stderr").open("wb")
        self.process = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", host, remote],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr)
        self.thread = threading.Thread(target=self.read, name="blackbox-native-" + host)
        self.thread.start()

    def read(self):
        try:
            while True:
                prefix = self.process.stdout.read(4)
                if not prefix:
                    break
                if len(prefix) != 4:
                    raise ValueError("truncated native header")
                size = struct.unpack("<I", prefix)[0]
                if not 0 < size < 8 * 1024**2:
                    raise ValueError("invalid native header length")
                header = self.process.stdout.read(size)
                if len(header) != size:
                    raise ValueError("truncated native metadata")
                event = json.loads(header)
                compressed_size = event.pop("compressed_bytes")
                if not 0 <= compressed_size < 32 * 1024**2:
                    raise ValueError("invalid native payload length")
                compressed = self.process.stdout.read(compressed_size)
                if len(compressed) != compressed_size:
                    raise ValueError("truncated native payload")
                if self.hub is not None:self.hub.publish(self.host,self.stream_id,event,compressed,packet=(prefix,header,compressed))
                if "event" in event:
                    if event["event"] == "ready":
                        definitions = event.pop("definitions", {})
                        for name, content in definitions.items():
                            relative = Path(name)
                            if relative.is_absolute() or ".." in relative.parts:
                                raise ValueError("invalid interface path")
                            target = self.path.parent / "native_interfaces" / self.host.split("@")[-1] / relative
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_text(content)
                        event["saved_interface_files"] = len(definitions)
                    if getattr(self,'shared_local',False) and event.get('errors'):
                        self.report['errors']['shared_coverage']=event['errors']
                    self.report[event["event"]] = event
                    continue
                data = compressed if event.get('codec') == 'raw' else self.decompress(compressed, event["raw_bytes"])
                if len(data) != event["raw_bytes"]:
                    raise ValueError("native CDR length mismatch")
                if "raw_sha256" in event:
                    import hashlib
                    digest = hashlib.sha256(data).hexdigest()
                    if digest != event["raw_sha256"]:
                        raise ValueError("native CDR checksum mismatch")
                    self.report.setdefault("verified_raw_sha256", {})[event["topic"]] = digest
                provenance = {"host": self.host, "source_receive_wall_ns": event["source_receive_wall_ns"],
                    "source_receive_monotonic_ns": event["source_receive_monotonic_ns"],
                    "source_sequence": event["source_sequence"]}
                for name in ('dds_source_timestamp_ns','dds_received_timestamp_ns','publisher_gid'):
                    if name in event:provenance[name]=event[name]
                self.sink.put((event["topic"], event["type"], data,
                               time.time_ns(), time.monotonic_ns(), provenance))
                self.report["messages"] += 1
                self.report.setdefault("last_received_monotonic", {})[event["topic"]] = time.monotonic()
        except Exception as exc:
            if not self._closing:self.report["errors"]["reader"] = repr(exc)
        finally:
            if self.hub is not None:self.hub.disconnect(self.host,self.stream_id)
            if getattr(self,'shared_local',False) and not self._closing:
                self.process.returncode=75
                self.report['errors'].setdefault('source','Shared native source disconnected; segment incomplete')

    def close(self):
        self._closing=True
        try:
            self.process.stdin.write(b"q")
            self.process.stdin.flush()
            self.process.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            self.process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            self.report["errors"]["shutdown"] = "SSH observer did not acknowledge shutdown"
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self.thread.join(timeout=3)
        self.stderr.close()
        self.report["returncode"] = self.process.returncode
        if self.process.returncode and not self.report['errors']:
            tail=self.path.with_suffix('.stderr').read_text(errors='replace')[-700:]
            self.report['errors']['remote_exit']='exit '+str(self.process.returncode)+': '+tail.strip()
        self.path.with_suffix(".json").write_text(json.dumps(self.report, indent=2))
        return self.report


class SharedNativeRelay(RawRemoteRelay):
    """Legacy diagnostic reader of the formal recorder's local, bounded CDR fan-out."""
    def __init__(self,host,topics,sink,directory,socket_path=None):
        from shared_native import SocketProcess, DEFAULT_SOCKET
        self.hub=None;self._closing=False;self.shared_local=True
        self.host=host;self.stream_id='shared';self.identity=host+'#shared'
        self.started_monotonic=time.monotonic();self.sink=sink;self.path=Path(directory)
        self.report={'host':host,'stream_id':'shared','topics_requested':topics,'messages':0,
                     'transport':'local_shared_native_cdr','extra_robot_readers':0,'errors':{}}
        namespace={};exec(ZSTD_HELPER,namespace);self.decompress=namespace['zstd_decompress']
        self.process=SocketProcess(socket_path or DEFAULT_SOCKET,host,topics)
        self.thread=threading.Thread(target=self.read,name='diagnostic-shared-native',daemon=True);self.thread.start()

    def close(self):
        self._closing=True;self.process.close();self.thread.join(timeout=3)
        if self.thread.is_alive():self.report['errors']['shutdown']='Shared local reader did not stop'
        self.process.stdout.close()
        self.report['returncode']=0 if not self.report['errors'] else 75
        self.path.with_suffix('.json').write_text(json.dumps(self.report,indent=2))
        return self.report
