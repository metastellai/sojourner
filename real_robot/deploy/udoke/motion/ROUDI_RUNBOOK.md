# RouDi monitoring 冷启动步骤与回退

12 月 6 日 13:11，现场确认后已完成 ON 预置。现阶段等待现场整机关机再开机。

## 模板与现役启动机制

- 使用待部署包 `real_robot/deploy/pending/cruzr_vendor_reliability_20261206/overlays/roudi-on/iceoryx.metafile.yml`，SHA256 `8de685dafda70efa6b14747895a00c6b7e540e16f34d872f39b6d79fad8ab505`。两份原模板均为 `8bc97d5af9eb7fd5615da56f3d66177c6dac6b57ec85d0aea09e86157096c064`。隔离 UDoke 0.9.6 与 motion YAML overlay 组合做过渲染，额外唯一差异为 `-m off→on`。
- 07:35 现场启动日志显示 Docker 先恢复既有容器，`udoke-host.service` 随后只执行 `up … backend.loglect`。现有 RouDi 容器重启策略为 `always`。因此只写模板后断电，Docker 可以按既有容器的旧命令恢复 `-m off`。要保证这次冷启动就用 ON，需在整机关闭前让 Docker 保存新容器命令。需要授权下述协调预置步骤。
- `motion.debug` 在现场为 stopped，整栈 `udoke up` 无服务过滤会把它拉起来。预置调用 `udoke stop`，然后直接使用 UDoke 自带的 Compose 只重建目标服务。现场验证发现 `udoke up -c walker iceoryx.iceoryx` 会将服务名改成 `main.iceoryx.iceoryx` 并带 `--no-recreate`，未启动容器。

## 写模板与协调预置

1. P6000 每次通过已信任 host key 进入两板。核对 recorder 仍 idle、motion 日志没有更新的遥操启用或 Pico 输入，以及现场确认。记录两板 boot ID、motion 当前容器 ID/StartedAt、现用 RouDi 命令、槽位、故障和两板厂商启动基线。备份目录建议 `/home/walker/cruzr_roudi_on_20261206_backup`，同次只建一处。
2. 在 motion `/home/walker/.config/udoke/walker/` 下备份并逐项核对 `.metafiles/iceoryx.metafile.yml`、`motion/.metafiles/iceoryx.metafile.yml`、`compose.yml`。两份模板只替换为该已审核文件。用当前 Compose 做候选，仅将 `services.iceoryx.iceoryx.command` 的 `-m off` 改为 `-m on`。用两个文件分别执行 `/tmp/udoke-compose --project-directory /home/walker/.config/udoke/walker -p walker -f 文件 config --format json`，确认归一化后仅命令一处变化，再以原文件权限原子写入当前 Compose。已上线的 bb34 挂载保留。vision 配置无写入。
3. 要保证一次冷启动生效，现场准备关机后，在 motion 先用 `udoke stop -c walker` 正常停止本板厂商栈。确认 HW、t800、robot_app 和其他运动栈客户端已停止。执行 `/tmp/udoke-compose -p walker -f compose.yml up -d --no-deps --force-recreate --pull never iceoryx.iceoryx`，只预置 RouDi 容器，确认 `docker top walker-iceoryx.iceoryx-1 -eo pid,args` 中的实际 iox-roudi 是 `-m on`，HW/t800 仍停止。使用厂商停止方式且不单独重新启动其他客户端。若授权只写文件，按现场关机前应用模板的步骤走，冷启后若实际仍 OFF，报告该次未应用，停在核对阶段。
4. 操作员按厂商界面整机关机，确认关机完成，按厂商流程开机，期间充电器保持拔出。由厂商流程完成首次自检和运控启动。SSH 只观察，遇到厂商启动拒绝时保存现场错误码和回执。

## 冷启动验收与回退

- 两板先认新的 boot ID。motion `docker top walker-iceoryx.iceoryx-1 -eo pid,args` 核对真正运行的 iox-roudi 带 `-m on`；`docker logs walker-iceoryx.iceoryx-1` 对本开机时间段检查异常摘除。使用已有 `/var/lib/cruzr_vendor_observer/latest.json` 核对新 boot ID、时间、槽位数，结合有代表性的厂商进程日志和已启动的服务确认注册正常。检查原先运行的 motion 服务与现场配置均恢复。
- vision `docker logs walker-system.control_center-1` 只读取本次启动的 `DoSelfCheckMC`、`startMotion` 及回执。motion 对照新开机的 `ecmaster.*.log` 检查主站与各从站 OP、WKC/丢帧、无新增同步错误。核对 `t800_mc_server.*.log` 运控启动成功与 MC running、`robot_app.*.log` ListControllers 成功和 manipulation_controller 运行、被动关节反馈新鲜。厂商日志已有 controller 清单结果时无需另一现场 RPC。
- 若任一项失败，先留两板日志、RouDi 实际命令与槽位、主站及从站状态。现场继续暂停遥操。恢复本轮三份备份，核对两份模板 SHA 回到 `8bc97d5a…`、Compose 唯一恢复 OFF 命令且保留 bb34 overlay。如果 ON 容器已预置，按相同协调停栈、单目标 Compose 重建命令（上文第 3 步）重建 OFF，核对运行参数，然后由现场按厂商正常流程关开机一次。禁止盲目补发启动或清故障。若回退后同样不能恢复 OP，报告 EtherCAT 故障并等现场处置。
