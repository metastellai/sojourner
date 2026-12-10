"""Offline interpolation preview from Upper22's digest-bound capture export.

This module reads local files and produces analysis JSON. It has no robot I/O.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np
from scipy.interpolate import CubicHermiteSpline, PchipInterpolator


from real_robot.control.teleop_guard.urdf_limits import LIMIT_POLICY, MODEL, read_limits
GROUPS = ("left_arm", "right_arm", "head", "waist", "lifter")
GRIPS = ("left_grip", "right_grip")
HZ = 200
KNOT_HZ = 50
MAX_TIMELINE_S = 90
MAX_SOURCE_GAP_NS = 50_000_000
MANIFEST_SCHEMA = "cruzr_sync_replay_dryrun_urdf_v2"


def read(path):
    return json.loads(path.read_bytes())


def digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_capture(episode):
    meta = read(episode / "session.json")
    preparation = read(episode / "upper22_preparation.json")
    job = preparation.get("job", "")
    if not re.fullmatch(r"[0-9a-f]{16}", job):
        raise ValueError("Invalid Upper22 preparation identity")
    if (meta.get("phase") != "finished" or meta.get("validation_only") is not False
            or meta.get("data_complete") is not True or meta.get("demonstration_complete") is not True
            or meta.get("writer_error") or not meta.get("base_identity_check", {}).get("verified")):
        raise ValueError("Complete capture with verified command provenance required")
    prepared = episode / "derived" / job
    source = read(prepared / "source.json")
    reviewed = read(prepared / "preview.json")
    source_sha = digest({key: value for key, value in source.items() if key != "sha256"})
    if (source.get("schema") != "cruzr_fullbody_source_v1" or source.get("model_sha256") != MODEL
            or source.get("sha256") != source_sha or reviewed.get("source_sha256") != source_sha
            or source.get("metadata_sha256") != sha(episode / "session.json")
            or source.get("session") != preparation.get("session")
            or reviewed.get("replay_mode") != "upper22" or reviewed.get("chassis") != "excluded"
            or reviewed.get("recorded_chassis_check", {}).get("max_recorded_wheel_command_rad_s") != 0
            or any(reviewed.get("chassis_velocity_rad_s", {}).get("driving_wheel_"+side+"_joint") != 0
                   for side in ("left", "right"))):
        raise ValueError("Source digest, model, prior checks or zero-chassis evidence mismatch")
    return source


def select(rows, start, end):
    stamps = np.array([row["timestamp_ns"] for row in rows], dtype=np.int64)
    if len(stamps) < 2 or np.any(np.diff(stamps) <= 0):
        raise ValueError("Non-increasing or insufficient command timestamps")
    lo = np.searchsorted(stamps, start, side="right") - 1
    hi = np.searchsorted(stamps, end)
    if lo < 0 or hi >= len(stamps) or np.any(np.diff(stamps[lo:hi+1]) > MAX_SOURCE_GAP_NS):
        raise ValueError("Missing commands or gap over 50 ms")
    return (stamps[lo:hi+1] - start) / 1e9, rows[lo:hi+1]


def spline(t, q):
    slopes = PchipInterpolator(t, q).derivative()(t)
    slopes[0] = slopes[-1] = 0
    return CubicHermiteSpline(t, q, slopes, extrapolate=False)


def max_velocity(curve):
    # At knots and all interior extrema of the quadratic velocity.
    c3, c2, c1, _ = curve.c
    dt = np.diff(curve.x)
    turning = np.divide(-c2, 3*c3, out=np.zeros_like(c2), where=c3 != 0)
    turning = np.clip(turning, 0, dt)
    return float(np.max(np.abs(np.concatenate([c1, (3*c3*dt + 2*c2)*dt+c1,
                                                 (3*c3*turning + 2*c2)*turning+c1]))))


def curves_for(source, limits, start, end):
    span = (end-start) / 1e9
    knots = np.linspace(0, span, math.ceil(span*KNOT_HZ)+1)
    result = {}
    for group in GROUPS:
        t, rows = select(source["tracks"][group], start, end)
        names = rows[0]["positions"].keys()
        if any(row["positions"].keys() != names for row in rows):
            raise ValueError("Command group shape changed")
        for name in sorted(names):
            q = np.array([row["positions"][name] for row in rows])
            if not np.all(np.isfinite(q)):
                raise ValueError("Non-finite command: "+name)
            spec = limits[name]
            sampled = np.interp(knots, t, q)
            original = np.concatenate(([sampled[0]], q[(t > 0) & (t < span)], [sampled[-1]]))
            if not (spec.contains(float(np.min(original))) and spec.contains(float(np.max(original)))):
                raise ValueError("URDF position limit: "+name)
            # The piecewise monotone spline stays between neighboring knot values.
            curve = spline(knots, sampled)
            result[name] = (t, q, curve, spec, max_velocity(curve))
    return result


def grippers(source, start, end):
    result = {}
    for group in GRIPS:
        t, rows = select(source["tracks"][group], start, end)
        name = group.replace("grip", "gripper")
        profiles = []
        for stamp, row in zip(t, rows, strict=True):
            position = float(row["positions"][name])
            profile = row["profile"]
            if not all(math.isfinite(float(v)) for v in (position, profile["force"], profile["vel"])):
                raise ValueError("Non-finite recorded gripper field: "+name)
            profiles.append([float(stamp), position, float(profile["force"]), float(profile["vel"])])
        result[name] = profiles
    return result


def preview(episode, model_archive, from_s, to_s, requested_speed=.5):
    source = read_capture(episode)
    limits = read_limits(model_archive)
    if not math.isfinite(requested_speed) or requested_speed <= 0:
        raise ValueError("Requested speed must be finite and positive")
    first, last = source["common_interval_ns"]
    if not math.isfinite(from_s) or not math.isfinite(to_s) or not 0 <= from_s < to_s <= (last-first)/1e9:
        raise ValueError("Select an interval contained in the verified command overlap")
    start, end = first + round(from_s*1e9), first + round(to_s*1e9)
    span = (end-start)/1e9
    signals = curves_for(source, limits, start, end)
    grips = grippers(source, start, end)
    velocity_ratios = {name: speed/spec.velocity for name, (_, _, _, spec, speed) in signals.items()
                       if spec.velocity is not None}
    highest = max(velocity_ratios.values(), default=0.)
    dilation = max(1/requested_speed, highest)
    count = math.ceil(span*dilation*HZ)
    if count > MAX_TIMELINE_S*HZ:
        raise ValueError(f"Required duration {count/HZ:.2f}s exceeds 90s")
    duration = count/HZ
    factor = duration/span
    time = np.arange(count+1)/HZ
    raw_time = np.linspace(0, span, min(501, math.ceil(span*100)+1))
    tracks = {}
    for name, (t, q, curve, spec, speed) in signals.items():
        inside = (t > 0) & (t < span)
        supported = t[inside]
        protected = np.concatenate(([0.], supported, [span]))
        positions = np.interp(protected, t, q)
        original_at_grid = np.interp(raw_time, t, q)
        fitted_at_grid = curve(raw_time)
        error = float(np.max(np.abs(positions-curve(protected))))
        tracks[name] = {
            "max_error_rad": error, "max_speed_rad_s": speed/factor,
            "urdf_position_limit_rad": [spec.lower, spec.upper], "urdf_velocity_limit_rad_s": spec.velocity,
            "original": [[float(x), float(y)] for x,y in zip(raw_time, original_at_grid, strict=True)],
            "preview": [[float(x), float(y)] for x,y in zip(raw_time,fitted_at_grid,strict=True)],
            "resampled_rad": curve(np.linspace(0, span, len(time))).tolist(),
        }
    blockers = ["新版 guard 的回放写入与同一 goal 的取消/保持尚未验收",
                "起点必须绑定新鲜的最后已发目标及独立反馈，尚未生成现场起点",
                "本次轨迹需重新做碰撞与回退检查",
                "200 Hz 为离线网格，仍需核对厂商播放器实际时序",
                "头部候选按现有 Upper22 保持政策处理，不能直接使用本预览曲线"]
    maximum = max(track["max_error_rad"] for track in tracks.values())
    return {
        "schema": MANIFEST_SCHEMA, "episode": source["session"], "source_sha256": source["sha256"],
        "model_sha256": MODEL, "limit_policy": LIMIT_POLICY, "acceleration_constrained": False,
        "requested_speed": requested_speed,
        "maximum_speed_by_urdf_velocity": (1/highest if highest > 0. else None),
        "velocity_limiting_joint": max(velocity_ratios, key=velocity_ratios.get, default=None),
        "source_interval_ns": [str(start), str(end)], "interval_offset_s": from_s,
        "source_duration_s": span, "sample_hz": HZ, "samples": len(time),
        "duration_s": duration, "effective_speed": 1/factor, "max_error_rad": maximum,
        "max_speed_rad_s": max(track["max_speed_rad_s"] for track in tracks.values()),
        "grip_summary": {key: {"commands": len(rows), "force_values": sorted({row[2] for row in rows}),
                               "position_range_m": [min(row[1] for row in rows),max(row[1] for row in rows)]}
                         for key, rows in grips.items()},
        "tracks": tracks, "physical_accepted": False, "blockers": blockers,
    }


class TrackingStop:
    """Offline policy model. Production input must use synchronized motion-board feedback."""

    def __init__(self, window_s=.2, max_sample_gap_s=.075):
        self.window = round(window_s*1e9)
        self.max_gap = round(max_sample_gap_s*1e9)
        self.last = None
        self.high_since = None
        self.reason = None

    def poll(self, stamp_ns):
        """Invoke on a periodic executor tick even when feedback stops."""
        if self.reason is None and self.last is not None and stamp_ns-self.last > self.max_gap:
            self.reason = "feedback_invalid_or_stale"
        return self.reason

    def sample(self, stamp_ns, issued, feedback):
        if self.reason is not None:
            return self.reason
        if (type(stamp_ns) is not int or stamp_ns < 0 or len(issued) == 0 or len(issued) != len(feedback)
                or any(not math.isfinite(x) for x in (*issued, *feedback))
                or (self.last is not None and not 0 < stamp_ns-self.last <= self.max_gap)):
            self.reason = "feedback_invalid_or_stale"
            return self.reason
        self.last = stamp_ns
        if max(abs(a-b) for a,b in zip(issued, feedback, strict=True)) > .05:
            self.high_since = stamp_ns if self.high_since is None else self.high_since
            if stamp_ns-self.high_since >= self.window:
                self.reason = "tracking_error_0.05_rad_200_ms"
        else:
            self.high_since = None
        return self.reason


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episode", type=Path)
    parser.add_argument("model_archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--from-s", type=float, default=0.)
    parser.add_argument("--to-s", type=float, required=True)
    parser.add_argument("--speed", type=float, default=.5)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.episode.resolve()):
        parser.error("output must be outside the input capture")
    result = preview(args.episode, args.model_archive, args.from_s, args.to_s, args.speed)
    with args.output.open("x") as output:
        json.dump(result, output, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        output.write("\n")
    print(json.dumps({k:v for k,v in result.items() if k!="tracks"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
