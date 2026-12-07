# CRUZR S2 model registry

## CRUZR pi0.5 fixed-scene tube pick and place · step 29999

| Field | Value |
| --- | --- |
| Status | 已停用 · 2026-12-06。观察与机器人执行入口已退役 |
| Checkpoint on P6000 | `/home/ubuntu/xyw/openpi/checkpoints/pi05_cruzr_s2_pick_and_place_tube_fixed_scene/cruzr-s2-tube-fixed-scene-pass120-bs8-accum2-20260925/29999` |
| Model config | `pi05_cruzr_s2_pick_and_place_tube_fixed_scene`, BS8 with accumulation 2, 30,000 updates, stored step 29999 |
| Training data | `local/cruzr_s2_pick_and_place_tube_fixed_scene_v21_20260925`, 120 episodes and 14,976 frames at 10 Hz |
| Collection and conversion | 2026-09-24 15:39:30–17:44:30 CST fixed-scene task, converted 2026-09-25 |
| Prompt | `Pick up and place the tube.` |
| Normalization SHA256 | `270cfe6342f8dc614f856d4f80b3868b77824c8d45d77a10f5ccedf5e61bdc37` |

Training used measured joints and absolute controller targets. The 2026-12-06 batch is registered separately and was outside this training run.
