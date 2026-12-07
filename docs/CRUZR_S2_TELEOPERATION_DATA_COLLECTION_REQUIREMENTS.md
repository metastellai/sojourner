# CRUZR S2 遥操与数采系统需求

适用对象为现场操作员、开发维护人员和验收人员。交付目标是让操作员在兼容的 Linux 采集主机上一键启动采集环境，确认机器人和输入链路就绪后，完成一段可追溯、可核验的原始数据录制。

范围覆盖开机、自检、原生遥操、夹爪、三路相机、录制、数据质检、故障诊断和主机迁移。回放与推理仅涉及接口约束；导航、充电桩等能力仅评估软件升级影响。本文用于团队内部重构和交付验收。

## 实现范围与阅读方式

本文保留原需求的 **13 项编号和验收目标**。下文“系统要求”“操作流程”描述产品目标，不能整体解读为当前已交付能力。当前公开代码提供采集入口与只读检查适配，不提供完整机器人控制系统。逐项实现状态见后表；真实现场整链仍待验收。

- **当前两版**：Docker Compose 和 Linux 宿主 uv 共用固定外部 recorder/web 与适配器，保留人工桌面 Start、右 B 起停；就绪仅表示已实现的前置检查和进程状态。
- **外部职责**：motion/vision 厂商开机自检、robot_app、控制器、IK/FK、guard、输入后端和桌面 Start，由厂商/宿主部署提供；本仓库不安装或恢复它们。
- **未来/待上线**：五类自动有界接续、完整质量判定、目标 SDK v0.4.1 资格与真实新主机端到端验收。待上线自动接续包不在本仓库发布内容中。

## 用户已确认的决定

1. **Q1 · 范围**：CRUZR S2 遥操与数采。回放、推理仅涉及接口约束；导航、充电仅评估软件升级对现有链路的影响。
2. **Q2 · 用途**：用于团队内部重构和交付验收。
3. **Q3 · 一键启动终点**：可解释的采集待机，明确展示就绪依据与缺项；由人点 Start 开启遥操，并用右 B 起停录制。

## 操作流程（目标；当前边界见实现对照）

1. 机器人上电并联网。motion 和 vision 启动各自的基础服务。操作员核对厂商控制中心中的开机自检结果，自检通过后确认本次启动身份。自检未通过时查看控制中心故障日志，采集界面保持等待。
2. 一键启动采集环境。采集主机检查控制链、robot_app、Pico 输入、三路相机及数据目录，显示就绪状态或具体缺项。
3. 操作员点桌面 Start 开启遥操会话。Pico 位姿及允许的遥操按键经原生输入链送往机器人。
4. Pico 右 B 首次有效按下开启一段录制，再按一次结束。录制器保存本段原始数据、会话元信息及结束原因，随后给出完整性结果。
5. 验收人员从宿主机打开本段文件，核对开始与结束时间、各路覆盖、时钟质量与已知缺口。

现有流程图同时画有历史工作台路径。正式交付流程采用图中的原生遥操分支。[开机到数采流程图](portable_data_collection/assets/boot-to-data-collection.png)

## 功能需求与验收

