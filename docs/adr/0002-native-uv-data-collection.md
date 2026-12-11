# 0002: Native uv data collection shares the existing recorder adapter

The original path and SSH details below describe the historical proposal. See the current
[uv offline entry](../docker_data_collection/UV.md).

Status: proposed; independent review before merge.

The repository is a uv/just Python project. Provide a real packaged host CLI rather than
requiring Docker for uv deployment. Keep Compose unchanged in its default behavior. Parameterize
only adapter paths/port; reuse the fixed production recorder/web, raw-only behavior, input
identity checks and graceful-stop supervisor. Do not introduce another recorder implementation.

uv owns the Python project and wheel. ROS Humble, system CPython 3.10, message extensions,
Pillow/NumPy/OpenCV, vendor libraries and source/model bundle remain externally provisioned and
fingerprinted. `--system-site-packages` is explicit; no automatic interpreter or SDK upgrade.
Unknown ABI cannot pass the dependency check. SDK v0.4.1 remains unqualified.

State/config/SSH/data are external absolute paths. PID ownership includes boot, start ticks and
argv; stopping uses pidfd. Locks prevent duplicate supervisors for one root. Other recording
services must be stopped by the operator before real data-collection. Fixtures are explicit, localhost
only and marked synthetic, and are tested without network or production mounts.

See [spec](../../specs/002-uv-data-collection.md), [operator guide](../docker_data_collection/UV.md) and
[test receipt](../docker_data_collection/UV_TEST_RECEIPT.md). No production service is enabled here.
