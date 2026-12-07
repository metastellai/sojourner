#!/bin/bash
set -eo pipefail
source /opt/ros/humble/setup.bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export PATH=/usr/bin:/bin
export PYTHONPATH="/opt/data-collection/profiles/recorder/src:${PYTHONPATH:-}"
for base in /opt/interfaces/* /opt/imu_interfaces/*; do
  if [ -d "$base/share/ament_index" ]; then
    export AMENT_PREFIX_PATH="$base:${AMENT_PREFIX_PATH:-}"
    export LD_LIBRARY_PATH="$base/lib:${LD_LIBRARY_PATH:-}"
    for suffix in local/lib/python3.10/dist-packages lib/python3.10/site-packages lib/python3.10/dist-packages; do
      if [ -d "$base/$suffix" ]; then export PYTHONPATH="$base/$suffix:$PYTHONPATH"; fi
    done
  fi
done
if [ "$#" -eq 0 ]; then set -- supervise; fi
exec /usr/bin/python3 -B /opt/data-collection/launcher.py "$@"
