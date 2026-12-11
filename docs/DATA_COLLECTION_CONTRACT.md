# Docker / uv 统一采集合同与升级边界

两种入口复用同一份 adapter、独立批准的 recorder/web 源和 raw-only 数据布局。
Docker 使用宿主目录 bind 挂载，uv 直接写相同目录；不能并行启动两个真实 B 录制器。

| 项目 | 共同合同 |
|---|---|
| 控制边界 | 厂商 .so / manipulation_controller、robot_app、自检、guard、Pico/桌面均是外部依赖；不自动恢复或改用 SDK/Mink |
| 录制 | 人工 Start 独立于右 B 起停；B 屏蔽/原始输入身份属于功能，不删 |
| 布局 | `data_root/episodes/<session>/session.json`、`raw/*.db3`、`camera_raw/*.db3` |
| 三路相机 | stereo / wrist_left / wrist_right RGB，不承诺 depth 或硬件曝光同步 |
| 数据 | 原始 CDR、消息/源时戳、身份、接口和丢帧诊断；预览/训练导出是另一步 |
| 退出/重建 | 正常停止等待 recorder/web 收尾；配置、凭据和原始数据外置，重建不清数据 |
| 就绪 | ready/healthy 只表示入口前置检查和进程；不等于完整控制、按钮或数据验收 |

## 版本分层

- 当前 recorder、web 和 host_native 的固定发布以管理员独立配置的批准记录为准。
  两种入口按该记录核验来源清单、实际文件集合和文件字节。host config 只描述本机配置。
  [独立发布批准和文件布局](docker_data_collection/DEPENDENCIES.md)
- 2026-12-02 的 portable 封包曾固定当时的 recorder（d26aa2de）和独立的 web（eae99338）。
  它们属于该次发布的历史证据。更换厂商镜像时，外部源仍沿用已批准发布，换版须另行批准。
- SDK **0.3.0** 是历史 adapter 的资格基线。本轮 shell-free 路径的实采仍待单独验收。
- 2026-12-02 只读取证观察到厂商运行镜像标签 **v0.4.0**。标签、镜像 ID、加载 ELF 和
  SDK 文档/分享版本是不同证据。**v0.4.0 到 SDK v0.4.1 的对应关系尚未证实**。
- 目标 SDK v0.4.1 的消息布局、reader 链接、最终写入器/guard 和遥操输入 ABI 继续标记
  UNVERIFIED。不修改版本字符串或旧 manifest 来绕过核验，不把旁路 SDK 工作台录制认作原生 B 验收。
- 当前包不会装厂商 SDK、替换 robot_app/guard、启用另一个控制器，也不包含待上线自动接续包。
  guard 父版本变化后，该待上线包必须重新编译、隔离和现场验收。

## 本地只读检查入口

Docker：在已配置的部署目录中 `./data-collection contract`；既有已结束段使用
`./data-collection inspect SESSION_DIRECTORY_NAME`。通过现有 `/data` bind 读文件。

uv：初始化并配置 root 后运行：

```bash
uv run sojourner-data-collection --root /srv/cruzr-data-collection contract
uv run sojourner-data-collection --root /srv/cruzr-data-collection inspect \
  /srv/cruzr-data-collection/data/episodes/SESSION_DIRECTORY_NAME
```

两者输出相同 contract。inspect 不创建 ROS 节点、不联网、不发动作、不录制，
仅扫描已结束段的本地 metadata 和只读 SQLite（每库扫描超时 30 秒）。
已收尾且无非空 WAL 的数据库以 immutable 只读方式打开，支持整个数据目录只读挂载；
存在待处理 WAL 时只报告未证实收尾，不清理 WAL、不忽略未落入主库的消息。
`ok` 只表示指定布局存在且 SQLite 可读，**不表示采全或整链通过**。
输出分别列出 metadata 声称的完成状态、实际话题 count/时间跨度、数据库完整性和缺项；
`full_chain_accepted` 始终为 false。空话题的 count=0 必须人工解释。
未结束段/只有 metadata.yaml 的外部 SDK bag 不符合此合同，不自动转换或扫描活动数据库。

完整验收还需同一轮 boot/容器/PID/实际加载指纹、厂商自检结果、Start 接受、
真实 B 边沿/同段起停、反馈与三相机时间覆盖、输入来源、丢帧与时钟质量。
数据接收时戳跨度不能替代源帧连续性；当前进程与历史成功必须分开。

缺配置、缺 guard 身份或未知 ABI 会明确报告；doctor 非就绪返回非零，不从服务 active 推导成功。
本轮现场原始证据仅保留于私有仓库，公开仓库不含站点日志/设备标识/数据。

当前 shell-free 路径的实采缺项和隔离诊断见 [被动采集](docker_data_collection/PASSIVE_CAPTURE.md)。
