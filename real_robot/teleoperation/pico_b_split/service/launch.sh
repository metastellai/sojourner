#!/bin/bash
# Called only by the P6000 unit after an approved input-owner handoff.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"

case "${CRUZR_PICO_B_MODE:-}" in
    factory) test -z "${CRUZR_PICO_PROJECT_SESSION:-}" ;;
    project) test -n "${CRUZR_PICO_PROJECT_SESSION:-}" ;;
    *) echo 'Select factory or project Pico B split mode' >&2; exit 78 ;;
esac

sha256sum --check --status "$root/runtime/SHA256SUMS"
exec /bin/bash "$root/runtime/run.sh"
