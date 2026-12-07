#!/bin/bash
set -euo pipefail
release="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$release"
sha256sum --check --quiet --strict SHA256SUMS
runtime="$HOME/zihan/cruzr_pico_runtime/dataset_envs/lerobot044_cpu_v1/bin/python"
export CRUZR_RECORDER_SOURCE="$HOME/miaoyi/runs/deploy_vendor_reliability_recorder_cpp_20261206/recorder/src"
export CRUZR_DASHBOARD_STATE="$HOME/.local/share/cruzr-dashboard"
export PYTHONPATH="$release/vendor:$CRUZR_RECORDER_SOURCE"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
exec "$runtime" -B -m uvicorn dashboard.app:APP --host 0.0.0.0 --port 8878 --workers 1 --no-proxy-headers
