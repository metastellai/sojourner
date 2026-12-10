# 外部构建输入与ABI边界

本仓库只发布容器封装源码、配置示例、模拟工具和说明。以下输入由有权限的构建者另外提供；不上传、不自动下载，也不假设公开可拉取。

| 输入 | 固定契约/位置 | 为什么外置 |
|---|---|---|
| 当前生产项目源快照 | `--repo`下包含`real_robot/data_collection/pico/profiles/{recorder,web}`、`real_robot/control/manipulation/profiles/p6000`及各自SOURCE_ORIGIN/release；recorder d26aa2de、web eae99338 | 不能用模板repo或实验SDK/Mink替代；完整现场快照可能混有厂商/部署材料，不在本次发布范围 |
| 唯一原厂URDF | 外部项目`cruzr_s2_description/urdf/cruzr_s2_v1/cruzr_s2_v1.urdf`；SHA见[软件锁](../../deploy/docker_data_collection/external-inputs.lock.json) | 原厂资产，不从图或零关节值生成派生模型 |
| Linux/amd64源运行镜像 | 已核准本地缓存的固定image ID，含Ubuntu22.04/ROS Humble/Python3.10；默认ID见锁文件 | `extract_runtime.py`只取ROS/Python/ELF闭包，不分发私有基础镜像或其中仿真工程；若无权限/缓存须先取得批准输入，不能替换latest |
| 已编译ROS消息install层 | `--interfaces`与`--imu-interfaces`参数指向已审计同版本目录 | 包括Quest、MC、夹爪、相机/IMU类型支持，不能仅pip安装rclpy后宣称齐全；源码/编译ABI须同目标平台 |
| 宿主Pico/原厂输入可执行程序 | 正式安装与B屏蔽包装，图形/设备/USB或网络接入 | 专有二进制、配对和宿主权限不进Git；固定root后端/原始B身份由现役模块验证 |
| 机器人运行依赖 | motion/vision、厂商自检、唯一manipulation、robot_app/guard、预装固定reader | 外部系统，不由采集容器启用、恢复或升级；缺项等待 |
| SSH/配置/许可 | 每台目标电脑自己的只读配置和凭据目录 | 不提交.env、私钥、旧boot/PID/许可或现场设备标识 |

标准Python库用于包装器；ROS/Python第三方包来自固定运行层，逐文件runtime manifest由构建生成。`dataset-requirements.lock`所代表的独立Torch/LeRobot训练导出环境**不是**本raw-only镜像自动安装项。

## 明确的构建方法

在获准的Linux/amd64 Docker构建机上（用户应有Docker权限），先提供上述固定外部源，选择一个全新的工作目录：

```bash
python3 deploy/docker_data_collection/build.py \
  --repo /srv/vendor/cruzr-s2-fixed-source \
  --work /srv/build/cruzr-data-collection-new \
  --interfaces /srv/vendor/ros-interfaces/install \
  --imu-interfaces /srv/vendor/imu-interfaces/install \
  --tag cruzr-data-collection-host:my-reviewed-build
```

`--repo`不是当前模板仓库；缺上述目录的普通clone不能独立构建完整生产镜像。源运行镜像必须已缓存，`--base`只接受审查过的固定ID；构建使用network=none，不执行apt/pip联网安装。脚本先验证SOURCE_ORIGIN，再生成context/runtime与来源清单，最后调用Dockerfile。容器不是在本目录缺context的情况下直接`docker build .`。

构建完成后，以实际结果创建**本地、不提交**的`deploy/docker_data_collection/IMAGE.env`：

```bash
IMAGE_REF=cruzr-data-collection-host:my-reviewed-build
IMAGE_ID=$(docker image inspect "$IMAGE_REF" --format '{{.Id}}')
printf 'DATA_COLLECTION_IMAGE=%s\nIMAGE_ID=%s\n' "$IMAGE_REF" "$IMAGE_ID" > deploy/docker_data_collection/IMAGE.env
```

若使用内部批准的离线交付包，应在该包目录使用其SHA清单与`data-collection import`；本Git发布没有338MiB包、`images/`或配套`SHA256SUMS`，不要把缺文件说成已导入。发布源码的仓库格式适配不改变外部生产源锁；新构建会有自己的image ID/adapter SHA，不能冒称等于此前内部测试镜像。

## SDK v0.4.1与当前ABI

当前固定采集合同为已审计v0.3.0，目标v0.4.1尚未完成验证。原镜像使用ROS/Python本地消息类型；厂商IK、robot_app的guard私有布局/偏移及两板reader链接ABI在外部。**不在采集容器链接厂商IK/运动写入器，不意味着升级后消息和reader自动兼容。**

- soft_estop、拖动、FreeWalke、充电/导航技能不进入默认启动；不新增自动急停、拖动、底盘或上桩动作。
- WiFi/settings接口不用于容器启动修改主机网络、AP或MQTT；所有宿主接入配置外置。
- mapId→mapName/mapInfo、ChargeBehavior、技能profile结构、故障索引、NavTo互斥等由实际调用者分别适配；本采集入口不发这些请求。
- 已移除音频流/继续建图、事件推送限制不能由本包“兼容层”伪造；语音和训练导出不在本次容器已封装功能里。
- full_sdk权限与demo/mosquitto说明不构成启SDK控制的许可；本包记录同名话题不等于发布命令。
- 已准备未上线的自动接续包是独立资产，未混入默认源。换SDK或guard父版本后须重新校验实际库SHA、资源/接口、reader和最终写入器；不改旧manifest冒充已验收。

迁移到真实电脑、实际Pico/B/夹爪/相机/时钟覆盖、另一Docker版本以及v0.4.1 ABI均需后续核验。本次Git发布不安装厂商升级、不启生产开机服务、不连接机器人写入。

## 2026-12-02 版本重核

运行镜像 v0.4.0、目标 SDK v0.4.1 和 adapter 0.3.0 基线分层记录；不能互相替代。来源与验收要求见 [统一采集合同](../DATA_COLLECTION_CONTRACT.md)。原始固定 recorder/web 源仍保留其指纹；没有导入 SDK/Mink 工作台或厂商私有包。

历史外部快照路径为 `real_robot/capture/pico/profiles`。构建仅接受其中一种布局，禁止自动从另一棵树拼补。构建和启动均从适配器侧的软件锁校验 SOURCE_ORIGIN 原始字节、发布 manifest、文件集合和逐文件字节。uv 的外部 bundle 和 Docker 镜像内均使用 `profiles/{recorder,web}`、`native_p6000`、`model/cruzr_s2_v1.urdf`。安装时由维护方提供已审批且服务用户不可修改的源树或镜像。

现有 0.3.0 门禁只接受 0.3.0 配置与精确的厂商镜像 tag，并核对现场 guard 和当前 boot。观察到 v0.4.0 或配置 0.4.1 都不能放行。升级单独验收镜像/SDK 映射、消息 ABI、两板 reader、guard、厂商控制器归属和真实人工采集。
