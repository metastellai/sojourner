# 新电脑：uv 原生采集入口

需求与当前实现边界：[CRUZR S2 遥操与数采系统需求](../CRUZR_S2_TELEOPERATION_DATA_COLLECTION_REQUIREMENTS.md)（13 项需求、外部职责与待验收项）。

这是与 [Docker Compose 版](README.md) 并列的 **Linux 宿主运行方式**，不调用 Docker，
不把 ROS、厂商 SDK 或 Pico 驱动变成 pip 包。默认仍是现役 raw-only 录制/网页，
核对外部依赖后进入待机；人工桌面 Start、右 B 起停。不开 SDK/Mink，不恢复机器人。

## 宿主前提

- Linux/amd64、Ubuntu 22.04、系统 CPython 3.10、ROS Humble。Mac 可做源码检查，不能代替实机运行环境。
- 已核准的 ROS 消息 install 层、NumPy、Pillow、OpenCV 和原生共享库；使用同一 Python/ROS ABI。
  Pillow 供预览/导出使用；raw-only 不自动导出 LeRobot，不安装训练依赖。
- 与 Docker 版相同的外部固定源、唯一 URDF、Pico 后端及 B 屏蔽、桌面、机器人双板 reader/
  robot_app/guard。[固定输入与 ABI](DEPENDENCIES.md) 和
  [软件锁](../../deploy/docker_data_collection/external-inputs.lock.json) 是来源依据。
- 获准的固定源 bundle 应包含 `profiles/recorder`、`profiles/web`、`native_p6000`、
  `model/cruzr_s2_v1.urdf`。前三者必须保留其 SOURCE_ORIGIN/发布指纹；普通 Git clone 不包含这些私有输入。
- SSH 客户端、目标主机已核实的 known_hosts，以及仅具所需只读检查/reader 权限的密钥。
  网络、Pico USB/图形会话、设备权限及时间同步由宿主管理；不在此入口自动配置。

目标 SDK v0.4.1 的消息、reader、guard 和厂商 ABI **未验证**。把配置版本改成 0.4.1
不会获得兼容性许可；待上线自动接续包也不包含在默认入口。当前锁定合同为 0.3.0。

## 安装和初始化

本轮 uv 交件分支是 `review/sojourner-b-uv-20261210`，基于本轮 Docker 交件，远端待发布。
获准发布后可从 GitHub clone。本地评审时将 `SOJOURNER_SOURCE` 设为持有该分支的本地
Sojourner 仓库绝对路径。先由管理员提供上述固定宿主依赖和 uv，再以将来实际运行采集的普通用户执行：

```bash
git clone --no-local --branch review/sojourner-b-uv-20261210 --single-branch "${SOJOURNER_SOURCE:-https://github.com/metastellai/sojourner.git}" sojourner
cd sojourner
git rev-parse HEAD
uv venv --python /usr/bin/python3.10 --system-site-packages .venv
uv sync --frozen --no-dev --python /usr/bin/python3.10
uv run --frozen --no-dev sojourner-data-collection --root /srv/cruzr-data-collection init
```

`/srv/cruzr-data-collection` 必须预先交给该普通用户写入，例如管理员先创建目录并赋予该用户所有权。
`init` 仅创建配置/目录，不启动进程，重复执行不覆盖现有配置。
不要用 uv 下载的新 Python 替代系统 3.10：ROS 扩展和系统包需要匹配。
`uv.lock` 锁住项目的 Python 依赖，**不锁 ROS/SDK/apt 包**；后者须另附已审核的主机清单。
项目不新增 pip 运行依赖，保留模板开发工具及 `template` import 兼容。
从此前名为 template 的本项目 venv 原地升级时，执行一次
`uv sync --frozen --reinstall-package sojourner`，避免旧分发卸载时移走同名 CLI；
全新 venv 不需要这一步。

编辑 `/srv/cruzr-data-collection/config/host.json`：

| 字段 | 示例及权限 |
|---|---|
| `bundle_root` | `/srv/vendor/capture-fixed-source`，固定源只读 |
| `ros_prefix` | `/opt/ros/humble`，只读 |
| `interface_roots` | ROS/IMU 消息 install 目录列表，只读 |
| `native_input_root` | `/srv/cruzr-host/native-input`，现役后端的状态/socket，按原服务权限接入 |
| `data_root` | `/srv/cruzr-data-collection/data`，采集用户读写 |
| `ssh_dir` | `/srv/cruzr-data-collection/ssh`，目录 0700；`id_ed25519` 0600；`known_hosts` 0644 |
| `web_host` / `web_port` | 默认 `127.0.0.1:8878`；外部访问须先获准并落实认证和授权，再设置 `web_external_access_approved: true` |

当前固定源的双板 SSH 目标沿用厂商 LAN 地址（motion `.2`、vision `.3`）；
须保持与现役源相同的网络接入，修改地址不能仅靠增加配置字段。
`config/dds.xml` 按目标网卡/发现网络设置。配置、密钥、boot/PID 身份和数据均不要提交 Git。

