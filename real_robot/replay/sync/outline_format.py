"""Files for the previously audited Utars MotionData interface."""
import json
from pathlib import Path

PARTS = ("shoulder_pitch","shoulder_roll","shoulder_yaw","elbow_roll","elbow_yaw","wrist_pitch","wrist_roll")
ARMS = tuple(f"{side}_{part}_joint" for side in ("L","R") for part in PARTS)
ACTION_NAME = "/mc/action/outline_sdk_play"


def save_motion(path: Path, goal: str, times, targets, names):
    if set(names) != set(ARMS) or len(names) != len(ARMS):
        raise ValueError("This Utars adapter is qualified for the 14 arm channels only")
    motion = {"robot":"utars","source":"cruzr_sync_replay:"+goal}
    for group,required in (("left_arm",ARMS[:7]),("right_arm",ARMS[7:])):
        indices = [names.index(name) for name in required]
        motion[group] = [{"t":float(t),"q":[float(row[i]) for i in indices]}
                         for t,row in zip(times,targets,strict=True)]
    with path.open("x") as out:
        json.dump(motion,out,allow_nan=False,separators=(",",":"))
        out.write("\n")
