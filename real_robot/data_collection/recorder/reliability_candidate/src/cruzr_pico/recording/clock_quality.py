"""Read-only clock evidence. No clock-setting commands or ROS clients."""
from collections import deque
import copy
import csv
import io
import math
import subprocess
import threading
import time

HOSTS=('walker@192.168.11.2','walker@192.168.11.3')


def parse_chrony(text, now_wall_s, *, expected_source=None):
    rows=list(csv.reader(io.StringIO(text.strip())))
    if not rows or len(rows[0])<14:raise ValueError('Chrony tracking unavailable')
    tracking=rows[0];number=lambda i:float(tracking[i])
    if not all(math.isfinite(number(i)) for i in (2,3,4,5,6,12)):raise ValueError('Nonfinite chrony data')
    sources=[r for r in rows[1:] if len(r)>=7 and r[1]=='*']
    issues=[]
    if tracking[13].strip().lower()!='normal' or not 1<=number(2)<=15:issues.append('clock_not_synchronized')
    age=now_wall_s-number(3)
    if not -2<=age<=max(180,number(12)*3):issues.append('clock_reference_stale')
    if abs(number(4))>.02 or abs(number(5))>.02:issues.append('clock_offset_over_20ms')
    if len(sources)!=1 or int(sources[0][5])==0:issues.append('no_selected_clock_source')
    if expected_source and (not sources or sources[0][2]!=expected_source):issues.append('unexpected_board_clock_source')
    return {'verified':not issues,'issues':issues,'system_offset_s':number(4),
            'last_offset_s':number(5),'reference_age_s':age,
            'selected_source':sources[0][2] if sources else None,
            'reach':sources[0][5] if sources else None,'leap_status':tracking[13]}


class BoardClockMonitor:
    def __init__(self,enabled=True,interval=30):
        self.enabled=enabled;self.interval=interval;self.lock=threading.Lock();self.boards={};self.failure_generation=0
        self.stop=threading.Event()
        self.thread=None
        if enabled:
            self.thread=threading.Thread(target=self.run,name='board-clock-evidence',daemon=True);self.thread.start()

    def run(self):
        while not self.stop.is_set():
            for host in HOSTS:
                if self.stop.is_set():break
                try:
                    command='timeout --kill-after=1s 3s chronyc -n -c tracking && timeout --kill-after=1s 3s chronyc -n -c sources'
                    p=subprocess.run(['ssh','-n','-o','BatchMode=yes','-o','ConnectTimeout=3',
                        '-o','ServerAliveInterval=3','-o','ServerAliveCountMax=1',host,command],
                        capture_output=True,text=True,timeout=10)
                    if p.returncode:raise ValueError('Chrony query failed: '+p.stderr[-300:])
                    value=parse_chrony(p.stdout,time.time(),expected_source='192.168.11.2' if host==HOSTS[1] else None)
                except (OSError,ValueError,subprocess.TimeoutExpired) as error:
                    value={'verified':False,'issues':['clock_evidence_unavailable'],'error':str(error)}
                value['checked_monotonic_ns']=time.monotonic_ns();value['checked_wall_ns']=time.time_ns()
                with self.lock:
                    self.boards[host]=value
                    if not value['verified']:self.failure_generation+=1
            self.stop.wait(self.interval)

    def snapshot(self):
        if not self.enabled:return {'verified':False,'isolated_validation':True,'boards':{}}
        with self.lock:boards=copy.deepcopy(self.boards);generation=self.failure_generation
        now=time.monotonic_ns();issues=[]
        for host in HOSTS:
            value=boards.get(host)
            if not value or not value.get('verified') or not 0<=now-value.get('checked_monotonic_ns',0)<90_000_000_000:issues.append(host)
        return {'verified':not issues,'failure_generation':generation,'unverified_hosts':issues,'boards':boards,
                'hardware_exposure_sync_claimed':False}

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(timeout=12)


class ClockDiscontinuity:
    def __init__(self,threshold_ns=20_000_000):
        self.threshold_ns=threshold_ns;self.lock=threading.Lock();self.last={};self.events=deque(maxlen=64);self.total=0

    def observe(self,item):
        origin=item[5] if len(item)>5 else {}
        host=origin.get('host','p6000')
        wall=origin.get('source_receive_wall_ns',item[3]);mono=origin.get('source_receive_monotonic_ns',item[4])
        if not isinstance(wall,int) or not isinstance(mono,int) or min(wall,mono)<=0:return
        with self.lock:
            previous=self.last.get(host)
            # Independent streams can arrive out of order. Do not interpret reordering as a step.
            if previous and mono<=previous[1]:
                if previous[1]-mono>5_000_000_000:
                    self.total+=1;self.events.append({'index':self.total,'host':host,'reason':'source_monotonic_reset',
                        'previous_source_monotonic_ns':previous[1],'source_monotonic_ns':mono,'topic':item[0]})
                    self.last[host]=(wall,mono)
                return
            if previous:
                elapsed=mono-previous[1];step=(wall-previous[0])-elapsed
                if abs(step)>self.threshold_ns+int(elapsed*.0005):
                    self.total+=1;self.events.append({'index':self.total,'host':host,'wall_step_ns':step,
                        'previous_source_monotonic_ns':previous[1],'source_monotonic_ns':mono,'topic':item[0]})
            self.last[host]=(wall,mono)

    def report(self,since=0):
        with self.lock:return {'jump_count':max(0,self.total-since),'total_jump_count':self.total,
            'events':[dict(e) for e in self.events if e['index']>since],
            'event_history_truncated':self.total-since>len(self.events),'step_threshold_ns':self.threshold_ns}


def require_clock_quality(meta,allow_validation=False):
    quality=meta.get('clock_quality',{})
    if not allow_validation and quality.get('verified') is not True:
        raise ValueError('Clock quality unverified or anomalous; formal training export blocked')
    if not allow_validation and quality.get('jump_count',0):
        raise ValueError('Clock discontinuity detected; formal training export blocked')


def segment_quality(initial,current,jumps,reason=None):
    return {**jumps,'initial_boards':initial,'final_boards':current,
        'verified':bool(initial.get('verified') and current.get('verified')
            and not jumps.get('jump_count') and reason!='clock_anomaly'
            and current.get('failure_generation',0)==initial.get('failure_generation',0))}
