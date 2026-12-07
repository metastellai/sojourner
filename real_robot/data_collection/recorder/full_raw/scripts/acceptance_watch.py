"""Bounded, passive soak audit. Reads existing status; never starts robot actions."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time


def read_json(path):
    with Path(path).open() as f:text=f.read(1024*1024+1)
    if len(text)>1024*1024:raise ValueError('Oversized status')
    return json.loads(text)


def motion_status():
    code="""import json,time
from pathlib import Path
out={}
for name,path in [('resources','/var/lib/cruzr_resource_guard/status.json'),('controller','/tmp/cruzr_native_manipulation_monitor.json')]:
 with Path(path).open() as f:text=f.read(1048577)
 if len(text)>1048576:raise ValueError('Oversized status')
 out[name]=json.loads(text)
out['now_monotonic_ns']=time.monotonic_ns()
print(json.dumps(out))
"""
    import shlex
    command='sudo -n timeout --kill-after=1s 5s python3 -c '+shlex.quote(code)
    p=subprocess.run(['ssh','-n','-o','BatchMode=yes','-o','ConnectTimeout=3',
        '-o','ServerAliveInterval=3','-o','ServerAliveCountMax=1','walker@192.168.11.2',command],
        capture_output=True,text=True,timeout=10)
    if p.returncode:raise RuntimeError('Resource read failed: '+p.stderr[-300:])
    return json.loads(p.stdout)


def atomic(path,data):
    pending=path.with_suffix('.pending');pending.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n');pending.replace(path)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('/home/ubuntu/zihan/data/cruzr_pico/episodes'))
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--duration',type=float,default=14400)
    p.add_argument('--interval',type=float,default=30)
    a=p.parse_args()
    if not 60<=a.duration<=24*3600 or a.interval<10:raise ValueError('Use 60s..24h, interval >=10s')
    a.output.mkdir(parents=True,exist_ok=True)
    if (a.output/'samples.jsonl').exists():raise FileExistsError('Unique audit directory required')
    born=time.monotonic();wall=time.time_ns();samples=0;failed=0;reasons={};first_pid=None;first_release=None;last_recording=None
    bounds={'motion_available_kib_min':None,'motion_swap_used_kib_max':0,'recorder_rss_kib_max':0,'recorder_cpu_percent_one_core_max':0}
    previous_cpu=None
    summary={'state':'running','started_wall_ns':wall,'duration_requested_s':a.duration,
        'robot_motion_commands_sent':0,'hardware_exposure_sync_claimed':False,
        'physical_vr_b_mobile_acceptance':'requires_operator_and_episode_review; not inferred from soak'}
    while time.monotonic()-born<a.duration:
        issues=[];sample={'wall_ns':time.time_ns(),'elapsed_s':time.monotonic()-born}
        try:
            status=read_json(a.root/'status.json');motion=motion_status();controller=motion['controller'];resources=motion['resources']
            pid=status['pid'];release=status.get('software',{}).get('source_snapshot_sha256')
            if first_pid is None:first_pid=pid;first_release=release
            if pid!=first_pid:issues.append('recorder_restarted_during_soak')
            if release!=first_release:issues.append('capture_release_changed')
            if not 0<=time.time_ns()-status['updated_wall_ns']<4_000_000_000:issues.append('recorder_status_stale')
            if (not controller.get('ready') or controller.get('sdk_publishers')!=0
                    or not 0<=motion['now_monotonic_ns']-controller.get('monotonic_ns',0)<1_500_000_000):issues.append('native_controller_not_ready')
            if not 0<=motion['now_monotonic_ns']-resources.get('monotonic_ns',0)<15_000_000_000:issues.append('resource_recorder_stale')
            if not status.get('clock_quality',{}).get('boards',{}).get('verified'):issues.append('clock_unverified')
            if status.get('clock_quality',{}).get('discontinuities',{}).get('jump_count',0):issues.append('clock_step_observed')
            age=status.get('capture_age_s',{})
            for topic in ['/mc/waist/joint_command','/mc/whole_joint_states',
                          *['/sensor/camera/'+c+'/color/raw' for c in ('stereo','wrist_left','wrist_right')]]:
                if age.get(topic,1e9)>1:issues.append('stream_not_fresh:'+topic)
            native=status.get('native',[])
            if len(native)!=3 or any(r.get('errors') or any(r.get('queue_drops',{}).values()) for r in native):issues.append('native_reader_error_or_drop')
            mem=resources['memory_kib']
            if mem['MemAvailable']<1536*1024 or mem['SwapUsed']>1024*1024:issues.append('motion_memory_pressure')
            old=bounds['motion_available_kib_min'];bounds['motion_available_kib_min']=mem['MemAvailable'] if old is None else min(old,mem['MemAvailable'])
            bounds['motion_swap_used_kib_max']=max(bounds['motion_swap_used_kib_max'],mem['SwapUsed'])
            proc=Path('/proc')/str(pid);fields=(proc/'stat').read_text().rsplit(')',1)[1].split();ticks=int(fields[11])+int(fields[12]);now=time.monotonic()
            if previous_cpu:
                cpu=100*(ticks-previous_cpu[0])/os.sysconf('SC_CLK_TCK')/(now-previous_cpu[1])
                bounds['recorder_cpu_percent_one_core_max']=max(bounds['recorder_cpu_percent_one_core_max'],cpu)
            previous_cpu=(ticks,now)
            vm={l.split(':',1)[0]:l.split(':',1)[1].strip() for l in (proc/'status').read_text().splitlines() if ':' in l}
            bounds['recorder_rss_kib_max']=max(bounds['recorder_rss_kib_max'],int(vm.get('VmRSS','0 kB').split()[0]))
            diagnostic=read_json('/home/ubuntu/miaoyi/data/teleop_blackbox/status.json')
            sample.update(recorder_pid=pid,release=release,phase=status['phase'],recording=status['recording'],
                native=native,shared_native=status.get('shared_native'),clock_quality=status.get('clock_quality'),
                motion_memory_kib=mem,motion_pressure=resources.get('pressure'),
                diagnostic={'recording':diagnostic['recording'],'pid':diagnostic['pid']})
            if status.get('last_finished')!=last_recording:
                last_recording=status.get('last_finished');sample['latest_episode']=last_recording
        except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.TimeoutExpired) as error:
            issues.append('audit_read_failed:'+str(error))
        sample['issues']=issues;samples+=1;failed+=bool(issues)
        for reason in issues:reasons[reason]=reasons.get(reason,0)+1
        logfile=a.output/'samples.jsonl'
        if logfile.exists() and logfile.stat().st_size>16*1024**2:
            reasons['audit_log_budget_exceeded']=1;break
        with logfile.open('a') as f:f.write(json.dumps(sample,ensure_ascii=False,separators=(',',':'))+'\n')
        summary.update(samples=samples,failed_samples=failed,issue_counts=reasons,bounds=bounds,
            elapsed_s=time.monotonic()-born,last_sample_wall_ns=sample['wall_ns'])
        atomic(a.output/'status.json',summary)
        time.sleep(min(a.interval,max(0,a.duration-(time.monotonic()-born))))
    elapsed=time.monotonic()-born
    summary.update(state='finished',finished_wall_ns=time.time_ns(),elapsed_s=elapsed,
        soak_passed=bool(samples and not failed and not reasons and elapsed>=a.duration),
        physical_dynamic_passed=False)
    atomic(a.output/'status.json',summary)
    return 0 if summary['soak_passed'] else 1


if __name__=='__main__':raise SystemExit(main())
