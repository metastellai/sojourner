"""Replay dashboard admission and explicit operator stop forwarding."""

from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import threading
import time

from .bags import read_json
from .live import cc_status
from .operator_status import board_status

EPISODE="teleop_20261126_175650_1ee63c60"
USB_EPISODE="teleop_20261206_204510_f604a9ae"
EPISODES={EPISODE,USB_EPISODE}
WORKER="/tmp/cruzr_replay_urdf_policy_20261206"
SSH=["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ConnectTimeout=3","walker@192.168.11.2"]
INACTIVE={"stopped","completed"}
GRANT_KINDS={"first_stop":.5,"complete_original":1.,"usb_original":1.}
EPISODE_KINDS={EPISODE:{"first_stop","complete_original"},USB_EPISODE:{"usb_original"}}


class Replay:
    def __init__(self,state,episodes,controls):
        self.state=state
        self.episodes=episodes
        self.controls=controls
        self.lock=threading.Lock()
        self.stop_event=threading.Event()
        self.live={"phase":"prepared"}
        self.bundle=Path(__file__).resolve().parents[1]/"replay"
        self.last_inspection=0.
        self.inspection={}

    def owner(self):
        # Deployment takes a single read-only inventory. Start refreshes once.
        data=read_json(self.state/"replay-controller-inventory.json",{})
        names={entry["name"]:entry["state"] for entry in data.get("reply",{}).get("controller",[])}
        return {"manipulation":names.get("manipulation_controller"),
                "sdk":names.get("sdk_controller"),"vla_sdk":names.get("vla_sdk_controller"),
                "sample_ns":data.get("wall_ns"),"verified":data.get("shutdown_completed") is True,
                "boot":data.get("boot_id")}

    def hardware(self):
        cc=cc_status()
        ecat=board_status("motion")["ethercat"]
        recorder=read_json(self.episodes/"status.json",{})
        input_age=recorder.get("input_age_s")
        return {"sample":time.time(),"work_mode":cc.get("workMode"),"op":ecat,
                "mc":cc.get("isMcRunning"),"cc_state":cc.get("status"),"estop":all(cc.get(k)=="released" for k in ("eStop","servoEStop")),
                "recorder_idle":self.controls.recorder_idle(),
                "pico_idle":recorder.get("teleop_enabled") is False and (input_age is None or input_age>=2.)}

    def hardware_ready(self, st):
        return (st["work_mode"]=="auto_task" and st["cc_state"]=="idle" and st["mc"] is True and st["estop"]
                and st["op"]["all_op"] is True and st["recorder_idle"] and st["pico_idle"])

    def grant(self):
        p=self.state/"replay-first-stop.json"
        try:
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
        except OSError:
            return None
        with os.fdopen(fd) as file:
            mode=os.fstat(file.fileno())
            if (mode.st_uid!=os.getuid() or not stat.S_ISREG(mode.st_mode)
                    or mode.st_mode&0o077 or mode.st_size>16_384):
                return None
            try:
                value=json.load(file)
                if (value["kind"] not in EPISODE_KINDS.get(value["episode"],())
                        or not 0<value["expires_ns"]-time.time_ns()<=120_000_000_000):
                    return None
                return value
            except (TypeError,KeyError,ValueError):
                return None

    def status(self,episode=EPISODE):
        # Browser/API reads do not start an action or query ROSA controllers.
        now=time.monotonic()
        with self.lock:
            refresh=now-self.last_inspection>5
            if refresh:
                self.last_inspection=now
        if refresh:
            try: state=self.hardware()
            except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError):state={}
            with self.lock:
                self.inspection=state
        with self.lock:
            grant=self.grant()
            grant=grant if grant and grant["episode"]==episode else None
            live=self.live if self.live.get("episode")==episode else {"phase":"prepared"}
            return {"speed":GRANT_KINDS[grant["kind"]] if grant else (1. if episode==USB_EPISODE else .5),**live,
                    "checks":self.inspection,"controller":self.owner(),"armed":grant is not None,"simulated":False}

    def start(self,episode):
        with self.lock:
            if self.live["phase"]!="prepared" and self.live["phase"] not in INACTIVE:
                raise ValueError("已有回放或结果待核对")
            grant=self.grant()
            if grant is None or grant["episode"]!=episode:
                raise ValueError("等现场开始授权，尚未启用")
            self.live={"phase":"prechecking","speed":GRANT_KINDS[grant["kind"]],"episode":episode}
            self.stop_event.clear()
        threading.Thread(target=self.run,args=(grant,),daemon=True,name="approved-replay").start()

    def stop(self,episode):
        with self.lock:
            if self.live.get("episode")==episode and self.live["phase"] in {"prechecking","running","cancelling","checking_hold"}:
                self.stop_event.set()

    def record(self,event):
        with (self.state/"replay-operations.jsonl").open("a") as out:
            out.write(json.dumps({"stamp":time.time(),"event":event},ensure_ascii=False)+"\n")

    def controller_check_once(self):
        launch=shlex.join(["docker","exec","-i","walker-motion.hw-1","timeout","--signal=TERM","10s","bash","-lc",
                           "source /opt/walker/setup.bash && exec python3 -B -u "+WORKER+"/controller_inventory_once.py"])
        with subprocess.Popen([*SSH,launch],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True) as p:
            try:
                p.wait(timeout=13)
                out=p.stdout.read()
            finally:
                p.stdin.close()
            row=next(x for x in out.splitlines() if x.startswith("CRUZR_MANUAL_INVENTORY="))
            result=json.loads(row.split("=",1)[1])
            if p.returncode!=0 or result.get("shutdown_completed") is not True:
                raise RuntimeError("控制器归属查询未完成")
        tmp=self.state/"replay-controller-inventory.tmp"
        tmp.write_text(json.dumps(result))
        tmp.replace(self.state/"replay-controller-inventory.json")
        return self.owner()

    def plan(self,grant,boot):
        kind=grant["kind"]
        if kind=="usb_original":
            return self.usb_plan(grant,boot)
        raw=(self.bundle/"preview.json").read_bytes()
        if hashlib.sha256(raw).hexdigest()!=grant.get("preview_sha256"):
            raise ValueError("轨迹校验不匹配")
        src=json.loads(raw)
        if src["episode"]!=EPISODE or src["sample_hz"]!=200 or src["effective_speed"]!=.5:
            raise ValueError("轨迹编码或倍速不匹配")
        start,stop=grant["sample_range"]
        if kind=="first_stop":
            if not 0<=start<stop<src["samples"] or stop-start>200:
                raise ValueError("首次停止试验只接受已批准的极短片段")
            stride=1
        else:
            if (start,stop,src["samples"],src["source_duration_s"])!=(0,2800,2801,7):
                raise ValueError("原速完整回放只接受本次已核验的 7 秒片段")
            stride=2
        parts=("shoulder_pitch","shoulder_roll","shoulder_yaw","elbow_roll","elbow_yaw","wrist_pitch","wrist_roll")
        arms=tuple(f"{s}_{p}_joint" for s in "LR" for p in parts)
        tracks=[src["tracks"][name]["resampled_rad"][start:stop+1:stride] for name in arms]
        return {"operator_grant":kind,"worker":"motion-v040","created_ns":time.time_ns(),"motion_boot":boot,
                "issued":grant["issued"],"targets":list(zip(*tracks)),
                "media_offset":src["interval_offset_s"]+start/400,"media_duration":(stop-start)/400}

    def usb_plan(self,grant,boot):
        raw=(self.bundle/(USB_EPISODE+".json")).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=grant.get("preview_sha256"):
            raise ValueError("USB 轨迹校验不匹配")
        src=json.loads(raw)
        root=self.episodes/USB_EPISODE
        if (src.get("episode")!=USB_EPISODE or src.get("speed")!=1.
                or any(src["checks"].get(k) is not True for k in ("issued","feedback","clock","urdf","collision"))
                or grant["sample_range"]!=[0,len(src["targets"])-1]
                or hashlib.sha256((root/"session.json").read_bytes()).hexdigest()!=src["session_sha256"]):
            raise ValueError("USB 录制或所需回放数据未经核对")
        with (root/"raw/raw_0.db3").open("rb") as file:
            if hashlib.file_digest(file,"sha256").hexdigest()!=src["raw_sha256"]:
                raise ValueError("USB 原始指令/反馈文件已变化")
        return {"operator_grant":"usb_original","worker":"motion-v040","created_ns":time.time_ns(),"motion_boot":boot,
                "issued":grant["issued"],"targets":src["targets"],"media_offset":src["media_offset_s"],
                "media_duration":src["duration_s"]}

    def run(self,grant):
        attempted=False
        terminal=False
        try:
            with ExitStack() as stack:
                for path,mode in ((self.state/"lifter-action.lock","a"),(self.episodes/".activity.lock","rb")):
                    fd=stack.enter_context(path.open(mode))
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                if self.controls.active or not self.hardware_ready(self.hardware()):
                    raise RuntimeError("厂商模式、运控、急停或录制状态阻止回放")
                owner=self.controller_check_once()
                if (owner["manipulation"]!="running" or owner["sdk"]=="running" or owner["vla_sdk"]=="running"
                        or owner["boot"]!=grant.get("motion_boot")):
                    raise RuntimeError("控制器归属或开机身份不匹配")
                if not self.hardware_ready(self.hardware()) or self.grant()!=grant or self.stop_event.is_set():
                    raise RuntimeError("回放授权、模式或现场状态已变化")
                payload=self.plan(grant,owner["boot"])
                (self.state/"replay-first-stop.json").replace(self.state/("replay-grant-consumed-"+str(time.time_ns())+".json"))
                launch=shlex.join(["docker","exec","-i","walker-motion.manipulation_robot_app-1",
                                   "bash",WORKER+"/motion_worker.sh"])
                errors=stack.enter_context((self.state/"replay-worker-stderr.log").open("a"))
                p=subprocess.Popen([*SSH,launch],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=errors,text=True,bufsize=1)
                attempted=True
                stack.callback(p.stdin.close)
                p.stdin.write(json.dumps(payload,allow_nan=False)+"\npermit\n")
                p.stdin.flush()
                self.record(grant["kind"]+"_dispatched")
                threading.Thread(target=self.forward_stop,args=(p,),daemon=True).start()
                for row in p.stdout:
                    if row.startswith("CRUZR_REPLAY="):
                        result=json.loads(row.split("=",1)[1])
                        with self.lock:self.live={**result,"episode":grant["episode"]}
                        if result.get("phase") in INACTIVE:
                            terminal=True
                p.stdout.close()
                if p.wait()!=0:
                    terminal=False
                    self.record(f"motion_worker_exit_{p.returncode}")
        except (OSError,RuntimeError,ValueError,KeyError,TypeError,StopIteration,subprocess.SubprocessError) as exc:
            self.record(str(exc))
            with self.lock:self.live={"phase":"unresolved" if attempted else "prepared","reason":str(exc),"episode":grant["episode"]}
        finally:
            if attempted and not terminal:
                with self.lock:self.live={"phase":"unresolved","reason":"远端结果待核对，禁止再次启动","episode":grant["episode"]}
            self.record(self.live["phase"])

    def forward_stop(self,p):
        while p.poll() is None:
            if not self.stop_event.wait(.25):
                continue
            try:
                p.stdin.write("stop\n")
                p.stdin.flush()
                p.stdin.close()
            except (OSError,ValueError):
                pass
            return
