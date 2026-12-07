"""Fixed operator actions. No shell, caller-supplied command, or ROSA."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import threading
import time

from .bags import read_json
from .live import cc_environment, cc_status
from .operator_status import ADB, PICO_ACTIVITY, board_status

TOOLS = Path.home()/"miaoyi/runs/teleop_reenter_20261205"
ACTIONS = {
    "teleop_enter":"一键进入遥操（升降就位）",
    "teleop_exit":"退出遥操",
    "lifter_ready":"升降架就位",
    "usb_rebuild":"重建 USB 通道",
    "pico_launch":"启动 XRoboToolkit App",
}
ROBOT = {"teleop_enter","teleop_exit","lifter_ready"}
RETURN_MODES = {"teleop","joystick","auto_task","develop","standby"}
TAILNET = ipaddress.ip_network("100.64.0.0/10")


class Rejected(RuntimeError):
    pass


def client_allowed(host):
    try:
        ip=ipaddress.ip_address(host)
        return ip.is_loopback or ip in TAILNET
    except ValueError:
        return False


def execute_command(argv,env,timeout):
    with subprocess.Popen(argv,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          text=True,encoding="utf8",errors="replace",start_new_session=True) as child:
        try:
            output,_=child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try: os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError: pass
            try: child.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                try: os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError: pass
                child.communicate()
            raise Rejected("操作超时，结果待核对")
        return child.returncode,(output or "")[-1600:]


class Controls:
    def __init__(self,state,episodes):
        self.state=state
        self.episodes=episodes
        self.lock=threading.Lock()
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="operator")
        self.active=None
        self.log=state/"operator-actions.jsonl"

    def authorized(self,key,host):
        if not client_allowed(host) or not key or len(key)>128:
            return False
        try:
            token=(self.state/"operator.key").read_text().strip()
        except OSError:
            return False
        return bool(token) and secrets.compare_digest(key.encode("utf8"),token.encode("utf8"))

    def records(self):
        with self.lock:
            try:
                with self.log.open("rb") as f:
                    size=self.log.stat().st_size
                    f.seek(max(0,size-80_000))
                    lines=f.read().splitlines()
            except OSError:
                return []
            items=[]
            for line in lines:
                try:
                    row=json.loads(line)
                    items.append({k:row[k] for k in ("id","action","label","state","text","stamp")})
                except (TypeError,KeyError,ValueError):
                    continue
            return items[-20:][::-1]

    def append(self,item):
        with self.log.open("a",encoding="utf8") as f:
            f.write(json.dumps(item,ensure_ascii=False)+"\n")

    def submit(self,action,host):
        if action not in ACTIONS:
            raise Rejected("未知操作")
        with self.lock:
            if self.active:
                raise Rejected("另一个操作尚未结束")
            item={"id":secrets.token_hex(8),"action":action,"label":ACTIONS[action],"state":"running",
                  "stamp":time.time(),"text":"已确认，正在检查与执行","client":host}
            self.append(item)
            self.active=item["id"]
            self.pool.submit(self.worker,item)
        return {k:v for k,v in item.items() if k!="client"}

    def recorder_idle(self):
        d=read_json(self.episodes/"status.json",{})
        age=time.time_ns()-d.get("updated_wall_ns",0)
        return 0<=age<4_000_000_000 and d.get("phase") in {"ready","waiting_for_b_release"} and d.get("recording") is False

    def mark_lifter(self):
        p=self.state/"dashboard-lifter-trigger.json"
        tmp=p.with_suffix(".tmp")
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        tmp.write_text(json.dumps({"mono":time.monotonic(),"boot":boot}))
        tmp.replace(p)

    def robot_command(self,action):
        current=cc_status()
        mode=current.get("workMode")
        if action=="teleop_exit":
            if mode=="joystick":
                return None,mode
            if mode!="teleop":
                raise Rejected("当前未处于厂商遥操")
            return [str(TOOLS/"switch_mode"),"joystick"],"joystick"
        if not self.recorder_idle():
            raise Rejected("只在录制器空闲时调整升降")
        if current.get("isMcRunning") is not True or board_status("motion")["ethercat"]["all_op"] is not True:
            raise Rejected("运控或 EtherCAT 全站 OP 尚未确认")
        if current.get("eStop")!="released" or current.get("servoEStop")!="released":
            raise Rejected("急停释放状态未确认")
        back="teleop" if action=="teleop_enter" else mode
        if back not in RETURN_MODES:
            raise Rejected("当前模式暂无可用的回切路径")
        if action=="teleop_enter" and mode=="teleop":
            raise Rejected("已在厂商遥操，退出后可重新进入")
        return [str(TOOLS/"ready_lifter.sh"),back],back

    def worker(self,item):
        action=item["action"]
        outcome="failed"
        raw=""
        try:
            with ExitStack() as stack:
                if action in ROBOT:
                    fd=stack.enter_context((self.state/"lifter-action.lock").open("a"))
                    try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError as error: raise Rejected("升降架看护正在处理，请稍候") from error
                if action in {"teleop_enter","lifter_ready"}:
                    capture=stack.enter_context((self.episodes/".activity.lock").open("rb"))
                    try: fcntl.flock(capture,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError as error: raise Rejected("已有录制或回放作业") from error
                marker=False
                try:
                    if action in ROBOT:
                        argv,expected=self.robot_command(action)
                        env=cc_environment()
                        if argv is not None and (action=="teleop_enter" or (action=="lifter_ready" and expected=="teleop")):
                            self.mark_lifter()
                            marker=True
                    else:
                        argv=[ADB,"-d","reverse","tcp:63901","tcp:63901"] if action=="usb_rebuild" else [
                            ADB,"-d","shell","am","start","-n",PICO_ACTIVITY]
                        expected=None
                        env=dict(os.environ)
                    text="操作完成"
                    if argv is not None:
                        code,raw=execute_command(argv,env,145 if action in {"teleop_enter","lifter_ready"} else 25)
                        if code or ("Error:" in raw and action=="pico_launch"):
                            raise Rejected("厂商脚本或 Pico 返回失败，运行状态待核对")
                    if expected is not None:
                        try:
                            confirmed=any(cc_status().get("workMode")==expected for _ in range(3))
                        except (subprocess.SubprocessError,RuntimeError,OSError,KeyError,ValueError):
                            confirmed=False
                        if not confirmed:
                            raise Rejected("脚本已返回，目标模式尚未确认")
                    outcome="finished"
                finally:
                    if marker: self.mark_lifter()
        except Rejected as error:
            text=str(error)
        except (OSError,KeyError,TypeError,ValueError,subprocess.SubprocessError,RuntimeError):
            text="状态或固定操作入口不可用"
        finally:
            with self.lock:
                self.active=None
                self.append({**item,"state":outcome,"stamp":time.time(),"text":text,"detail":raw})
