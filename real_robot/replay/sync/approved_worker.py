"""One-shot motion host worker. Never launch except with a consumed operator grant."""
import fcntl
import json
import math
from pathlib import Path
import queue
import signal
import sys
import tempfile
import threading
import time

import numpy as np

from real_robot.control.teleop_guard.urdf_limits import read_limits
from .feedback import from_joint_state
from .outline_format import ACTION_NAME, ARMS
from .rosa_outline import OutlineTransport
from .session import Feedback, MAX_AGE_NS, ReplaySession


def line(data):
    print("CRUZR_REPLAY="+json.dumps(data,allow_nan=False,separators=(",",":")),flush=True)


def check_connection():
    import rosa
    rosa.init()
    services={}
    try:
        for sig in (signal.SIGTERM,signal.SIGINT):
            signal.signal(sig,lambda *_:sys.exit(1))
        node=rosa.Node("cruzr_replay_outline_discovery",anonymous=True)
        transport=OutlineTransport(node,None,ACTION_NAME)
        services=transport.availability()
    finally:
        rosa.shutdown()
    result={"role":"replay","rosa":rosa.__file__,"action":ACTION_NAME,"services":services,
            "goal_requests":0,"cancel_requests":0,"shutdown_completed":True}
    print(json.dumps(result),flush=True)
    return 0 if all(services.values()) else 1


