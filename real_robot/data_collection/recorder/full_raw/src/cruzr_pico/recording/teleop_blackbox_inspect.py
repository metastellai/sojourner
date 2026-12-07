#!/usr/bin/env python3
"""Summarize original-signal coverage; does not decode or modify raw bags."""
import argparse
import datetime as dt
import json
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default="/home/ubuntu/miaoyi/data/teleop_blackbox")
    args = ap.parse_args()
    root = Path(args.root)
    status = root / "status.json"
    print(json.dumps({"live": json.loads(status.read_text()) if status.exists() else None}, ensure_ascii=False))
    for path in sorted(root.glob("teleop_*/session.json"), reverse=True):
        value = json.loads(path.read_text())
        rows = {}
        for topic, stat in value.get("topics", {}).items():
            duration = (stat["last_receive_wall_ns"] - stat["first_receive_wall_ns"]) / 1e9
            rows[topic] = {"messages": stat["count"],
                "receive_hz": (stat["count"]-1)/duration if duration > 0 else None,
                "max_receive_gap_ms": stat["maximum_receive_gap_ms"]}
        print(json.dumps({"session": value["session"], "phase": value["phase"],
            "started": dt.datetime.fromtimestamp(value["started_wall_ns"] / 1e9).astimezone().isoformat(),
            "missing": value.get("missing_expected_topics"), "signals": rows,
            "disk_queue_drops": value.get("queue_dropped_messages"),
            "native_queue_drops": {r["host"]: r.get("finished", r.get("stats", {})).get("queue_drops", {})
                for r in value.get("native_relays", [])}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
