#!/bin/bash
set -euo pipefail

reference=${CRUZR_START_REFERENCE:-}
if [[ ! "$reference" =~ ^/opt/cruzr_native_guard/activations/[0-9a-f]{32}/startup_reference\.txt$ || ! -f "$reference" ]]; then
    printf '%s\n' 'UDoke robot_app: explicit audited activation and current original-command reference required' >&2
    exit 78
fi

# Compose command is deliberately a plain executable/script pair.
# Load the vendor environment only after the explicit activation-reference gate.
set +u
source /opt/walker/setup.bash
set -u

# The existing native guard verifies the boot-bound, single-use ticket and
# rejects absent prerequisites before executing the vendor application.
guard_release=${CRUZR_GUARD_RELEASE:-810f455f6161203072478d2755446c675ad7f751123d1c4a09664e684489f4a2}
if [[ ! "$guard_release" =~ ^[0-9a-f]{64}$ ]]; then
    printf '%s\n' 'UDoke robot_app: invalid explicit protected release' >&2
    exit 78
fi
exec /bin/bash "/opt/cruzr_native_guard/releases/$guard_release/start_guarded_app.bash"
