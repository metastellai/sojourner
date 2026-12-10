"""View existing recorder state and sample only the allowlisted status inputs."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import threading
import time

from .bags import CAMERAS, CAMERA_TOPICS, read_json
from .operator_status import active_rejection, capture_rejection, decorate_passive, lifter_watch

HOME = Path.home()
HELPER = Path(__file__).with_name("passive_probe.py")
CC_FIELDS = ("status", "workMode", "isMcRunning", "isMotionUp", "isEthercatSlaveOnline", "eStop", "servoEStop")


def cc_environment():
    settings = read_json(HOME/"sino_sim_lab/.deps/cruzr_connection.json", {})
    env = dict(os.environ)
    for key in ("SINO_CRUZR_CC_ADDRESS","SINO_CRUZR_API_ID","SINO_CRUZR_TOKEN_FILE"):
        env[key] = os.path.expanduser(settings[key])
    env["LD_LIBRARY_PATH"] = str(HOME/"sino_sim_lab/.deps/cruzr_cc_sdk/cc_api_client_lib/amd64/lib")
    return env


def cc_status():
    child = subprocess.run([str(HOME/"miaoyi/runs/teleop_reenter_20261205/cc_request"),"cc.api.status.get",
                            json.dumps({"list":CC_FIELDS})], env=cc_environment(), capture_output=True, text=True, timeout=5)
    if child.returncode:
        raise RuntimeError("CC 查询失败")
    for i,line in enumerate(child.stdout.splitlines()):
        if line.startswith("code=0"):
            data = json.loads("\n".join(child.stdout.splitlines()[i+1:]))
            return {key:data.get(key) for key in CC_FIELDS}
    raise RuntimeError("CC 未返回有效 JSON")


def passive():
    fps_path = HOME/"zihan/cruzr_pico_runtime/.imu-fps.y6bL9meX/install/sensor_task_msgs"
    wiring = HOME/"miaoyi/runs/teleop_reenter_20261205/wired16.xml"
    command = [
        "/bin/bash","-c",
        'source /opt/ros/humble/setup.bash && source "$1" || exit 1; '
        'export AMENT_PREFIX_PATH="$2:${AMENT_PREFIX_PATH:-}" '
        'LD_LIBRARY_PATH="$2/lib:${LD_LIBRARY_PATH:-}" '
        'PYTHONPATH="$2/local/lib/python3.10/dist-packages:${PYTHONPATH:-}"; '
        'exec /usr/bin/python3 -B "$3"',
        "dashboard-probe",
        str(HOME/"xyw/data/processed/cruzr_s2_ros2_interfaces_humble_20260819/install/setup.bash"),
        str(fps_path),str(HELPER),
    ]
    env={**os.environ,"ROS_LOCALHOST_ONLY":"0","ROS_DOMAIN_ID":"0","RMW_IMPLEMENTATION":"rmw_cyclonedds_cpp",
         "CYCLONEDDS_URI":f"file://{wiring}"}
    env.pop("PYTHONPATH",None)
    proc=subprocess.run(command,env=env,capture_output=True,text=True,timeout=7)
    if proc.returncode:
        raise RuntimeError("被动状态源不可用")
    return decorate_passive(json.loads(proc.stdout.strip().splitlines()[-1]))


class LiveCache:
    def __init__(self):
        self.lock=threading.Lock()
        self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=3,thread_name_prefix="status")
        self.jobs={}
        self.result={}

    def refresh(self, probes):
        with self.lock:
            now=time.time()
            for name,fn,interval in probes:
                future=self.jobs.get(name)
                if future is not None and future.done():
                    del self.jobs[name]
                    try:
                        self.result[name]={"data":future.result(),"stamp":now,"error":None}
                    except Exception:
                        old=self.result.get(name,{})
                        self.result[name]={**old,"error":f"{name} 状态暂不可用","attempt":now}
                if name not in self.jobs and now-max(self.result.get(name,{}).get(k,0) for k in ("stamp","attempt"))>=interval:
                    self.jobs[name]=self.pool.submit(fn)
            return {k:{**v,"fresh":now-v.get("stamp",0)<22 and not v.get("error")} for k,v in self.result.items()}


def snapshot(root, live, preview_versions):
    now=time.time()
    status=read_json(root/"status.json",{})
    age=now-status.get("updated_wall_ns",0)/1e9
    fresh=0<=age<=4
    ages=status.get("capture_age_s",{})
    board_status=status.get("clock_quality",{}).get("boards",{})
    extra=live.refresh((("cc",cc_status,8),("passive",passive,10),("lifter",lifter_watch,15),
                        ("rejection",capture_rejection,5)))
    probe=extra.get("passive",{})
    camera_status={}
    live_rates=probe.get("data",{}).get("fps",{}) if probe.get("fresh") else {}
    for camera in CAMERAS:
        topic=CAMERA_TOPICS[camera]
        frame_age=ages.get(topic)
        fps=live_rates.get(camera)
        if fps is None and fresh and frame_age is not None and frame_age<2:
            fps=status.get("camera_stats",{}).get(topic,{}).get("average_fps")
        camera_status[camera]={"fps":fps,"age":frame_age if fresh else None,
                               "preview_version":preview_versions.get(camera)}
        if camera=="stereo":
            camera_status[camera]["input_fps"]=[live_rates.get("stereo_left"),live_rates.get("stereo_right")]
    input_age=status.get("input_age_s")
    return {"observed":now,"recorder":{"fresh":fresh,"age":age if status else None,
            **{k:status.get(k) if fresh else None for k in
               ("phase","session","recording","teleop_enabled","factory_main_mode","pico_input_mode","mode_notice","errors")}},
            "pico":{"age":input_age if fresh else None,"connected":bool(fresh and input_age is not None and input_age<2)},
            "clock":board_status if fresh else {},"cameras":camera_status,"sources":extra,
            "rejection":active_rejection(extra.get("rejection",{}).get("data"),status,now) if fresh else None}