def main():
    root=Path(__file__).resolve().parents[3]
    request=json.loads(sys.stdin.readline())
    kind=request.get("operator_grant")
    if (kind not in ("first_stop","complete_original","usb_original") or request.get("worker")!="motion-v040"
            or not 0<=time.time_ns()-request.get("created_ns",0)<3_000_000_000):
        raise RuntimeError("fresh one-shot replay grant required")
    speed=.5 if kind=="first_stop" else 1.
    c=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if c!=request.get("motion_boot"):
        raise RuntimeError("motion boot changed")
    spec=read_limits(root/"pinned_urdf_fixture.zip")
    targets=np.asarray(request["targets"],dtype=float)
    duration=request["media_duration"]
    times=np.arange(len(targets))/200
    if kind=="usb_original":
        if not 7.711<=duration<=7.713 or len(targets)!=math.ceil(duration*200)+1:
            raise RuntimeError("USB replay duration or sample count not reviewed")
        times=np.linspace(0.,duration,len(targets))
    if (kind=="first_stop" and not 2<=len(times)<=201
            or kind=="complete_original" and (len(times),request["media_duration"])!=(1401,7.)):
        raise RuntimeError("replay length does not match approved plan")
    issued=tuple(request["issued"][name] for name in ARMS)
    initial_permit=threading.Event()
    input_closed=threading.Event()
    output_closed=False
    operator_stop=threading.Event()
    spin_end=threading.Event()
    results=queue.SimpleQueue()
    latest=[None]
    motor_health=[False,0]
    held_names=("head_pitch_joint","head_yaw_joint","waist_yaw_joint","lifter_pitch_1_joint",
                "lifter_pitch_2_joint","lifter_pitch_3_joint","driving_wheel_left_joint","driving_wheel_right_joint")
    held=[None,False]
    hold_feedback=queue.SimpleQueue()
    session=None

    def commands():
        for command in sys.stdin:
            if command.strip()=="permit":
                initial_permit.set()
            else:
                if command.strip()=="stop":
                    operator_stop.set()
                break
        input_closed.set()

    threading.Thread(target=commands,daemon=True).start()
    import rosa
    from mc_state_msgs.msg import ActuatorState
    from sensor_msgs.msg import JointState
    rosa.init()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:input_closed.set())
    node=rosa.Node("cruzr_sync_replay_approved",anonymous=True)

    def joints(msg):
        now=time.monotonic_ns()
        sample=from_joint_state(msg,ARMS,time.time_ns(),now)
        fallback=from_joint_state(msg,held_names,time.time_ns(),now)
        if sample is None or fallback is None:
            return
        began=(session.cancel_at or session.terminal_at) if session is not None else None
        if began is not None and began<=sample.sample_ns<=began+2_000_000_000:
            positions=dict(zip(msg.name,msg.position,strict=True))
            if positions and all(math.isfinite(p) for p in positions.values()):
                hold_feedback.put((sample.sample_ns,positions))
        if held[0] is None:
            held[0]=fallback.positions
        held[1]=max(abs(x-y) for x,y in zip(held[0],fallback.positions))<=.03
        latest[0]=Feedback(sample.sample_ns,sample.positions,
                           held[1] and motor_health[0] and now-motor_health[1]<150_000_000)

    def actuators(msg):
        healthy=bool(len(msg.act_item)) and all(item.error_code==0 for item in msg.act_item)
        wheels=[item for item in msg.act_item if item.name.startswith("driving_wheel") and
                not item.name.endswith("_joint")]
        if len(wheels)==2:
            healthy=healthy and all(abs(x.cmd_vel)<=1e-9 and abs(x.velocity)<=.02 for x in wheels)
        else:
            healthy=False
        motor_health[:]=[healthy,time.monotonic_ns()]

    node.create_reader(JointState,"/mc/whole_joint_states",joints)
    node.create_reader(ActuatorState,"/mc/actuator_state",actuators)

    def pump():
        while not spin_end.is_set() and rosa.ok():
            rosa.spin_once(node,10)

    thread=threading.Thread(target=pump,daemon=True)
    thread.start()
    def publish(status):
        nonlocal output_closed
        if output_closed:
            return
        try:
            line(status)
        except BrokenPipeError:
            output_closed=True

    try:
        with tempfile.TemporaryDirectory(prefix="cruzr-approved-replay-",dir="/tmp") as tmp:
            api=OutlineTransport(node,Path(tmp),ACTION_NAME)
            if not api.ready():
                raise RuntimeError("official OutlineSdkPlay not ready")
            for _ in range(60):
                sample=latest[0]
                if sample and sample.healthy and time.monotonic_ns()-sample.sample_ns<100_000_000:
                    break
                time.sleep(.02)
            else:
                raise RuntimeError("fresh joint/actuator or stationary body feedback unavailable")
            if not initial_permit.is_set() or input_closed.is_set() or operator_stop.is_set():
                raise RuntimeError("supervisor permit absent")
            session=ReplaySession(api,names=ARMS,limits=tuple(spec[n] for n in ARMS),times=times,
                                  targets=targets,media_offset=request["media_offset"],
                                  recorded_duration=request["media_duration"],hz=200)
            initial=latest[0]
            session.start(time.monotonic_ns(),initial,issued)
            api.observe_result(session.goal,results.put)
            sent_at=0
            while session.phase in {"running","cancelling"}:
                if operator_stop.is_set():
                    session.stop(time.monotonic_ns())
                sample=latest[0]
                now=time.monotonic_ns()
                if sample:
                    session.feedback(now,sample)
                session.tick(now)
                while not results.empty():
                    session.result(now,results.get())
                if now-sent_at>90_000_000:
                    publish({**session.status(),"speed":speed})
                    sent_at=now
                time.sleep(.01)
            report={**session.status(),"speed":speed,"approach_s":session.approach,"main_track_s":float(times[-1])}
            began=session.cancel_at or session.terminal_at
            if began is not None:
                end=began+2_000_000_000
                publish({**report,"phase":"checking_hold"})
                while time.monotonic_ns()<end+MAX_AGE_NS and rosa.ok():
                    time.sleep(.01)
                samples=[]
                while not hold_feedback.empty():
                    stamp,positions=hold_feedback.get()
                    if began<=stamp<=end and (not samples or stamp>samples[-1][0]):
                        samples.append((stamp,positions))
                terminal=session.terminal_at
                if terminal is not None:
                    observed=next((row for stamp,row in samples if stamp>=terminal),None)
                    if observed is not None:
                        report["end_target_rad"]=dict(zip(ARMS,targets[-1],strict=True))
                        report["end_measured_rad"]={name:observed[name] for name in ARMS}
                        report["end_error_rad"]={name:abs(report["end_target_rad"][name]-observed[name])
                                                 for name in ARMS}
                if len(samples)>=2 and samples[0][0]-began<MAX_AGE_NS and end-samples[-1][0]<MAX_AGE_NS:
                    stamps,rows=zip(*samples)
                    ref=rows[0]
                    if max(b-a for a,b in zip(stamps,stamps[1:]))<MAX_AGE_NS and all(row.keys()==ref.keys() for row in rows):
                        suffix="cancel" if session.cancel_at is not None else "terminal"
                        report[f"post_{suffix}_max_displacement_rad"]={name:max(abs(row[name]-value) for row in rows)
                                                                    for name,value in ref.items()}
                        report[f"post_{suffix}_feedback_count"]=len(rows)
            publish(report)
    finally:
        spin_end.set()
        thread.join(1)
        rosa.shutdown()


if __name__=="__main__":
    if sys.argv[1:]==["--check-replay"]:
        sys.exit(check_connection())
    if len(sys.argv)!=1:
        sys.exit("unknown worker arguments")
    try:
        with (Path(__file__).resolve().parents[3]/".active-replay.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            main()
    except Exception as exc:
        line({"phase":"unresolved","reason":str(exc)})
        raise
