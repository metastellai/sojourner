# Cruzr PICO 录制与原生回放

开发仓库：`/home/ubuntu/zihan/cruzr_pico_capture_replay`。

## 当前状态

正式本地录制已启用：`cruzr-pico-recorder.service` 与 `cruzr-pico-web.service` 共用状态，网页端口 8878。
右手 B 的原始边沿通过受校验的私有通道进入录制器；发给机器人的副本屏蔽 B，保留其余字段。
旧 `cruzr-native-B-recording.service` 必须禁用且没有运行进程，禁止两个 B 录制器并行。
X/Y 按键边沿本身不结束录制；实际退出遥操、输入断连会保存当前段并标明完整性。
实体 Pico 按键、移动遥操和完整 24D 实机回放/推理仍需现场验收，不能用隔离测试代替。

## 结构

- `src/cruzr_pico/recording/`：原始 CDR 录制、B 键边沿与防抖、原生只读转发。
- `src/cruzr_pico/native/`：现有厂商遥操会话、轨迹导出、回放计划和执行保护。
  首次迁移保留原模块布局，避免同时重写相互导入关系；旧部署脚本仅保留作来源，不能直接当新项目部署入口。
- `src/cruzr_pico/dataset.py`：原始数据完整性和丢包检查。
- `src/cruzr_pico/cli.py`：统一命令行。
- `scripts/`：ROS 环境入口与固定版本打包。
- `deployment/`：待验收服务模板。
- `tests/`：独立单元测试与隔离录制集成测试；原生模块测试保留在 `native/`。
- `docs/`：来源哈希、架构、按键审计和验收记录。

## 常用命令（在 xjmy）

```bash
cd /home/ubuntu/zihan/cruzr_pico_capture_replay
scripts/cruzr-pico status
scripts/cruzr-pico dataset check /path/to/teleop_episode
scripts/cruzr-pico dataset export /path/to/teleop_episode --from-s 10 --to-s 12 --output /path/to/arm_commands.jsonl
scripts/cruzr-pico replay inspect --output /path/to/new_snapshot.json
scripts/cruzr-pico replay prepare --source /path/to/arm_commands.jsonl --snapshot /path/to/new_snapshot.json --output /path/to/new_plan.json
scripts/cruzr-pico replay capabilities
```

正式服务使用 `record --record-mode manual-b --live-pico-new --camera-profile three-color --camera-max-hz 0`；不要额外启动第二个录制进程。`replay execute` 仍按未完成实机验收拒绝执行。
不要把 `ros2 bag play` 用于机器人控制域，原始袋中包含控制话题。
检查、导出和计划准备均不发布机器人动作；`replay inspect` 会调用既有 PC1 只读观察工具。

## 数据与版本

新录制的默认目标：`/home/ubuntu/zihan/data/cruzr_pico/episodes/`。
每条 episode 含 `session.json`、`raw/*.db3`、`receive_timing.jsonl`、接口定义与转发统计。
派生轨迹放在该 episode 的 `derived/`。每次回放另建结果目录，原始数据不覆盖。
新录制默认永久保留，不执行最近 10 条轮转。磁盘剩余不足 20 GiB 时拒绝新录制或结束当前录制。
旧记录继续保存在 `/home/ubuntu/miaoyi/data/teleop_blackbox`，原自动轮转规则尚未改变。

Git 仓库不存录制数据、凭据、厂商二进制或运行权限文件。服务从 SHA256 固定的发布目录运行，并在启动前校验文件。
`python3 scripts/build_release.py` 打包干净提交；已有未提交工作可显式使用 `--working-tree-snapshot`，清单如实记录 Git 提交、dirty 状态及每个文件哈希。打包不切换服务。

详细边界见 `docs/acceptance.md` 和 `docs/architecture.md`。

## 采集与导出约束（2026-11-14）

- 原始腕部 30/30 Hz、头部约 12 Hz，不预先降至 10 Hz。离线向实际 action 发布时间对齐，导出 10 Hz LeRobot；CDR、源 header 与 DDS 发布时间分别保留。时钟拟合不是硬件曝光同步。
- v5 的 state/action 24D 共用同一顺序与单位：上半身20轴位置rad、双夹爪位置m、左右轮速度rad/s。state取实测值，action取已发布命令；原22轴位置（含轮角）另存 observation.joint_position。旧v4派生数据与checkpoint不能直接混用，须从原始CDR重新导出并重算归一化统计；不能向旧22D模型补零或遗漏轮速执行。
- 每段开始重新读取底盘控制器、运行进程、实际加载库和传动映射身份，结束再次查询；失败或变化则拒绝正式训练导出。
- `export_manifest.json` 包含逐路发布时间间隔、发布到接收回调延迟、各源超时与短片段排除统计。门限与最短连续片段要求不因有效比例低而放宽，不跨缺口插值训练图像。
- 独立导出解释器由 `src/cruzr_pico/dataset_runtime.json` 固定，完整带哈希依赖见 `dataset-requirements.lock`，运行时核对环境和所有包版本，不借用 IsaacLab 包路径。
- 服务重启只允许录制空闲且状态新鲜时进行；保留原厂 `.so`、原厂模型及原始保持参考，不发送运动命令或切换控制器。


2026-11-14 采集运行优化：拒录分支立即恢复等待B松开的状态并上报原因；网页展示拒录原因。正式原生读者以同UID Unix socket有界分流给既有诊断黑匣子，保留最近10次诊断，停止重复高频DDS订阅和机器人端Python相机读者。慢诊断客户端断开不阻塞正式采集。

录制前确认两板chrony证据，录制期间监测板间失同步及源wall/monotonic跳变；只读检查，不调整系统时钟。出现异常保存原始段并标记clock_anomaly，不自动放行训练导出。正式导出要求clock_quality.verified=true；旧段缺少校时证据也不自动补写为通过。allow_validation仅供检查，不成为训练数据。

scripts/acceptance_watch.py用于有界的静止长期观察，只读取已有服务状态、资源记录和控制权快照。默认4小时、30秒采样，最多24小时，日志上限16MiB；不启动机器人动作或录制。观察结束前状态为running，只有完整时长且无异常才写soak_passed=true；实体VR/B键、运动、移动回放与24D推理仍须现场单独验收。
