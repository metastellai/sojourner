"""No network or robot I/O. Simulate one UUID, native wire, feedback and cancellation."""
import json
import pathlib
import argparse
from uuid import uuid4
import numpy as np
from fullbody_outline import GROUPS, GripTrack, IsolatedFullBodyAction, observed_feedback, grip_vector, session
from real_robot.control.teleop_guard.urdf_limits import read_limits
from real_robot.replay.sync.session import Result


class Plant:
    def __init__(self, start):
        self.time=start
        self.goal=None
        self.calls=[]
    def submit_file(self,goal,path):
        assert self.goal is None
        self.goal=goal
        self.calls.append(('send',goal))
        self.payload=json.loads(path.read_text())
        return self.time
    def cancel(self,goal):
        assert self.goal==goal and len(self.calls)==1
        self.calls.append(('cancel',goal))
        return True


def fixture(root, model):
    limits=read_limits(model)
    names=tuple(n for group in GROUPS.values() for n in group)
    bounds=tuple(limits[n] for n in names)
    base=np.array([(v.lower+v.upper)/2 for v in bounds])
    times=np.arange(101)/200
    points=base+np.arange(101)[:,None]/100*.005
    hold={"init":0,"mode":0,"stop":0,"reset":0,"homing":0,"pos":.05,"vel":20.,"force":35.,"cur":0.}
    closure={**hold,"pos":.035}
    track=GripTrack((0.,.25),(hold,closure),hold)
    for field,value in [('force',140),('pos',.051),('mode',1),('reset',1)]:
        try:grip_vector({**hold,field:value})
        except ValueError:pass
        else:raise AssertionError(field)
    checks=[]
    for mode in ("success","tracking","feedback","operator"):
        start=1_000_000_000
        plant=Plant(start)
        native=IsolatedFullBodyAction(plant,root,.5,tuple(GROUPS),{"left_grip":track,"right_grip":track})
        loop=session(native,names,bounds,times,points)
        loop.start(start,observed_feedback(start,base),tuple(base))
        assert set(plant.payload)==set(GROUPS)|{"left_grip","right_grip","robot","source"}
        assert plant.payload["head"][0]["q"]==[base[names.index("head_yaw_joint")],base[names.index("head_pitch_joint")]]
        assert plant.payload["left_grip"][-1]["q"][5:8]==[.035,20.,35.]
        assert len({tuple(x['t'] for x in track) for key,track in plant.payload.items() if isinstance(track,list)})==1
        frozen=None
        for tick in range(1,160):
            plant.time=start+tick*10_000_000
            elapsed=(plant.time-start)/1e9
            pos=np.array([np.interp(elapsed,loop.t,col) for col in loop.q.T])
            if frozen is not None:pos=frozen
            if loop.phase=="running" and elapsed>.08 and mode=='tracking':pos[0]+=.06
            if mode=="operator" and elapsed>.08:
                loop.stop(plant.time)
            if not (loop.phase=="running" and elapsed>.08 and mode=="feedback"):
                loop.feedback(plant.time,observed_feedback(plant.time,pos))
            loop.tick(plant.time)
            if loop.phase=="cancelling":
                frozen=pos.copy()
                loop.result(plant.time,Result(loop.goal,'cancelled',False))
            elif loop.phase=="running" and elapsed>=loop.t[-1]:
                loop.result(plant.time,Result(loop.goal,'succeeded',True))
            if loop.phase in ('stopped','completed','unresolved'):break
        assert loop.phase==('stopped' if mode=='operator' else 'completed')
        assert len(plant.calls)==(2 if mode=='operator' else 1)
        checks.append({"case":mode,"phase":loop.phase,"same_uuid":all(g==loop.goal for _,g in plant.calls),
                       "cancel_calls":len(plant.calls)-1,"reason":loop.reason})
    pathlib.Path(root/"fixture-motiondata.json").write_text(json.dumps(plant.payload))
    print(json.dumps(checks,indent=2))

if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=pathlib.Path)
    parser.add_argument("--model", required=True, type=pathlib.Path)
    args = parser.parse_args()
    fixture(args.output, args.model)