## 核对、待机和停止

```bash
# 离线：只核对本机源指纹、Python/ROS 导入；不连接机器人
uv run --frozen --no-dev sojourner-data-collection --root /srv/cruzr-data-collection doctor
# 明确联网的有界只读核对；不自动安装 reader、不发运动
uv run --frozen --no-dev sojourner-data-collection --root /srv/cruzr-data-collection doctor --external
```

厂商开机自检和 robot_app 是外部流程。现场确认自检通过后，记录**当前**两个 boot ID，
不是复制旧示例或把软件检查当成厂商自检：

```bash
uv run --frozen --no-dev sojourner-data-collection --root /srv/cruzr-data-collection confirm-external \
  --motion-boot "$MOTION_BOOT_ID" --vision-boot "$VISION_BOOT_ID" \
  --operator "$OPERATOR" --confirm-passed
uv run --frozen --no-dev sojourner-data-collection --root /srv/cruzr-data-collection run
```

`run` 在前台监督 recorder/web；只启动这一套，先确认旧 Docker/录制服务未在采集。
另一个终端运行 `status`，应看到 `ready=true`、`owned_supervisor_alive=true`、
`status_fresh=true`、`status_matches_supervisor=true`、阶段 `data_collection_standby_manual_Start_B`。
准备状态只在报告中的 boot ID、PID 和启动 tick 与当前 supervisor 相符时有效。刚登记而尚未首报时，
旧报告只供诊断，阶段显示 `awaiting_supervisor_status`。这只证明进程及前置检查，
不证明相机/关节等数据采齐；完成性继续按 [流程与验收](README.md) 核对。
之后才由操作者点原桌面 Start、右 B 开始/停止。这里没有新的 Start 或 B 发送器。

```bash
uv run --frozen --no-dev sojourner-data-collection --root /srv/cruzr-data-collection status
uv run --frozen --no-dev sojourner-data-collection --root /srv/cruzr-data-collection stop
```

也可在前台 Ctrl-C。停止使用 boot/PID/start-ticks/argv 身份及 pidfd。监督器强退时，存活子进程继续持有同一服务锁，
`run` 拒绝再次启动，`status` 标出 `orphaned_children`，`stop` 对核实身份的遗留子进程请求正常收尾。
收尾完成状态为 `stopped` 或 `stopped_after_supervisor_loss`；收尾失败须保留数据和身份供排查。
PID 缺乏匹配证据或 pidfd 不可用时，stop 不发送信号。
数据直接写宿主 `data_root/episodes`，同一用户可直接读取 SQLite/会话文件；
删 venv、升级 wheel 或重启入口不会删除数据。使用新的只读源版本前重新核对指纹和兼容性。

如需开机启动，可在完成真实机器验收后自行配置该用户的 systemd 服务，ExecStart 指向
本机固定 `.venv/bin/sojourner-data-collection --root /srv/cruzr-data-collection run`，
WorkingDirectory 指向固定 checkout，TimeoutStopSec 至少 90 秒；先停掉另一套录制入口。
本发布不在生产主机启用服务，开机也不会自动点 Start/B 或恢复 robot_app。

## 开发与无机器人验证

```bash
uv sync --frozen
uv run just check
uv run just data-collection --help
uv build --wheel
```

wheel 只带 Python 入口和白名单适配器/模板，不带外部源、SDK、数据或密钥。
可在已备齐依赖的另一台 Linux 机器，用其系统 Python 的 system-site-packages venv
离线 `uv pip install --offline --no-deps --python .venv/bin/python dist/sojourner-0.2.0-py3-none-any.whl`。

以下命令**仅在禁网、隔离 IPC 的测试环境和全新测试数据目录**使用，不能与真实录制并行：

```bash
sojourner-data-collection --root /tmp/data-collection-simulation init
# 先将测试配置指向已核准的固定源/ROS/消息层
sojourner-data-collection --root /tmp/data-collection-simulation fixture
sojourner-data-collection --root /tmp/data-collection-simulation fixture-run
```

显式 fixture 使用 localhost/domain 193，所有产物带 SIMULATION_ONLY 标记；
fixture-run 是监督/网页/录制待机测试，不能作为真实外部依赖通过的证据。
参见 [uv 验证回执](UV_TEST_RECEIPT.md)。

uv 官方说明：[system-site-packages](https://docs.astral.sh/uv/reference/cli/#uv-venv--system-site-packages)、
[项目运行与同步](https://docs.astral.sh/uv/concepts/projects/run/)。

## 与 Docker 的一致性

共同数据合同与升级核验见 [统一采集合同](../DATA_COLLECTION_CONTRACT.md)。新增 `contract` / `inspect` 为本地诊断；不启动 ROS 节点或第二套录制。未知新 ABI 仍不授予实际运行许可。
