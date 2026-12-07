# 充电时厂商 CC 运控启动的冷启验收

16:19 CST 已在 vision 写入待冷启的配置。现场 CC 容器 ID `5faeaeb0e3ee…`，保持 16:09:02 启动。当前容器未挂载新的 cc.conf，仍读原值 false。两板未由本次操作重启。

## 配置和指纹

- vision 宿主 `/etc/walker/project_vendor_persistence_20261206/cc.conf` 为只改变 `cc.config.is_allow_motion_while_charging` 这一布尔值的副本。原始 SHA256 `ff8c71b7bc4f3d6081af27383438aa333e342441caa6fc7fd93d1cddb5c223b9`，新 SHA256 `c3c9cb65e939e13f553feb385f897d646f45827091c1bfc9169fe52ea7a44225`。同目录 `cc.conf.bak-20261206` 为原字节。JSON 结构对比只差该值。
- vision 的 `~/.config/udoke/walker/.metafiles/system.metafile.yml` 和 `vision/.metafiles/system.metafile.yml` 各仅增加这一只读绑定，到容器 `/opt/walker/control_center/share/control_center/config/cc.conf`。两份原模板同目录各有 `system.metafile.yml.bak-20261206`。生成的 `compose.yml` 同步加同一绑定，规范化对比唯一变更为该 volume。刚更新前的 Compose 备份名为 `compose.yml.cc-charging.bak-20261206`，保留既有相机回退备份。
- vision 16:08:58 的本次开机日志明确显示 `udoke-slave` 在启动路径将 `system.control_center` 传给 Compose，随后旧 CC 被重建，新容器 16:09:02 启动。CC 的 restart policy 是 no，实际由 UDoke 启动。这与 motion RouDi 之前仅由 dockerd 恢复旧容器的情况不同。本次没有单独做预置。

## 现场冷启和验收

1. 现场确认无人遥操、未录制，机器人周围清空且急停可及。按厂商流程整机关机，等待关机完成，接充电器后再开机。此轮只验收厂商启动链，不操作遥操或执行运动。
2. 核对两板进入新 boot ID。vision 确认 `system.control_center` 容器新建或新的 bind 已存在，`docker inspect` 核对源为上述宿主文件且只读。容器目标 `sha256sum` 须匹配新 SHA，并核对运行日志读取该配置，且现场/被动电池状态确认为正在充电。
3. 对齐本次 `DoSelfCheckMC` 和 `startMotion` 及回执，确认不再返回充电拒绝 ec:19。motion 核对新 t800 启动回执、MC running、EtherCAT 主从站全部 OP、同窗无新 fault。运控成功需连同总线证据，不能仅以进程在线签收。
4. 如果冷启仍无新挂载，或有充电拒绝/新 fault，保存日志并停下报告。若证据表明该次 UDoke 没重建 CC，预置需另外批准。等协调停机、motion 运控全部停妥，再在 vision 当前 Compose 对 CC 执行单目标 `/tmp/udoke-compose -p walker -f compose.yml up --no-start --no-deps --force-recreate --pull never system.control_center`，只新建容器配置并核对只读挂载。随后仍由现场按厂商流程整机冷启。此次未执行该命令。

## 回退

在 vision 恢复两份 `system.metafile.yml.bak-20261206` 到各自模板，恢复 `compose.yml.cc-charging.bak-20261206` 到 `compose.yml`。保留项目 cc.conf 原件与候选作证据；恢复后的模板和 Compose 无此挂载。再次核对规范化 Compose 与原备份、既有静音和手腕配置。如果回退发生在新配置生效之后，需按现场流程整机冷启。运控运行期间不单独重建 CC。
