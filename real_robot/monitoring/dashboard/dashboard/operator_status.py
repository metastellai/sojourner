"""Small, fixed status queries and operator-facing translations."""
import base64
from functools import lru_cache
import ipaddress
import json
import math
from pathlib import Path
import re
import subprocess
import time

ADB = "/usr/bin/adb"
PICO_PACKAGE = "com.xrobotoolkit.client"
PICO_ACTIVITY = PICO_PACKAGE + "/com.unity3d.player.UnityPlayerActivity"
BOARDS = {"motion": "192.168.11.2", "vision": "192.168.11.3"}
STATE_LABELS = {"active":"运行中","inactive":"已停止","failed":"已停止","activating":"启动中",
                "deactivating":"停止中","reloading":"重载中"}
REASONS = {
    "clock_unverified":"板间时钟未同步","missing_sources":"相机或机器人数据尚未就绪",
    "teleop_disabled":"厂商遥操未开启","activity_lock":"已有录制或回放作业",
    "disk_reserve":"剩余磁盘空间不足","recorder_status_stale":"录制器状态不可用",
    "input_stale":"Pico 输入已断开","busy":"录制器正在处理上一段",
    "resource_denied":"可用资源不足",
}


def run(args, *, timeout=4, data=None):
    return subprocess.run(args,input=data,timeout=timeout,text=True,capture_output=True,check=True).stdout


@lru_cache(maxsize=1)
def battery_decoder():
    from rosbags.typesys import Stores, get_types_from_msg, get_typestore
    store=get_typestore(Stores.ROS2_HUMBLE)
    for name in ("BatteryInfo","BatteryState"):
        kind=f"emb_task_msgs/msg/{name}"
        source=(Path(__file__).with_name("interfaces")/f"{name}.msg").read_text()
        store.register(get_types_from_msg(source,kind))
    return store


def decorate_passive(value):
    raw=value.pop("battery_cdr",None)
    if raw:
        from rosbags.serde.errors import SerdeError
        try:
            packet=base64.b64decode(raw,validate=True)
            store=battery_decoder()
            msgtype=store.get_msgdef("emb_task_msgs/msg/BatteryState")
            if len(packet)<8 or packet[:2] not in (b"\0\0",b"\0\1"):
                raise ValueError("Unsupported battery representation")
            little=packet[1]==1
            count=int.from_bytes(packet[4:8],"little" if little else "big")
            if not 0<=count<=2:
                raise ValueError("Unexpected battery count")
            deserialize=msgtype.deserialize_cdr_le if little else msgtype.deserialize_cdr_be
            decoded,offset=deserialize(packet[4:],0,msgtype.cls,store)
            # The current native bridge pads the frame beyond standard CDR alignment.
            trailer=packet[offset+4:]
            if offset+4>len(packet) or len(trailer)>16 or any(trailer):
                raise ValueError("Unexpected battery frame trailer")
            aliases={"idle":"待机","charging":"充电中","discharging":"放电中","full":"已充满"}
            value["battery"]=[{"batsoc":round(float(x.batsoc),1),"voltage":round(float(x.voltage),1),
                "charge_status":aliases.get(x.charge_status,"状态未知")}
                for x in decoded.batteries_states[:2]
                if 0<=x.batsoc<=100 and math.isfinite(x.voltage)]
        except (ValueError,TypeError,IndexError,AttributeError,AssertionError,SerdeError):
            value["battery"]=[]
    return value


def journal(unit,limit,pattern=None):
    args=["journalctl","--user","-u",unit,"-n",str(limit),"-o","json","--no-pager","-q"]
    if pattern:
        args+=["--since","11 minutes ago","--grep",pattern]
    return [json.loads(line) for line in run(args).splitlines()]


