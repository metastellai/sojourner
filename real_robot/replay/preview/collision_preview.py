"""Rescan a dry-run with the existing offline Upper22 collision model."""
import argparse
import json
import math
from pathlib import Path

from prepare_recording import BODY, GROUPS, scan
import prepare_recording

from real_robot.control.teleop_guard.urdf_limits import LIMIT_POLICY, MODEL, read_limits
from real_robot.replay.preview.sync_dryrun import HZ, MANIFEST_SCHEMA, read


def smooth_transition(held, target, limits):
    """Quintic blend from a verified issued target with zero end velocity and acceleration."""
    if held.keys() != target.keys() or not held.keys() <= limits.keys():
        raise ValueError("Approach joint identity mismatch")
    duration = 0.
    for name, begin in held.items():
        end = target[name]
        cap = limits[name]
        if not cap.contains(begin) or not cap.contains(end):
            raise ValueError("Approach joint outside the URDF limits: "+name)
        if cap.velocity is not None:
            duration = max(duration, 1.875*abs(end-begin)/cap.velocity)
    frames = max(1, math.ceil(duration*HZ))
    return [{n: held[n]+(target[n]-held[n])*u**3*(10+u*(-15+6*u)) for n in held}
            for u in (k/frames for k in range(frames+1))]


def plan(rows):
    duration = (len(rows)-1)/HZ
    tracks = {}
    for group in BODY:
        names = GROUPS[group][::-1] if group == "head" else GROUPS[group]
        tracks[group] = [{"t": k/HZ, "q": [row[n] for n in names]} for k,row in enumerate(rows)]
    return {"duration_s":duration,"motion_data":tracks}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("preview",type=Path)
    cli.add_argument("model_root",type=Path)
    cli.add_argument("model_archive",type=Path)
    cli.add_argument("output",type=Path)
    args = cli.parse_args()
    preview = read(args.preview)
    limits = read_limits(args.model_archive)
    if (preview.get("schema") != MANIFEST_SCHEMA or preview.get("physical_accepted") is not False
            or preview.get("model_sha256") != MODEL or preview.get("limit_policy") != LIMIT_POLICY):
        cli.error("Only analysis previews are accepted")
    prepare_recording.MODEL_ROOT = args.model_root.resolve()
    tracks = {name: data["resampled_rad"] for name,data in preview["tracks"].items()}
    held = {name: seq[0] for name,seq in tracks.items()}
    # Local numerical fixture, 0.01 rad from the recorded start target.
    held["R_shoulder_pitch_joint"] += .01
    frozen = {name: held[name] for group in ("head","lifter","waist") for name in GROUPS[group]}
    rows = [{**dict(zip(tracks,values,strict=True)), **frozen}
            for values in zip(*tracks.values(),strict=True)]
    approach = smooth_transition(held, rows[0], limits)
    return_home = smooth_transition(rows[-1], rows[0], limits)
    checks = scan([plan(approach+rows[1:]),plan(return_home),plan(rows),plan(approach)], held)
    result = {"context":"offline synthetic issued target; head, waist, lifter held",
              "physical_accepted":False,"limit_policy":LIMIT_POLICY,"approach_s":(len(approach)-1)/HZ,
              "max_issued_start_delta_rad":.01,"checks":checks}
    with args.output.open("x") as output:
        json.dump(result,output,ensure_ascii=False,indent=2)
        output.write("\n")
    print("paths/probes",len(checks),"new contacts",sum(len(row["new_mm"]) for row in checks),
          "worst deeper contact mm",max(row["worsened_mm"] for row in checks))


if __name__=="__main__":
    main()
