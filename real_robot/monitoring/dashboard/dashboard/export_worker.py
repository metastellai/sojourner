"""Run the existing export function without CLI writes alongside the raw bag."""
import json
import os
from pathlib import Path
import sys

from cruzr_pico.dataset_runtime import verify_runtime
from cruzr_pico.lerobot_export import export_episode


if __name__=="__main__":
    if sys.argv[1:]==["--verify"]:
        print(json.dumps(verify_runtime()))
    else:
        episode,out=map(Path,sys.argv[1:])
        if out.resolve().is_relative_to(episode.resolve()):
            raise ValueError("Dashboard export must be outside the episode")
        os.nice(8)
        verify_runtime()
        report=export_episode(episode,out)
        print(json.dumps({k:report.get(k) for k in ("frames","training_ready","full_body_blockers")}))
