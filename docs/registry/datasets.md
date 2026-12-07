# CRUZR S2 data collection batches

## Factory USB teleoperation · 2026-12-06

| Field | Value |
| --- | --- |
| Batch and revision | `cruzr-s2-factory-usb-20261206`, raw revision `1` |
| Episode count and duration | 1 finished episode, 7.7207 s (20:45:10.640–20:45:18.361 CST) |
| Raw episode on P6000 | `/home/ubuntu/zihan/data/cruzr_pico/episodes/teleop_20261206_204510_f604a9ae` |
| Source | Factory direct Pico over USB, right B manual start/stop via split hook, robot CoreMode 7 |
| Collection config | `cruzr_vendor_reliability_recorder_cpp_20261206`, `manual-b`, `three-color`, `camera-max-hz=0`. Original camera frames and raw CDR |
| Coverage | Head and wrists 97/231/231 frames. Native arm targets and full-body feedback present. Clock verified. Original Pico pose and joystick topics missing, `data_complete=false` |
| Export version | `training_10hz_v5`, LeRobot v3.0 at 10 Hz. 1 episode and 77 frames, export marked finished and training ready |
| Export directory on P6000 | `/home/ubuntu/zihan/data/cruzr_pico/episodes/teleop_20261206_204510_f604a9ae/derived/training_10hz_v5/lerobot_v3` |
| Source records | `session.json`, `lerobot_export_v5.json`, and `lerobot_v3/meta/info.json` |

The export covers its designated robot and image fields. The original Pico input remains missing in the raw episode.
