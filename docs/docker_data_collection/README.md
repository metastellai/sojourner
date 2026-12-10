# 开机、自检到采集落盘

需求与当前实现边界：[CRUZR S2 遥操与数采系统需求](../CRUZR_S2_TELEOPERATION_DATA_COLLECTION_REQUIREMENTS.md)（13 项需求、外部职责与待验收项）。

## 新机器快速部署

**最快方式是拿到已经批准的完整离线交付包，不在新电脑现场编译。GitHub只存源码/示例，没有镜像下载；仅clone仓库不能直接启动完整生产采集。**

先满足三项前提：Linux/amd64已装rootful Docker及Compose；宿主已装正式Pico输入后端/桌面和B屏蔽包装；机器人两板已按厂商流程开机、自检并运行正式robot_app/reader。Docker不会替你安装这些外部依赖或恢复机器人。

### 1. 获取交付物并放到新目录

**有完整离线交付包（推荐）：**从项目维护方取得包和可信SHA清单，两者都不在此Git仓库。以下只用于目标新电脑上的新建空目录，不覆盖既有部署：

```bash
# 在交付包及其SHA清单所在目录，先核对维护方提供的校验值。
sha256sum -c BUNDLE_SHA256.txt
# 将下面文件名替换成维护方实际交付的完整包名。
mkdir -p "$HOME/cruzr-data-collection-unpack"
tar -xzf /path/to/approved-data-collection-bundle.tar.gz -C "$HOME/cruzr-data-collection-unpack"
sudo install -d -o "$(id -u)" -g "$(id -g)" -m 0750 /srv/cruzr-data-collection
cp -a "$HOME/cruzr-data-collection-unpack/cruzr-data-collection-host/." /srv/cruzr-data-collection/
cd /srv/cruzr-data-collection
./data-collection import
./data-collection init
```

完整包带匹配的`IMAGE.env`、镜像和内部SHA清单；不要把“完整交付包”直接传给`docker load`。`data-collection import`会加载其中的Docker镜像文件。

**只有 Git 代码：**本轮 Docker 交件分支是 `review/sojourner-a-docker-20261210`，远端待发布。
获准发布后可从 GitHub clone。现在本地评审时，将 `SOJOURNER_SOURCE` 设为持有该分支的本地
Sojourner 仓库绝对路径。同一分支和命令适用于两种来源。使用新的工作目录和由当前用户可写的
空部署目录，本地评审可用 `DATA_COLLECTION_HOST_DIR` 指向临时目录。

```bash
git clone --no-local --branch review/sojourner-a-docker-20261210 --single-branch "${SOJOURNER_SOURCE:-https://github.com/metastellai/sojourner.git}" sojourner
git -C sojourner rev-parse HEAD
host_dir="${DATA_COLLECTION_HOST_DIR:-/srv/cruzr-data-collection}"
install -d -m 0750 "$host_dir"
cp -a sojourner/deploy/docker_data_collection/. "$host_dir/"
cd "$host_dir"
./data-collection init
```

`init` 只生成本机配置和目录。启动前另行取得批准镜像，或按[构建说明](DEPENDENCIES.md)提供
固定外部输入构建。从上一步的部署目录导入已核验的镜像：

```bash
# 单镜像文件须先按维护方提供的可信SHA清单核验。
docker load -i /path/to/approved-docker-image.tar.gz
# 替换为上一步实际导入、已批准的镜像tag：
IMAGE_REF=cruzr-data-collection-host:YOUR_APPROVED_TAG
IMAGE_ID=$(docker image inspect "$IMAGE_REF" --format '{{.Id}}')
printf 'DATA_COLLECTION_IMAGE=%s\nIMAGE_ID=%s\n' "$IMAGE_REF" "$IMAGE_ID" > IMAGE.env
```

不要执行缺少私有输入的`docker build .`，也不要使用不存在的公共镜像地址。没有批准镜像且没有固定构建输入时，需要先补齐交付物。

### 2. 配置本机路径、权限和接入

