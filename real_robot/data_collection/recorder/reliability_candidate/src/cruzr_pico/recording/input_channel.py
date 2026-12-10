"""Private raw Pico input from the guarded factory publisher; never a VR client."""
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import time

GUARD_ROOT=Path('/home/ubuntu/miaoyi/cruzr_native_manipulation')
RAW_TOPIC='/cruzr/capture/raw_pico_input'
SPLIT_SCHEMA='cruzr_pico_b_split_v2'
SPLIT_BINARY='f396d3abdfb639736eb36a374f79437498e23ad472c68c67096d66648afbee80'
SPLIT_STATUS=Path('/run/cruzr-pico-b-split/identity.json')
SPLIT_IDENTITY=('backend_pid','boot_id','backend_start_ticks','backend_sha256',
                'source_id','mode','project_session','right_b_masked')


def split_status(path=SPLIT_STATUS, root=GUARD_ROOT):
    from project_input_lease import TOKEN, read_lease

    with path.open() as stream:
        info = os.fstat(stream.fileno())
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('Untrusted Pico split identity file')
        status = json.load(stream)
    if (status.get('schema') != SPLIT_SCHEMA or status.get('right_b_masked') is not True
            or status.get('backend_sha256') != SPLIT_BINARY
            or status.get('boot_id') != Path('/proc/sys/kernel/random/boot_id').read_text().strip()
            or not TOKEN.fullmatch(status['source_id'])
            or not 0 <= time.monotonic_ns() - status['updated_monotonic_ns'] < 500_000_000):
        raise ValueError('Unqualified or stale Pico split source')
    pid = status['backend_pid']
    if type(pid) is not int or pid <= 1:
        raise ValueError('Invalid Pico split process')
    stat_text = Path(f'/proc/{pid}/stat').read_text()
    fields = stat_text.rsplit(')', 1)[1].split()
    if len(fields) < 20 or fields[0] == 'Z' or fields[19] != status['backend_start_ticks']:
        raise ValueError('Pico split process identity changed')
    mode, session = status['mode'], status['project_session']
    if mode == 'project':
        lease = read_lease(root/'input_lease.json')
        if lease is None or lease['session'] != session:
            raise ValueError('Pico split project lease expired or changed')
    elif mode != 'factory' or session is not None:
        raise ValueError('Unknown Pico split mode')
    return status


def guard_status(root=GUARD_ROOT):
    status=json.loads((root/'capture_input_status.json').read_text())
    if status.get('schema')!='cruzr_capture_input_guard_v1' or status.get('right_b_masked') is not True:
        raise ValueError('B button is not isolated from the robot command path')
    if status.get('guard_sha256')!=hashlib.sha256((root/'backend_input_guard.py').read_bytes()).hexdigest():
        raise ValueError('Running input guard differs from installed code')
    if status.get('boot_id')!=Path('/proc/sys/kernel/random/boot_id').read_text().strip():
        raise ValueError('Input guard status belongs to a previous boot')
    try:os.kill(int(status['backend_pid']),0)
    except PermissionError:pass  # Root-owned backend, readable signed identity.
    return status


class RawInputChannel:
    def __init__(self,path,status_reader=split_status):
        self.path=Path(path);self.status_reader=status_reader;self.source=None;self.project_session=None;self.mode=None;self.sequence=0;self.rejected=0
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_PASSCRED,1)
        self.sock.setblocking(False);self.path.unlink(missing_ok=True);self.sock.bind(str(path));os.chmod(path,0o600)

    def current(self):
        if self.source is None:
            return False
        try:
            status = self.status_reader()
            return (status['source_id'] == self.source and status.get('mode') == self.mode
                    and status.get('project_session') == self.project_session)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False

    def accept(self,event,credentials,*,now_ns=None):
        if not isinstance(event, dict):
            raise ValueError('Invalid Pico packet')
        status=self.status_reader();pid,uid,_=credentials
        now_ns=time.monotonic_ns() if now_ns is None else now_ns
        if uid!=0 or pid!=status['backend_pid'] or event.get('backend_pid')!=pid:
            raise ValueError('Raw input is not from the guarded root backend')
        if event.get('source_id') != status['source_id']:
            raise ValueError('Raw input source identity changed')
        if not 0<=now_ns-event['monotonic_ns']<=500_000_000:
            raise ValueError('Stale/future raw input')
        if status.get('schema') == SPLIT_SCHEMA:
            if (event.get('schema') != SPLIT_SCHEMA or type(event.get('right_b')) is not bool
                    or any(event.get(key) != status[key] for key in SPLIT_IDENTITY)):
                raise ValueError('Invalid Pico B split event')
        # The injected isolated reader can still exercise legacy raw fixtures.
        elif (event.get('schema') != 'cruzr_capture_raw_pico_v1'
              or not isinstance(event.get('left'),dict) or not isinstance(event.get('right'),dict)):
            raise ValueError('Invalid isolated joystick packet')
        session,mode=status.get('project_session'),status.get('mode')
        source=event['source_id']
        changed=(source!=self.source or session!=getattr(self,'project_session',None)
                 or mode!=getattr(self,'mode',None))
        sequence=event['sequence']
        if type(sequence) is not int or sequence <= 0 or (not changed and sequence <= self.sequence):
            raise ValueError('Repeated/reversed raw input')
        gap=not changed and sequence != self.sequence+1
        self.source,self.project_session,self.mode,self.sequence=source,session,mode,sequence
        return {**event,'source_changed':changed,'sequence_gap':gap}

    def poll(self):
        latest=[]
        for _ in range(256):
            try:data,anc,flags,_=self.sock.recvmsg(16384,socket.CMSG_SPACE(struct.calcsize('3i')))
            except BlockingIOError:break
            try:
                creds=next(struct.unpack('3i',v) for level,kind,v in anc if level==socket.SOL_SOCKET and kind==socket.SCM_CREDENTIALS)
                if flags&socket.MSG_TRUNC:raise ValueError('Truncated raw input')
                latest.append(self.accept(json.loads(data),creds))
            except (ValueError,KeyError,StopIteration,TypeError,OSError,AttributeError):self.rejected+=1
        return latest

    def close(self):
        self.sock.close();self.path.unlink(missing_ok=True)
