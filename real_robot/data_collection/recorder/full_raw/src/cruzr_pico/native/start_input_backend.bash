#!/bin/bash
set -euo pipefail
/usr/bin/python3 /home/ubuntu/miaoyi/cruzr_native_manipulation/verify_input_backend.py
exec /bin/bash /home/ubuntu/miaoyi/ubt-controller-manipulation-gated/run.sh