| 编号 | 系统要求 | 验收证据 |
| --- | --- | --- |
| BOOT-01 | 区分厂商开机自检结果和项目采集就绪状态。厂商自检通过以本次启动的厂商结果为据，现有容器支持操作员核对并登记 motion 与 vision 本次启动身份。 | 覆盖自检通过、失败、未确认和重启后旧确认失效。失败显示日志入口，其他缺项显示实际检测结果。 |
| BOOT-02 | 一键启动到采集待机。界面分别展示自检、robot_app 与保护身份、控制就绪、Pico 输入、三路相机和数据目录。全部满足时提示可按 Start。 | 干净启动、逐项缺失和恢复均可复现。重复启动保持单实例。无人工 Start 时运动目标数为零，无有效右 B 时录制段数为零。 |
| CTRL-01 | 遥操、回放和推理使用唯一正式 manipulation_controller 控制链。IK/FK 使用厂商 .so，使用唯一原厂 URDF，固定关节变换由 URDFFrames 处理。保护和应用状态按实际加载身份判断。 | 核对已加载控制器、程序与库指纹、模型指纹和实际指令来源。回放与推理接入时核对数据契约版本、关节顺序与单位。 |
| CTRL-02 | 五类普通事件有界接续。有限突跳限速，输入失效或 IK 异常时保持并在恢复后继续，启动从最后真实已发指令平滑过渡，跟踪误差达到 0.05 rad 持续 200 ms 时保持并在反馈恢复后接续。普通事件不结束会话、不锁 fault、不取消任务、不拒绝 Start，不要求重握或重启；保留原始参考与真实厂商故障和身份异常的处置。 | 对照输入、已发目标和反馈的时间序列逐项验收。普通事件恢复后，同一会话继续且无需重握或补跑积压目标。接续参考可追溯至最后真实已发指令。 |
| CTRL-03 | 厂商任务单次发送。到位依据厂商 SUCCEED、0.03 rad 误差验收值、无电机报错和短时稳定反馈。遇到拒绝、结果未知或核对失败时记录原因。 | 请求计数为一，回执与短时反馈对应。失败或未知场景的请求计数仍为一。 |
| GRIP-01 | 双 PGC-140-50 支持按现役方式开合并记录状态。位置 0–0.05 m、力 0–100 N、速度 0–100%，0 使用固件默认，mode 为 0。就绪依据 error_code，到位或夹持依据 pos 和 grip_state。 | 核对左右夹爪状态及实际操作侧的命令。同一时间窗内可对齐指令与反馈。启动期间额外初始化或回零请求数为零。 |
| CAP-01 | Start 开启遥操会话，右 B 只控制录制。右 B 路由保留给录制器，并在原厂遥操消息中屏蔽。一个真实输入源仅有一个 B 录制实例。 | 连续按住右 B 只产生一次边沿，第二次按下结束同一段。开启第二实例时拒绝竞争写入。验证输入中断及正常停服时的收尾和结束原因。 |
| CAP-02 | 每段保存指令与反馈、Pico、左右夹爪、三路 RGB（stereo、wrist_left、wrist_right）及正式采集配置规定的其他原始流。将会话元信息与原始文件关联。 | 以 session.json、raw 和 camera_raw 核对会话，并查验经版本化的数据字段、单位、坐标系和时间戳。导出派生数据时记录原段身份和导出结果。 |
| QA-01 | 每段给出数据完整、数据缺失或证据不足的结论，呈现流覆盖、丢弃、收尾原因和跨主机校时状态。原始数据保留真实采样。 | 用正常段、缺相机段、时钟未验证段、强制中断段验证。检查源首末时间、最大间隔和写入错误。缺帧保持可见，文件可读性和采集覆盖分别有证据。 |
| OPS-01 | 区分通信失败、底层运控退出、反馈过期、Pico 掉线、录制故障与厂商故障。优先使用被动状态，必要时按授权做一次性有界控制器盘点。厂商 603F 和应用故障码分别显示，按厂商逐码处理。 | 抽查来源、时间戳、新鲜度和状态原因。对“指令在走但电机不动”，先核对 6061、6041、603F、OP、使能、抱闸及反馈跨度。 |
| DEP-01 | 在兼容的 Linux/amd64 采集电脑支持离线导入、一键启动、状态查询、正常停止和可选开机启动。Docker 数据目录读写挂载到 /data，配置、原生输入状态与专用 SSH 目录只读挂载；uv 使用宿主原生路径和文件权限，不建立容器挂载。 | 新主机配齐 Pico 后端、桌面 Start、网络、校时及可信 SSH 后导入。宿主可直接读出录制文件，重建前后已有数据 SHA 一致。正常停服后闭合文件可读。 |
| DEP-02 | 重构按运行入口、配置引用、数据挂载和实际身份划清模块边界。保留原始采集、厂商原件及待上线发布包、对应源码、构建与测试证据。部署使用独立版本、可核验清单和已记录的回退入口。 | 逐项核对旧到新引用、实际加载组件、在线与待上线身份。上线需明确授权和空闲维护窗口。 |
| SDK-01 | SDK v0.4.1 作为目标版本。核验目标版本实物、机型配置、厂商 ABI、guard、现役原生控制及待上线接续包。厂商接口变化按实际调用点评估。 | 以版本清单、文件哈希、实际加载证据、隔离兼容性测试和现场验收记录结案。基于当前 v0.3.0 的封装证据单独保留。 |

