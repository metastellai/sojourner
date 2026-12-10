# CRUZR S2 field software

The December 6 snapshot records field readbacks, project source copies, and pending candidates. Portable hosts have a separate external runtime contract; this tree is a provenance record.

| Module | Use |
| --- | --- |
| [teleoperation](teleoperation/README.md) | Pico right-B hook, lift watcher and CC tools |
| `data_collection/recorder/reliability_candidate` | Pending recorder packaging fix for C++ reader source files. The attempted transition failed and the earlier recorder was restored. |
| `data_collection/recorder/full_raw` | Pending full-raw profile with route-selected DDS and expanded coverage |
| [motion_capture](motion_capture/README.md) | Pico and Quest input streams |
| `monitoring/dashboard`, `monitoring/camera_bridge` | Eye selection, passive status and shared JPEG |
| `replay/sync`, `replay/preview`, `replay/fullbody` | Readback of the December 6 dual-arm replay and the separate offline full-body candidate |
| `deploy/udoke`, `deploy/chrony`, `deploy/vendor_sdk` | Site overlays, time sync and vendor offline install scripts |

Run `python3 tools/check_field_sources.py` to verify source hashes. Each recorder profile keeps its own source and release metadata. For recorder tests add that profile's `src` and `src/cruzr_pico/recording` to `PYTHONPATH`. Replay fixtures read the matching vendor URDF and separately stored fixture data. Build the dashboard frontend in `monitoring/dashboard/frontend`.

The site SDK, vendor runtime, credentials, and data remain external. Deployment recipes reference their original names and paths. Review and site approvals are required before any hardware use.

## Candidate identities

| Candidate | Archived identity and origin |
| --- | --- |
| Recorder reader packaging fix | `cruzr_vendor_reliability_recorder_cpp_20261206`, parent `cruzr_pico_b_split_web_comm_bb34f54b_20261205`. Release manifest SHA256 `47786c04011ba3c333286119136f96721defcb62048d1906a2182c840249593c`. Archived wheel SHA256 `8da9c24286ff1b989c49045c0025e927391b78d043095197833fbc323243ccd5`. |
| Full-raw recorder | `cruzr_recorder_full_raw_20261206`. Release manifest SHA256 `fe5a235c8e5a2858517d1f8a42fcff69a2f14ff76ebb48e944408f0f974b2177`. Archived wheel SHA256 `354bfe6b3b499ea9d7450144010a71718158435e9e86dfb09dd540fe743e3566`. |
| Full-body replay | The `source/fullbody` subtree of `cruzr_replay_urdf_policy_20261206`. The published fixture takes an explicit external model argument. Its source adaptation and the summarized vendor SDK restore record are marked in `SOURCE_ORIGIN.tsv`. The December 6 dashboard and dual-arm readback does not establish a deployment of the full-body candidate. |

The manifest byte checks cover 374 source files. This review did not validate the snapshot as an installable unit. In particular, the archived Pico B hook refers to `read_lease` without a local definition, and the service references an external runtime. Both require verification against the actual installation before use. Archived wheels, installation files, and
field-readback paths remain with the CRUZR asset custodians. Historical receipts identify the
observed releases at the time; current process identity requires a separate authorized field check.
