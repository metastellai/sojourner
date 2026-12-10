"""A single official action goal, with passive feedback and manual cancellation."""
from dataclasses import dataclass
import math
import time
from typing import Protocol
from uuid import uuid4

import numpy as np

from real_robot.control.teleop_guard.urdf_limits import JointLimit

MAX_AGE_NS = 150_000_000
TERMINAL_WAIT_NS = 3_000_000_000
TOL = .03


@dataclass(frozen=True)
class Feedback:
    sample_ns: int  # source stamp translated into motion monotonic time
    positions: tuple[float, ...]
    healthy: bool


@dataclass(frozen=True)
class Result:
    goal: str
    state: str
    finished: bool


class Action(Protocol):
    def submit(self, goal: str, times: np.ndarray, targets: np.ndarray, names: tuple[str, ...]) -> int: ...
    def cancel(self, goal: str) -> bool: ...


def error(left, right):
    return float(np.max(np.abs(np.asarray(left)-np.asarray(right))))


def checked_track(times, targets, limits):
    times, targets = np.asarray(times, dtype=float), np.asarray(targets, dtype=float)
    if (times.ndim != 1 or len(times) < 2 or times[0] != 0
            or targets.shape != (len(times), len(limits))
            or not np.isfinite(times).all() or not np.isfinite(targets).all()
            or np.any(np.diff(times) <= 0)):
        raise ValueError("invalid position timeline")
    speeds = np.abs(np.diff(targets, axis=0) / np.diff(times)[:, None])
    for index, bound in enumerate(limits):
        if targets[:, index].min() < bound.lower or targets[:, index].max() > bound.upper:
            raise ValueError("URDF position limit")
        if bound.velocity is not None and speeds[:, index].max() > bound.velocity + 1e-10:
            raise ValueError("URDF velocity limit")
    return times.copy(), targets.copy()


def smooth_start(issued, start, limits, hz, replay_peak):
    delta = np.asarray(start)-np.asarray(issued)
    if replay_peak==0:
        if np.any(delta!=0):
            raise ValueError("stationary replay cannot provide a nonzero approach speed")
        return np.array([0.]), np.asarray([issued],dtype=float)
    duration = max(1.875*abs(d)/min(replay_peak,limit.velocity if limit.velocity is not None else replay_peak)
                   for d,limit in zip(delta,limits,strict=True))
    n = max(1,math.ceil(duration*hz))
    x = np.arange(n+1)/n
    unit = x**3*(10+x*(-15+6*x))
    return np.arange(n+1)/hz, np.asarray(issued) + unit[:,None]*delta


def synchronized_path(issued, times, targets, limits, hz):
    replay_peak=float(np.max(np.abs(np.diff(targets,axis=0)/np.diff(times)[:,None])))
    approach_t, approach_q = smooth_start(issued, targets[0], limits, hz, replay_peak)
    approach_end = float(approach_t[-1])
    t, q = checked_track(np.r_[approach_t, approach_end+times[1:]],
                         np.vstack((approach_q,targets[1:])), limits)
    return t,q,approach_end