## 交付证据与待验收项

| 工作项 | 已有证据 | 交付前待验收 |
| --- | --- | --- |
| 容器迁移 | Linux 隔离环境验证离线导入、重复启动、四段模拟录制、三路模拟 RGB、停服收尾和容器重建后的数据持久化。 | 第二台物理电脑完成一次离线安装与重启，使用真实 Pico、夹爪和相机录制，经宿主机复核数据。 |
| 开机到录制 | 已有流程、脚本入口、监控语义和历史状态证据。 | 正式链完成一次从开机、自检通过、就绪检查到 Start、右 B 起停和落盘的端到端验收，保留本次启动身份及对应会话。 |
| 有界接续 | 已有待上线发布包、源码、构建与隔离测试资料。 | 按 CTRL-02 验收正式部署身份及实际链路行为。 |
| SDK 迁移 | 已有下载准备、迁移方案及兼容性调查。 | 核实全部包件、ABI、guard、自动接续和数据契约，再完成获批的实机验收。 |

## 待团队定标

- 数据质量阈值。按正式采集配置确认每路目标频率、最大可接受间隔及跨主机时间偏差，再固化成数据质检配置。当前需求先要求输出实测值和证据。各路阈值仍待现场标定。
- 容量目标。按真实三路 RGB、指令和反馈的落盘速率，确定单班预计录制时长、最低磁盘余量和低容量提示点。使用实测值作为容量验收输入。

## 13 项需求的实际实现对照

以下对照同时适用于 uv #3 与 Docker #4；目录名差异不改变实现能力。源码入口以本分支的相对链接为准。

