"""Offline-only Utars MotionData construction with synchronized arm/body/grip tracks."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path

import numpy as np

from real_robot.replay.sync.outline_format import ARMS
from real_robot.replay.sync.session import Feedback, ReplaySession, checked_track
from real_robot.replay.native.profiles.p6000.upper22_admission.native_gripper_codec import (
    decode_frame, encode_frame,
)

GROUPS = {
    "left_arm": ARMS[:7], "right_arm": ARMS[7:],
    "head": ("head_yaw_joint", "head_pitch_joint"),
    "waist": ("waist_yaw_joint",),
    "lifter": tuple(f"lifter_pitch_{i}_joint" for i in (1, 2, 3)),
}
GRIPS = ("left_grip", "right_grip")
MODEL = "utars"


def grip_vector(command):
    """Reject unsuitable recorded commands instead of clamping or guessing force."""
    profile = decode_frame(encode_frame(command))
    if any(profile[k] for k in ("init", "stop", "reset", "homing")) or profile["mode"]!=0:
        raise ValueError("PGC replay supports position mode only, without lifecycle commands")
    if not 0<=profile["pos"]<=.05 or not 0<=profile["force"]<=100 or not 0<=profile["vel"]<=100:
        raise ValueError("PGC SDK range violated: position m, force N or speed percent")
    return encode_frame(profile)


@dataclass(frozen=True)
class GripTrack:
    times: tuple[float, ...]
    commands: tuple[dict, ...]
    held: dict

    def reviewed(self, duration):
        if (len(self.times)!=len(self.commands) or not self.times or self.times[0]!=0.
                or any(not math.isfinite(t) or t<0 or t>duration for t in self.times)
                or any(b<=a for a,b in zip(self.times,self.times[1:]))):
            raise ValueError("Invalid causal gripper timeline")
        return grip_vector(self.held), tuple(grip_vector(v) for v in self.commands)


def build_payload(goal, times, matrix, names, *, groups, grips, approach_s):
    """Use position samples for rotary joints and causal holds for gripper events."""
    names=tuple(names)
    if (not groups or not set(groups)<=GROUPS.keys() or len(set(groups))!=len(groups)
            or set(names)!={n for key in groups for n in GROUPS[key]} or len(set(names))!=len(names)
            or not set(grips)<=set(GRIPS)):
        raise ValueError("Unknown component or joint; chassis is excluded")
    t=np.asarray(times,dtype=float)
    q=np.asarray(matrix,dtype=float)
    if (q.shape!=(len(t),len(names)) or len(t)<2 or not np.isfinite(q).all() or not np.isfinite(t).all()
            or t[0]!=0 or np.any(np.diff(t)<=0) or not 0<=approach_s<t[-1]):
        raise ValueError("Invalid shared time axis")
    motion={"robot":MODEL,"source":"cruzr_offline_fullbody:"+goal}
    for key in groups:
        columns=[names.index(n) for n in GROUPS[key]]
        motion[key]=[{"t":float(stamp),"q":positions[columns].tolist()}
                     for stamp,positions in zip(t,q,strict=True)]
    for key,track in grips.items():
        held,commands=track.reviewed(float(t[-1])-approach_s)
        # Use the same sample grid as the body. Position and force are never interpolated together.
        steps=np.searchsorted(track.times,t-approach_s,side="right")-1
        motion[key]=[{"t":float(stamp),"q":held if step<0 else commands[step]}
                     for stamp,step in zip(t,steps,strict=True)]
    return motion


class IsolatedFullBodyAction:
    """Adapter for the isolated mock. The live worker cannot load this class."""
    def __init__(self, transport, output, main_duration, groups, grips):
        self.transport=transport
        self.output=Path(output)
        self.main_duration=main_duration
        self.groups=groups
        self.grips=grips

    def submit(self,goal,times,targets,names):
        motion=build_payload(goal,times,targets,names,groups=self.groups,grips=self.grips,
                             approach_s=max(0.,float(times[-1])-self.main_duration))
        payload=self.output/(goal+".json")
        with payload.open("x") as f:
            json.dump(motion,f,allow_nan=False)
        return self.transport.submit_file(goal,payload)

    def cancel(self,goal):
        return self.transport.cancel(goal)


def session(action, names, bounds, times, targets):
    times,targets=checked_track(times,targets,bounds)
    return ReplaySession(action,names=names,limits=bounds,times=times,targets=targets,
                         media_offset=0.,recorded_duration=float(times[-1]),hz=200)


def observed_feedback(stamp_ns, positions):
    """Attach passive joint feedback. Grip status is recorded separately from action control."""
    return Feedback(stamp_ns,tuple(positions),True)
