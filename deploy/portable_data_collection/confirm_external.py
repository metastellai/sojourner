#!/usr/bin/env python3
"""Operator records an external factory UI check; never contacts/controls a robot."""

import argparse
import json
import time
import uuid
from pathlib import Path

p = argparse.ArgumentParser(
    description="Only use after the factory UI self-check passed for these current boots. "
    "This is operator evidence, not an automated vendor API check."
)
p.add_argument("--motion-boot", type=uuid.UUID, required=True)
p.add_argument("--vision-boot", type=uuid.UUID, required=True)
p.add_argument("--operator", required=True)
p.add_argument("--confirm-passed", action="store_true", required=True)
a = p.parse_args()
f = Path(__file__).resolve().parent / "config/external-readiness.json"
f.parent.mkdir(exist_ok=True)
d = {
    "schema": "cruzr_external_factory_confirmation_v1",
    "verification_method": "operator_factory_UI_confirmation",
    "self_check": "passed",
    "motion_boot_id": str(a.motion_boot),
    "vision_boot_id": str(a.vision_boot),
    "operator": a.operator,
    "confirmed_wall_ns": time.time_ns(),
}
t = f.with_suffix(".tmp")
t.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
t.replace(f)
print("Recorded operator confirmation only; no robot request or Start sent.")
