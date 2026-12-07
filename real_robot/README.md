# CRUZR S2 field software

This source snapshot supports the current site installation and separately identifies pending candidates. Portable hosts use their verified external runtime contract.

| Module | Use |
| --- | --- |
| [teleoperation](teleoperation/README.md) | Pico right-B hook, lift watcher and CC tools |
| `data_collection/recorder/active` | Current native-reader recorder, clock checks and factory `web_comm` support |
| `data_collection/recorder/full_raw` | Pending full-raw profile with route-selected DDS and expanded coverage |
| [motion_capture](motion_capture/README.md) | Pico and Quest input streams |
| `monitoring/dashboard`, `monitoring/camera_bridge` | Eye selection, passive status and shared JPEG |
| `replay/sync`, `replay/preview`, `replay/fullbody` | Current dual-arm replay and offline full-body candidate |
| `deploy/udoke`, `deploy/chrony`, `deploy/vendor_sdk` | Site overlays, time sync and vendor offline install scripts |

Run `python3 tools/check_field_sources.py` to verify source hashes. Each recorder profile keeps its own source and release metadata. For recorder tests add that profile's `src` and `src/cruzr_pico/recording` to `PYTHONPATH`. Replay fixtures read the matching vendor URDF and separately stored fixture data. Build the dashboard frontend in `monitoring/dashboard/frontend`.

The site SDK, vendor runtime, credentials, and data remain external. Deployment recipes reference their original names and paths. Review and site approvals are required before any hardware use.