class ReplaySession:
    def __init__(self, action: Action, *, names: tuple[str, ...], limits: tuple[JointLimit,...],
                 times, targets, media_offset: float, recorded_duration: float, hz: int):
        self.action = action
        self.names = names
        self.limits = limits
        self.times, self.targets = checked_track(times,targets,limits)
        if (len(names) != len(limits) or len(set(names)) != len(names) or not names
                or not math.isfinite(media_offset) or media_offset < 0
                or not math.isfinite(recorded_duration) or recorded_duration <= 0 or hz <= 0):
            raise ValueError("invalid replay identity or time mapping")
        self.media_duration = recorded_duration
        self.media_offset = media_offset
        self.hz = hz
        self.goal = None
        self.started = None
        self.last = None
        self.cancel_at = None
        self.cancel_wall_ns = None
        self.cancel_ack = False
        self.reason = None
        self.terminal = None
        self.terminal_at = None
        self.terminal_wall_ns = None
        self.result_pending = False
        self.clock_unavailable = False
        self.phase = "prepared"
        self.cursor = 0.
        self.expected = None
        self.measured = None
        self.max_tracking_error = 0.
        self.max_tracking_joint = None

    def elapsed_at_feedback(self):
        if self.last is None or self.started is None:
            return 0.
        return max(0.,(self.last-self.started)/1e9)

    def _valid(self, now, feedback):
        return (feedback.healthy and len(feedback.positions) == len(self.names)
                and all(math.isfinite(q) for q in feedback.positions)
                and 0 <= now-feedback.sample_ns < MAX_AGE_NS)

    def start(self,now,feedback,issued):
        if self.phase != "prepared" or not self._valid(now, feedback):
            raise ValueError("fresh feedback and prepared session required")
        if len(issued) != len(self.names) or not all(math.isfinite(q) for q in issued):
            raise ValueError("last issued target unavailable")
        if error(issued,feedback.positions) > TOL:
            raise ValueError("last issued target does not match measured start")
        self.t,self.q,self.approach = synchronized_path(issued,self.times,self.targets,self.limits,self.hz)
        self.last = feedback.sample_ns
        self.goal = uuid4().hex
        started = self.action.submit(self.goal,self.t,self.q,self.names)
        self.clock_unavailable = type(started) is not int or started < now
        self.started = now if self.clock_unavailable else started
        self.phase = "running"

    def stop(self,now):
        if self.phase != "running":
            return
        self.phase = "cancelling"
        self.reason = "operator"
        self.cancel_at = now
        self.cancel_wall_ns = time.time_ns()
        self.cancel_ack = self.action.cancel(self.goal) is True

    def result(self,now,result):
        if result.goal != self.goal or self.terminal is not None or self.phase not in {"running","cancelling"}:
            return
        self.terminal = result
        self.terminal_at = now
        self.terminal_wall_ns = time.time_ns()
        if result.state == "succeeded" and result.finished:
            self.phase = "completed"
        elif result.state in {"cancelled","aborted"}:
            self.phase = "stopped"
        else:
            self.phase = "unresolved"

    def tick(self,now):
        if self.phase == "running":
            self.result_pending = now-self.started > int(self.t[-1]*1e9)+TERMINAL_WAIT_NS
        elif self.phase == "cancelling":
            self.result_pending = now-self.cancel_at > TERMINAL_WAIT_NS

    def feedback(self,now,sample):
        if (self.phase != "running" or len(sample.positions) != len(self.names)
                or not all(math.isfinite(q) for q in sample.positions)
                or not 0 <= now-sample.sample_ns < MAX_AGE_NS or sample.sample_ns <= self.last):
            return
        self.last = sample.sample_ns
        self.measured = sample.positions
        elapsed = self.elapsed_at_feedback()
        self.expected = tuple(float(np.interp(elapsed,self.t,track)) for track in self.q.T)
        errors=np.abs(np.asarray(self.expected)-sample.positions)
        worst=int(np.argmax(errors))
        tracking_error=float(errors[worst])
        if tracking_error>self.max_tracking_error:
            self.max_tracking_error=tracking_error
            self.max_tracking_joint=self.names[worst]
        self.cursor = min(self.media_duration,max(0.,elapsed-self.approach))

    def status(self):
        return {"phase":self.phase,"goal":self.goal,"reason":self.reason,
                "approaching":self.phase=="running" and self.elapsed_at_feedback()<self.approach,
                "cancel_wall_ns":self.cancel_wall_ns,"cancel_ack":self.cancel_ack,
                "vendor_terminal":self.terminal.state if self.terminal else None,
                "terminal_wall_ns":self.terminal_wall_ns,
                "execution_s":(self.terminal_at-self.started)/1e9 if self.terminal_at is not None else None,
                "max_tracking_error_rad":self.max_tracking_error,
                "max_tracking_error_joint":self.max_tracking_joint,
                "cursor_s":self.media_offset+self.cursor,"names":self.names,
                "command":self.expected,"measured":self.measured,
                "result_pending":self.result_pending and self.terminal is None,
                "clock_unavailable":self.clock_unavailable}
