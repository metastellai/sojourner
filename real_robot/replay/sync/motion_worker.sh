#!/bin/bash
set -e
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"
sha256sum -c --quiet SHA256SUMS
source /opt/walker/setup.bash
export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}$root"
exec python3 -B -u -m real_robot.replay.sync.approved_worker "$@"