def lifter_watch():
    unit="cruzr-lifter-auto-ready.service"
    state=run(["systemctl","--user","show",unit,"--value","-p","ActiveState"]).strip()
    action=None
    detail=None
    for row in reversed(journal(unit,45)):
        line=row.get("MESSAGE","")
        if "dashboard entry handled lifter" in line:
            action={"text":"本次进遥操由看板处理，已跳过重复调整","stamp":int(row["__REALTIME_TIMESTAMP"])/1e6}
            detail=line[:1400]
            break
        m=re.search(r"ready_lifter rc=(\d+)",line)
        if not m:
            continue
        if m[1]=="0":
            phrase="已自动把升降架调到位"
        elif m[1]=="124":
            phrase="调整失败：厂商操作超时"
        elif "code=" in line:
            phrase="调整失败：厂商未接受升降或模式切换"
        else:
            phrase="调整失败：升降脚本未完成"
        action={"text":phrase,"stamp":int(row["__REALTIME_TIMESTAMP"])/1e6}
        detail=line[:1400]
        break
    return {"state":state,"label":STATE_LABELS.get(state,"状态待确认"),"latest":action,"detail":detail}


def capture_rejection():
    for row in reversed(journal("cruzr-pico-recorder.service",28,"capture_start_rejected|capture_started")):
        try:
            data=json.loads(row["MESSAGE"])
        except (KeyError,ValueError,TypeError):
            continue
        if data.get("event")=="capture_started":
            return None
        if data.get("event")=="capture_start_rejected":
            return {"time":data.get("wall_ns",int(row["__REALTIME_TIMESTAMP"])*1000)/1e9,
                    "code":data.get("code",""),"detail":str(data.get("message",""))[:240]}
    return None


def active_rejection(candidate, status, now):
    if not candidate or not 0<=now-candidate["time"]<=600 or status.get("recording") is True:
        return None
    code=candidate["code"]
    if code=="clock_unverified" and status.get("clock_quality",{}).get("boards",{}).get("verified") is True:
        return None
    if code in ("teleop_disabled","input_stale"):
        age=status.get("input_age_s")
        if status.get("teleop_enabled") and isinstance(age,(int,float)) and age<2:
            return None
    if code=="teleop_disabled" and status.get("teleop_enabled"):
        return None
    if code=="missing_sources":
        names=re.findall(r"/[A-Za-z0-9_/.]+",candidate["detail"])
        ages=status.get("capture_age_s",{})
        if names and all(isinstance(ages.get(x),(int,float)) and ages[x]<2 for x in names):
            return None
    return {"time":candidate["time"],"text":"未开始录制："+REASONS.get(code,"录制条件暂未满足")}


def pico_status():
    devices=run([ADB,"devices","-l"])
    usb=[line for line in devices.splitlines() if re.search(r"\bdevice\s+usb:",line)]
    if len(usb)!=1:
        return {"usb":False,"reverse":None,"foreground":None,"connection":None}
    result={"usb":True,"reverse":None,"foreground":None,"connection":None}
    commands={"reverse":[ADB,"-d","reverse","--list"],
              "foreground":[ADB,"-d","shell","dumpsys","activity","activities"],
              "connection":[ADB,"-d","shell","ss","-nt"]}
    for key,cmd in commands.items():
        try: value=run(cmd,timeout=2)
        except (OSError,subprocess.SubprocessError): continue
        if key=="reverse":
            result[key]=any(line.split()[-2:]==["tcp:63901","tcp:63901"] for line in value.splitlines())
        if key=="foreground":
            rows=[line for line in value.splitlines() if re.search(r"(?:topResumedActivity|ResumedActivity):",line)]
            result[key]=any(PICO_PACKAGE+"/" in line for line in rows) if rows else None
        if key=="connection":
            destinations=set()
            for line in value.splitlines():
                fields=line.split()
                if len(fields)<5 or fields[0]!="ESTAB" or not fields[4].endswith(":63901"):
                    continue
                address=fields[4].rsplit(":",1)[0].strip("[]").removeprefix("::ffff:")
                try: address=ipaddress.ip_address(address)
                except ValueError: continue
                if address.is_loopback: destinations.add("USB")
                elif address.is_private and address.version==4 and str(address).split(".")[-1] in {"58","44"}:
                    destinations.add(str(address).split(".")[-1])
            if len(destinations)==1:
                result[key]=destinations.pop()
    return result


BOARD_PROGRAM = Path(__file__).with_name("board_probe.py")


def board_status(board):
    args=["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ConnectTimeout=3",
          "walker@"+BOARDS[board],"python3 -B - "+board]
    return json.loads(run(args,timeout=7,data=BOARD_PROGRAM.read_text()))
