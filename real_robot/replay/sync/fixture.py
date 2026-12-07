"""Replay a digest-pinned reference plan against a synthetic plant."""
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np

from real_robot.control.teleop_guard.urdf_limits import read_limits
from .outline_format import ARMS
from .session import Feedback, ReplaySession, Result


class Plant:
    def __init__(self):
        self.now = 0
        self.goal = None
        self.cancelled = False
        self.cancel_calls = 0
        self.frozen = None

    def submit(self,goal,times,targets,names):
        assert self.goal is None and names == ARMS
        self.goal,self.t,self.q,self.start = goal,times,targets,self.now
        return self.start

    def measured(self):
        if self.frozen is not None:
            return self.frozen
        t = (self.now-self.start)/1e9
        return tuple(np.interp(t,self.t,row) for row in self.q.T)

    def cancel(self,goal):
        assert self.goal == goal and self.cancel_calls == 0
        self.cancel_calls += 1
        self.frozen = self.measured()
        self.cancelled = True
        return True


@dataclass(frozen=True)
class Reviewed:
    episode: str
    start_offset: float
    duration: float
    times: np.ndarray
    targets: np.ndarray
    limits: tuple
    hz: int


def reviewed(preview: Path,archive: Path):
    raw = json.loads(preview.read_bytes())
    if (raw["schema"] != "cruzr_sync_replay_dryrun_urdf_v2"
            or raw["effective_speed"] != .5 or raw["physical_accepted"] is not False):
        raise ValueError("isolated fixture requires reviewed half-speed URDF dry-run")
    limits = read_limits(archive)
    return Reviewed(raw["episode"],raw["interval_offset_s"],raw["source_duration_s"],
                    np.arange(raw["samples"])/raw["sample_hz"],
                    np.array([raw["tracks"][name]["resampled_rad"] for name in ARMS]).T,
                    tuple(limits[name] for name in ARMS),raw["sample_hz"])


def session(section,plant):
    return ReplaySession(plant,names=ARMS,limits=section.limits,times=section.times,
                         targets=section.targets,media_offset=section.start_offset,
                         recorded_duration=section.duration,hz=section.hz)


def run(section, scenario):
    plant = Plant()
    plant.now = 1_000_000_000
    loop = session(section,plant)
    issued = tuple(section.targets[0])
    loop.start(plant.now,Feedback(plant.now,issued,True),issued)
    while plant.now < 20_000_000_000:
        plant.now += 20_000_000
        now = plant.now
        elapsed = now-plant.start
        if scenario == "operator" and elapsed >= 600_000_000:
            loop.stop(now)
        q = plant.measured()
        if loop.phase == "running" and scenario == "tracking" and elapsed >= 600_000_000:
            q = (q[0]+.07, *q[1:])
        if not (scenario == "stale" and elapsed >= 600_000_000 and loop.phase == "running"):
            loop.feedback(now,Feedback(now,q,True))
        loop.tick(now)
        if loop.phase == "cancelling":
            loop.result(now,Result(loop.goal,"cancelled",False))
        if loop.phase == "running" and elapsed >= int(plant.t[-1]*1e9):
            loop.result(now,Result(loop.goal,"succeeded",True))
        if loop.phase in {"stopped","completed","unresolved"}:
            break
    status = loop.status()
    expected_reason = {"operator":"operator"}
    assert status["phase"] == ("stopped" if scenario == "operator" else "completed")
    assert status["reason"] == expected_reason.get(scenario)
    assert plant.cancel_calls == (1 if scenario == "operator" else 0)
    if scenario=="tracking":
        assert status["max_tracking_error_rad"]>=.069
    if scenario=="stale":
        assert loop.last<plant.now
    return {"scenario":scenario,"phase":status["phase"],"cursor":round(status["cursor_s"],3),
            "stop_reason":status["reason"],"cancel_calls":plant.cancel_calls}


if __name__ == "__main__":
    import sys
    candidate = reviewed(Path(sys.argv[1]),Path(sys.argv[2]))
    print(json.dumps([run(candidate,case) for case in ("normal","operator","tracking","stale")],
                     indent=2))
