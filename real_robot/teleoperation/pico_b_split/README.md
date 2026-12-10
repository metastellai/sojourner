# CRUZR S2 Pico 右 B 分流候选 2026-12-05

来自 P6000 原厂 ubt-controller 5.3.0 的独立 Linux amd64 PyInstaller 派生件。现场 /opt/ubt 的文件、入口和服务均未改动。此发布仅含 Pico 输入分流与 recorder，不包含新版运动 guard 或项目运动资格。

## 行为与产物

- 新入口明确选择 factory 或 project。factory 模式不读项目 lease，保留桌面、原厂 Y 进模式、A 回位、已有 init_reset 和其它字段。project 模式保持项目 session 身份绑定，过期时不向原厂模式回退。项目写入仍需独立的已获资格的 guard。
- hook 只包装经 SHA 核验的厂商 PicoPublisher.publish_joysticks 的局部 SDK 与序列化引用。SDK 的真实右 B 只读一次，将原始电平/序列送给记录器，再返回 False。厂商 DATA_COLLECT 分支和 RTM 包均得到 False。包类型为 5.3.0 的 302。输出校验在厂商发送队列之前，未知身份或 schema 停止 joystick 发布。录制器断连时仍屏蔽右 B。
- recorder 只接收经核验派生件的 raw v2 数据，校验 root 数据报凭据、PID 与启动时刻、boot、派生件 SHA、新鲜度和身份。原厂来源不用项目 lease，项目来源另查当前 lease。现场两种身份都由同一个 recorder 接收，原厂直接发出的未分流右 B 不触发 recorder。实际非 B 操控内容仍由厂商话题记录，raw v2 事件只含物理右 B 和元数据。源变化或身份过期收尾并标为不完整，序列缺口要求重新确认放开才识别下一次按键。
- `build/ubt_controller` 是派生件，SHA256 `f396d3abdfb639736eb36a374f79437498e23ad472c68c67096d66648afbee80`。`build/build-results.json` 有 17 个原始 CArchive 成员的逐项压缩字节 SHA、原 ELF 前缀 SHA、源文件 SHA 和检查结果。唯一新增归档成员为 `pyi_rth_cruzr_pico_b_split`，ELF 如实调整了 e_shoff、pydata 节长及 .shstrtab 的文件位置。
- `build/cruzr_pico_capture_replay-0.1.0+picobsplit.20261205-py3-none-any.whl` 是 recorder 候选。其 mapper 和 YAML 校验继承上一资格候选的实机基准。
- 构建在 P6000 独立 runs 目录进行。对厂商实际方法字节码使用内存 SDK、消息和发送队列做构建自检；检查单次读 B、原厂本地采集无触发、非 B 字段和 Y 路径等价、离线录制端仍屏蔽和 schema 错误停发。recorder 构建配套检查覆盖双模式身份和序列。未启动派生件、未接触现场遥操或回放。

## 需要批准的 P6000 切换

1. 等明确上线批准和空闲窗口。保存实际 unit/活动 drop-in、录制入口与运行环境。核对没有活动录制、没有项目会话、无人遥操。确认唯一生产 recorder 的 episodes 根目录是 /home/ubuntu/zihan/data/cruzr_pico/episodes，核对当前 mapper、YAML、原厂组件和本包 SHA。
2. 在 P6000 单独以 root 所有权设置 /opt/cruzr-pico-b-split/20261205。把 `service/launch.sh` 放在其根目录。在其 runtime/ 内放置派生件（0755），原样复制当前已验证的 /opt/ubt/ubt_controller/run.sh，复制当前 config/ 与 pem/ 及其权限，创建独立 logs/。runtime/_internal 只引用 /opt/ubt/ubt_controller/_internal。在 runtime/SHA256SUMS 放置 `service/SHA256SUMS.runtime`。launcher 会在原厂入口调用前核对派生件、原厂启动脚本及输入相关动态库。
3. 停唯一旧 recorder 和同一个 `ubt-controller.service`，确认旧 backend 与数据输入会话退出。仅添加 `service/30-cruzr-pico-b-split.conf.example` 对应的 30-cruzr-pico-b-split.conf，核对没有其它活动 drop-in 覆盖。daemon-reload 后只启动同一个输入 unit 一次。录制服务按原参数切到本版 wheel 后启动一次。保留既有 reader 身份和路径。录制器启动包含既有 reader 检验及 /tmp reader 缺失时从固定来源恢复的流程，一并在维护窗口确认。
4. 现场操作另行授权。先确认原厂无项目 lease 时仍能初始化，原厂 RTM 同一目标，root 状态文件有 factory 来源，单个 recorder 收到递增的 raw B。之后在空闲区由人验证 Y、A、B 的职责和右 B 按下时运动路径的 B 始终为 false。项目来源验收须已经有独立的项目写入资格，并在同一服务里显式交接模式与 session。不要并行起另一个 Pico 后端或录制器。

## 回退

由管理员在维护窗口结束录制和遥操，停同一个输入服务及新 recorder，确认派生进程退出。只移除本发布新增的 30-cruzr-pico-b-split.conf 或将其移出 systemd 读取范围；保留其它配置及所有备份。daemon-reload 后确认 ExecStart 恢复为 /opt/ubt/ubt_controller/run.sh，再启动同一 unit。按备份恢复此前唯一 recorder 的入口。回退后按原厂 B 行为处理，项目 raw B 分流在回退状态下不适用。保存两套工件和日志。