| 编号 | 当前实现与外部职责 | 尚未交付/待实机验证 |
| --- | --- | --- |
| BOOT-01 | [确认工具](../deploy/portable_data_collection/confirm_external.py)登记操作者已核对的厂商自检结果；[doctor](../deploy/portable_data_collection/launcher.py)将确认与当前双板 boot 绑定。 | 没有官方自检结果自动查询；不因 SSH 或容器 active 判定自检通过。厂商失败原因仍在外部控制中心查看。 |
| BOOT-02 | [监督器](../deploy/portable_data_collection/launcher.py)检查固定源/URDF、部分 robot_app/guard 身份、输入后端状态和自检登记，启动 recorder/web，输出待机状态。uv [CLI](../sojourner_data_collection/cli.py)另检查 Python/ROS 依赖。 | 没有覆盖所有相机、输入帧、控制资源和时钟的统一实时验收面板；ready 不等于整链跑通。 |
| CTRL-01 | [共同合同](DATA_COLLECTION_CONTRACT.md)声明 vendor .so/manipulation_controller；包装不产生运动命令、不切 SDK，不实现 IK/FK。 | 真实执行器资源独占、实际加载身份与回放/推理接入资格须由外部控制链核实；采集待机不能证明这些。 |
| CTRL-02 | 仅保留产品要求与外部 guard 身份检查；公开入口不包含五类接续写入器或待上线包。 | 五类行为全部待对应正式包上线与实机验收，当前代码不宣称已自动接续。 |
| CTRL-03 | 采集入口不发恢复/定位任务，不自动重试。0.03 rad 是用户指定的任务验收口径。 | 单次任务请求、SUCCEED 与稳定反馈核对属于外部受控恢复流程，不是日常开机动作或本包能力。 |
| GRIP-01 | 保留厂商位置/力/速度/mode 与 error_code 判据；录制依赖固定外部源中的原始指令与反馈。 | 本包没有 GripCmd 控制器；实际两侧命令、固件行为及力上限需核对外部部署，不能由封装替其担保。init_state/homed 不作该夹爪就绪依据。 |
| CAP-01 | [recorder 适配](../deploy/portable_data_collection/launcher.py)使用固定外部源 manual-b 模式；Start 由宿主正式桌面处理，输入后端负责 B 屏蔽；录制器负责边沿与身份。 | 仓库未内置桌面 Start 或 B 发送器。真实按键、同一输入源唯一录制器及断输入收尾仍需现场验收。 |
| CAP-02 | [共同合同](DATA_COLLECTION_CONTRACT.md)为 session.json、raw/*.db3、camera_raw/*.db3；适配器选择 three-color/raw-only/no-auto-export。 | 选择配置不证明每路实际有数据；真实 shm 相机、夹爪、指令反馈与 Pico 覆盖、消息 ABI 需逐段核对。 |
| QA-01 | [inspect_episode](../deploy/portable_data_collection/launcher.py)只读核验已结束段、SQLite quick_check、话题计数和接收时间跨度，保留 metadata 声明与观测差别。 | 不自动给出整链“采全”结论，不量化所有源帧间隔/时钟偏差；full_chain_accepted 始终 false。阈值与完整质量分类仍待定标。 |
| OPS-01 | 入口输出具体依赖缺项、进程与录制状态；inspect 为本地离线检查，不创建 ROSA 查询。 | 6061/6041/603F/OP/抱闸等电机级综合诊断由厂商/现场承担，不是当前 doctor 已实现的检查集合。 |
| DEP-01 | [Docker 入口](../deploy/portable_data_collection/data-collection)、[Compose](../deploy/portable_data_collection/compose.yaml)与 [uv CLI](../sojourner_data_collection/cli.py)实现导入/启动或 init/run、状态、停止；数据持久化有隔离证据。 | 公开 Git clone 不含私有运行层、固定源包或可直接运行的离线镜像；需另获批准的外部输入。新物理电脑和开机服务尚待验收。 |
| DEP-02 | 固定外部输入和来源锁、只读源核验、数据外置；公开仓库仅存源码/示例/文档/图。 | 不提供 P6000 原位重构或生产安装；本地待上线包须保留、重新核验并获得维护授权，不能当缓存清除。 |
| SDK-01 | [兼容说明](../deploy/portable_data_collection/COMPATIBILITY.md)明确目标 0.4.1 未核准，当前 profile 检查固定 0.3.0 身份。观察到的 runtime 0.4.0 标签不是 SDK/ABI 证明。 | 新 SDK、reader、消息、guard 私有 hook ABI 和接续包均需实际来源/编译/隔离与现场核验；修改配置版本不能使其兼容。 |

## 两版入口、配置和路径

| 项目 | Docker Compose | uv 宿主原生 |
| --- | --- | --- |
| 使用说明 | [Docker README](portable_data_collection/README.md)、[部署 README](../deploy/portable_data_collection/README.md) | [uv README](portable_data_collection/UV.md) |
| 入口 | [data collection](../deploy/portable_data_collection/data-collection)：init、import、up、status、doctor、contract、inspect、stop/down | [CLI](../sojourner_data_collection/cli.py)：init、doctor、confirm-external、run、status、contract、inspect、stop |
| 配置 | [.env 示例](../deploy/portable_data_collection/.env.example)、[host.json](../deploy/portable_data_collection/config.example/host.json)、dds.xml；配置目录挂载 /config RO | [context](../sojourner_data_collection/context.py)生成 root/config/host.json；[runtime](../sojourner_data_collection/runtime.py)按字段映射固定源、消息层及原生输入 |
| 固定源 | 经批准构建进镜像的 profiles/recorder、profiles/web、native_p6000；不从 Git 自动下载厂商输入 | bundle_root 中相同三个目录及唯一模型，来源只读；ROS/接口 install 层由宿主提供 |
| 数据 | DATA_COLLECTION_DATA_DIR → /data RW，段位于 /data/episodes | data_root/episodes，直接由运行用户写宿主文件 |
| 输入/SSH | DATA_COLLECTION_NATIVE_HOST_DIR → /host-native RO；DATA_COLLECTION_SSH_DIR → /run/ssh RO | native_input_root、ssh_dir 为宿主原生路径，按输入服务权限与专用 SSH 权限接入 |
| 权限与依赖 | [Compose](../deploy/portable_data_collection/compose.yaml)普通 UID/GID、只读根、host network/PID、private IPC；没有 Pico USB 或 Docker socket 挂载 | Linux/amd64、系统 Python 3.10、ROS Humble、消息/共享库 ABI；uv 不提供设备驱动、Pico 后端或 ROS 发行版 |
| 就绪 | doctor 在独立容器做有界只读检查；health/status 只表示采集前置和进程 | doctor 默认本地离线；doctor --external 才核对双板；run 仍检查外部前置 |
| 起停/收尾 | 人工宿主 Start + 真右 B；data collection stop 给 90 秒，监督器等待子进程收尾最多 70 秒 | 同一固定录制合同；stop 只通知身份匹配的本监督进程，等待收尾后再关机 |

宿主示例路径、UID/GID 与实际 Compose 绑定关系见 [挂载验证回执](portable_data_collection/TEST_RECEIPT.md)。数据目录必须归运行用户可读写，专用密钥目录 0700、私钥 0600；只读输入目录/socket 仍须允许容器用户按现役协议访问。重建不会删除 bind 数据，宿主同用户可直接打开；这不等于强制断电后数据库必然完整。

## 验证范围与交付边界

- 当前仓库检查：[Justfile](../Justfile)、[链接验证](../tests/test_repo_layout.py)、[共同合同回归](../tests/test_data_collection_contract.py)、[uv 检查](../tests/test_uv_data_collection.py)、[入口检查](../tests/test_portable_data_collection.py)。这些是源码/fixture 检查，不是现场验收。
- 历史隔离实测：[共同回归](VALIDATION_20261202.md)、[Docker 挂载与发布回执](portable_data_collection/TEST_RECEIPT.md)、[uv 回执](portable_data_collection/UV_TEST_RECEIPT.md)。保留原日期和范围；历史隔离验证不能替代重新构建或实机验收。
- 禁网/隔离 IPC 的模拟录制、三 RGB、停止收尾和重建持久化已有证据；模拟段仍标 SIMULATION_ONLY，data_complete=false。未验证真实 Pico/夹爪/三相机、跨板时钟、新电脑冷启动和目标 SDK ABI。
- [原厂 PICO 三图](portable_data_collection/PICO_TELEOP.md)用于解释厂商调用链；[开机到落盘 PNG](portable_data_collection/assets/boot-to-data-collection.png)含历史工作台支路，不属于默认采集入口。图片原字节保留。
- 本文不附现场 boot/PID/设备标识、站点日志、数据、凭据、私有厂商包、接续包或离线大包。生产恢复、升级、部署及控制操作均需另外授权。

## 参考资料

- [本仓库维护规则](../AGENTS.md)
- [统一采集合同](DATA_COLLECTION_CONTRACT.md)
- [固定外部依赖](portable_data_collection/DEPENDENCIES.md)
- [Docker 操作流程与挂载](portable_data_collection/README.md)
- [uv 原生操作说明](portable_data_collection/UV.md)