编辑`.env`，按下面[挂载表](#新电脑配置与挂载)设置数据、配置、SSH、真实宿主输入状态目录和UID/GID。编辑`config/dds.xml`中的本机采集IP及`config/host.json`；通过可信渠道配置`ssh/id_ed25519`和`ssh/known_hosts`，私钥0600且采集UID可读。

数据目录须由采集UID拥有并可写；不要让root创建后用777补救。确认宿主Pico后端的原始B socket确实指向此数据根的`episodes/raw_input.sock`，不能只复制旧状态文件。当前默认资格是SDK v0.3.0；v0.4.1不能仅改配置宣称兼容。

### 3. 只读核对，再进入待机

```bash
./data-collection doctor
# 从只读核对结果取得当前motion/vision的boot UUID。
# 操作者在厂商UI确认本次自检通过后，填写实际UUID和操作者：
python3 confirm_external.py --motion-boot CURRENT_MOTION_BOOT_UUID --vision-boot CURRENT_VISION_BOOT_UUID --operator YOUR_NAME --confirm-passed
./data-collection up
./data-collection status
```

示例UUID/姓名必须替换。看到`data_collection_standby_manual_Start_B`且`ready=true`才是采集待机；`dependency_wait`就按缺项检查，不通过自动回零、切SDK或清fault解决。

### 4. 人工Start、B采集和正常停止

在正式桌面人工Start，右B第一次开始、第二次结束；网页地址为`http://127.0.0.1:8878`。数据直接保存在宿主`$DATA_COLLECTION_DATA_DIR/episodes/teleop_*/`，不是容器内部临时文件。按段检查session.json、相机/状态时间覆盖和丢帧后，再认定是否采全。

```bash
# B结束、数据已收尾、正式桌面已停止遥操后：
./data-collection stop
```

`./data-collection down`可移除容器，bind数据仍在。可选随开机启动见下文[开机启动](#正常停止与可选开机启动)，默认未启用。真实新电脑/Pico/相机仍须现场验收，不能拿隔离模拟或健康灯代替。


![CRUZR开机、自检、robot_app、人工Start与B录制最终流程](assets/boot-to-data-collection.png)

PNG原始字节保留，SHA256为`2315f762397a1c8b79d3b43d651f61ace54426385728ac4400be900b06927578`。图右侧是已观察的实验路径，**不属于此容器的默认启动或构建输入**；图中的`passed=true`表达外部厂商自检通过，不是声称已实现官方自动自检查询。

原厂 PICO 的输入、模式切换与运动下发见 [CRUZR S2 原厂 PICO 遥操调用链](PICO_TELEOP.md)。

本发布使用正式录制器与固定网页profile；容器内没有自研IK/SDK写入器。motion、vision、厂商开机/自检、原生robot_app及其guard/reader由外部系统提供。容器只读核对，通过后进入采集待机；人工Start在宿主正式桌面完成，右B开始/结束一段。自检未确认时等待依赖，不结束机器人任务。

## 发布范围与前提

[容器代码](../../deploy/docker_data_collection/README.md)已发布，**镜像、338MiB离线包、专有厂商二进制、原始采集和现场日志没有上传**。先取得内部批准镜像，或按[固定外部依赖](DEPENDENCIES.md)在Linux构建；不得把当前GitHub代码当成公开SDK分发包。测试范围见[验证回执](TEST_RECEIPT.md)。

- Linux/amd64、rootful Docker与Compose；原隔离基线为Engine29.7.2/Compose5.4.0。不要求GPU；Mac/Windows Desktop、ARM、rootless和另一台裸机尚未验收。
- 宿主Pico驱动/原厂输入后端、正式桌面Start和B屏蔽包装已正确安装；头显配对、USB/udev/网络权限由宿主提供，不给容器透传全部设备。原始B经私有Unix socket交给录制器；不能换成实验XRoboToolkit/Mink。
- 原始B的宿主socket与`${DATA_COLLECTION_DATA_DIR}/episodes/raw_input.sock`必须是同一个实际路径。现役后端的兼容路径为`/home/ubuntu/zihan/data/cruzr_pico/episodes/raw_input.sock`；在新机正式安装时配置或建立受控兼容映射，不能覆盖现有真实数据目录。没有原始B接入就不能宣称B可用。
- `${DATA_COLLECTION_NATIVE_HOST_DIR}`须指向本机实际运行的原生输入guard状态/源码目录，包含当前`capture_input_status.json`和匹配的`backend_input_guard.py`；不能拷旧boot/PID/许可冒充当前身份。`/host-native`只读，不在容器内更新宿主许可。
- 默认两板网络契约为motion `192.168.11.2`、vision `192.168.11.3`；本机采集IP写在外置`config/dds.xml`，不是固定等于示例IP。ROS域0，校时由宿主/板端提供。专用SSH私钥及可信`known_hosts`外置，禁止关闭主机密钥校验。
- 只允许一套真实B录制；从旧采集主机迁移应有批准的空闲切换窗口。本文命令不是在已有生产主机上并行启动第二套录制的授权。

## 新电脑配置与挂载

假设把`deploy/docker_data_collection/`复制到目标电脑`/srv/cruzr-data-collection`。先提供批准镜像，并按实际`docker image inspect`结果填写本地`IMAGE.env`，不要提交这个文件：

```bash
cd /srv/cruzr-data-collection
cp IMAGE.env.example IMAGE.env
# 填写批准镜像tag、实际IMAGE_ID；示例中的REPLACE/YOUR值不能运行。
./data-collection init
```

`.env.example`的实际路径示例如下（不是现场设备路径或凭据）：

```dotenv
DATA_COLLECTION_UID=1000
DATA_COLLECTION_GID=1000
DATA_COLLECTION_DATA_DIR=/srv/cruzr-data-collection/data
DATA_COLLECTION_CONFIG_DIR=/srv/cruzr-data-collection/config
DATA_COLLECTION_SSH_DIR=/srv/cruzr-data-collection/ssh
DATA_COLLECTION_NATIVE_HOST_DIR=/srv/cruzr-host/native-input
DATA_COLLECTION_TEST_DATA_DIR=/srv/cruzr-data-collection/test-data
```

若实际UID/GID不同，用`id -u`、`id -g`填入`.env`；宿主目录所有者必须匹配。不要让root创建数据后再靠`chmod 777`补救。标准UID1000为原运行基线；其他UID须按实际目标机验证原始输入身份/权限。

| Compose变量 | 容器目标 | 模式 | 宿主用途与要求 |
|---|---|---|---|
| `DATA_COLLECTION_DATA_DIR` | `/data` | **RW** | 原始bag、相机bag、session/status、预览和日志；采集UID可写 |
| `DATA_COLLECTION_CONFIG_DIR` | `/config` | **RO** | `host.json`、DDS接口、自检确认；宿主可编辑，容器只读 |
| `DATA_COLLECTION_NATIVE_HOST_DIR` | `/host-native` | **RO** | 实际宿主输入guard状态/源码，宿主服务更新，容器只读 |
| `DATA_COLLECTION_SSH_DIR` | `/run/ssh` | **RO** | 专用`id_ed25519`和可信`known_hosts`；私钥0600、采集UID可读 |

这四项是bind挂载，不是容器匿名volume；模式与[实际发布Compose](../../deploy/docker_data_collection/compose.yaml)一致。根文件系统另设只读，`/tmp`等是临时tmpfs，不保存原始数据。host network服务DDS；host PID/user namespace用于原始输入SCM_CREDENTIALS核验；没有privileged、Docker socket或设备挂载。

在**目标新电脑**按实际UID/GID准备目录，例如：

```bash
sudo install -d -o 1000 -g 1000 -m 0750 /srv/cruzr-data-collection/data/episodes
sudo install -d -o 1000 -g 1000 -m 0700 /srv/cruzr-data-collection/config /srv/cruzr-data-collection/ssh
# 专用密钥和known_hosts由管理员通过可信渠道提供，不从Git获取。
chmod 600 /srv/cruzr-data-collection/ssh/id_ed25519
# DATA_COLLECTION_NATIVE_HOST_DIR指向现役后端实际目录，不创建假状态文件。
```

原始数据在宿主可直接打开，例如：

```bash
python3 -c 'import sqlite3; p="/srv/cruzr-data-collection/data/episodes/SESSION/raw/raw_0.db3"; c=sqlite3.connect("file:"+p+"?mode=ro",uri=True); print(c.execute("PRAGMA quick_check").fetchone())'
```

先停止/收尾再检查完整段；不要边写边修改SQLite。容器重建只更换进程/根文件系统，bind目录不变；不删除宿主data，不把“有文件”当作数据采全。

## 启动、就绪、人工Start与右B

厂商UI确认本次开机自检通过后，在目标机记录当前两板boot的**人工外部确认**：

```bash
python3 confirm_external.py --motion-boot 当前motion_UUID --vision-boot 当前vision_UUID --operator 操作者 --confirm-passed
./data-collection up
./data-collection status
./data-collection logs
```

没有验证过可自动证明厂商自检通过的官方接口；SSH可达、容器Running不能替代自检。两板重启后重新核对。`up`不调用start_mc、回零、清fault、切控制器或人工Start。

- `dependency_wait`：配置/外部robot_app、guard、当前输入身份或自检证据不满足。
- `dependency_draining`：依赖降级后先撤销就绪，向已创建的子进程发正常收尾信号。已写数据原位保留，异常段按 `session.json` 与存储核对，不自动补写、重标、转换或删除。每次收尾共享一个 70 秒截止时间。超时后记录 `stop_incomplete` 和仍存活的子进程 PID，同一次降级收尾到此结束。
- `recorder_starting`：录制器子进程尚未写出当前状态。
- `data_collection_standby_manual_Start_B`且`ready=true`：进程与外部前置已就绪，等待人工；不是已录好或全话题覆盖保证。
- `simulation_only=true`：模拟验证，不能作为现场就绪证据。

外部固定网页 profile 的默认监听为 `http://127.0.0.1:8878`。其 GET 状态和数据无需账号；浏览器 cookie、CSRF 与短期操作租约用于同源请求和操作互斥，不能验证人员身份。需要非 loopback 监听时，先获准并落实网络隔离、访问认证和授权，再设置 `web_host` 及 `web_external_access_approved: true`。外部 HTTPS 代理须验证原样网页的 Origin/Host 检查与按钮行为。网页“开始录制”只转交采集控制 socket。此适配器保留原始录制和检查，网页计划与 22 路预览作业由独立离线流程处理。正式桌面Start后使用右B：第一次开始、下一次结束；按住不连开。相机、反馈/指令、Pico、夹爪首末时间、丢帧、缺失话题和时钟质量必须按段检查。原始数据不补帧、不重设身体参考。

宿主原始数据目录：`$DATA_COLLECTION_DATA_DIR/episodes/teleop_*/`，含`raw/*.db3`、`camera_raw/*.db3`和`session.json`。默认keep=0保留全部段。当前封装是raw-only，不自动启动LeRobot/V5导出、upper22预览或语音/journal播报；这些不是本次已封装功能。

## 正常停止与可选开机启动

先B结束并核对收尾，再在正式桌面停止遥操，最后：

```bash
./data-collection stop
# 可移除容器；不会删除bind数据目录：
./data-collection down
```

SIGTERM给予收尾、Compose等待90秒。断电/强杀导致的不完整段必须保留异常标记，不能补造成功。迁移后不要复用旧许可或自动回放。

默认restart=no，不安装开机服务。新目标机准备完成并获准后，可按[服务示例](../../deploy/docker_data_collection/cruzr-docker-data-collection.service.example)调整路径，再由管理员安装和enable；它只启动容器等待依赖，不替机器人自检或人工Start。发布/CI没有启用生产开机服务。

## 隔离验证与SDK边界

[模拟Compose](../../deploy/docker_data_collection/compose.fixture.yaml)使用network=none、默认private PID、private IPC、domain193/localhost、独立测试目录；没有真实输入、SSH或设备挂载。取得配套私有镜像/固定外部源后可运行`./data-collection fixture-test`。测试回执区分历史镜像基线与本次源码/挂载验证，不把合成图像当真实相机或训练数据。

当前固定合同是SDK v0.3.0；目标v0.4.1的私有.so、guard、reader及ROS接口ABI仍未证实。详见[依赖与兼容性](DEPENDENCIES.md)。不在Git分发SDK，不安装升级，不恢复遥操。

## uv 原生版

不使用 Docker 的 Linux 宿主部署见 [uv 快速部署](UV.md)。两种入口不能同时启动真实录制。

## 更新后的运行依赖

Docker 与 uv 的共同数据布局、当前版本边界和只读检查见 [统一采集合同](../DATA_COLLECTION_CONTRACT.md)。厂商运行镜像 v0.4.0 已被观察到，但与 SDK v0.4.1 的对应及 guard/reader ABI 尚未核准；本发布不宣称已兼容或上线。
