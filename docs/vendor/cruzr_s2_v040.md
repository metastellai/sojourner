# CRUZR S2 v0.4.0 vendor interface observations

The installed motion and vision images are v0.4.0. The audited motion image starts with `3c741474`. ROSA 2.2.11 and UDoke 0.9.6 are separate components. The P6000 input stack uses `ubt_controller` 5.3.0 and `ubt-remote-control` 4.1.0. The available v0.4.1 SDK package is tracked separately from the installed image.

| Area | Observed behavior and project response |
| --- | --- |
| Teleoperation startup | The examined v0.4.0 factory YAML defaults to `init_reset: false`. The approved project overlay sets it to true to return to ready on entry. |
| A button and lifter | Factory A initialization moved `lifter_pitch_3` only in the observed pose. The approved overlay uses the measured ready reference of about `[0.7620, -1.6075, 0.8435]` rad. The lift watcher follows the CC mode and avoids duplicate adjustment after the dashboard action. |
| Right B | The factory 5.3.0 path also uses B in robot input, which can toggle force detection protection. The P6000 hook preserves the real B event for data collection and masks it in robot-bound data before the factory branch and serialization. A and Y remain available for their factory functions. |
| CoreMode status | Factory `/mc/teleoperation/enable` is an event stream. The recorder uses fresh `/mc/teleoperation/web_comm` and nonzero `content.main_mode` for direct sessions. A false enable event still ends the recording. |
| OutlineSdkPlay | The installed player accepts a timestamped Utars MotionData file and a goal UUID. A same-UUID cancellation and a successful full 1.0× dual-arm run were observed. In the 8.323 s run, actual issued versus measured peaked at 0.03374 rad. Plan-clock comparison peaked at 0.29528 rad. Right elbow roll plan-to-issued offset fitted 99–206 ms across segments, and issued-to-measured fitted about 25 ms. Vendor stage timing needs an explicit progress or write receipt. |
| RouDi | With factory `-m off`, killed fixture processes retained Iceoryx slots and repeated exits raised registrations 2→3→4. Monitoring enabled with `-m on` reclaimed dead registrations in isolation. The motion overlay and cold-boot checks record the field procedure. |
| UDoke rebuild | UDoke regenerated Compose and lost manual vendor container edits, including wrist camera bindings. Persistent project changes live in the consumed metafiles and bind-mounted sources. A 12:53 CC rebuild was closely followed by EtherCAT frame loss, WKC 29/75 and 23 SAFEOP stations. The ordering was observed. An internal causal mechanism remains unconfirmed. |
| Charging startup | Factory CC config sets `is_allow_motion_while_charging: false`, and an affected startup returned `ec:19`. The reviewed project overlay changes that property to true. Cold-boot verification runs through CC self-check, motion start and EtherCAT OP. See the runbook for prerequisites. |
| ROSA client | Repeated Python ListControllers grew about 1.7–1.9 KiB per call after GC/trim in the v0.4.0 fixture. Project health queries use passive state or a bounded one-shot process. |

## Questions for the vendor

1. Document the actual `OutlineSdkPlay` frame format, group order, timing, interpolation, progress and write receipts. Specify cancellation and queue/hold semantics for arms, head, waist, lifter and PGC grippers. Clarify official A000027/A000028 file format, mode, progress and cancellation interfaces.
2. Document supported axis limits and the controller's response to each limit. Clarify the official meaning of the gripper force field `140`, the PGC speed units, and legal ranges.
3. Explain the `init_reset` default change, the third-only A-button lift behavior, CoreMode 10, and any supported way to coordinate the two initialization announcements.
4. Confirm supported Iceoryx monitoring flags for the deployed build, the Python ROSA leak fix version, the hw SIGABRT recovery procedure, and the supported way to persist UDoke project overrides. Explain the CC replacement and EtherCAT timing interaction.
5. Confirm the requirements for operation while charging and the published behavior of CC self-check before enabling motion.
6. Provide the matching ROSA 2.2.11 C++ development artifacts, the formal `JointSpaceKnot` layout, and the controller receive/consume acknowledgments. Confirm the expected rear mono and waist RGBD sensor behavior on this hardware.

Relevant configuration and procedures are under [field sources](../../real_robot/README.md). Full-body replay remains offline pending qualification of the vendor player and gripper output after cancellation.
