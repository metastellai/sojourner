# Portable CRUZR data collection host

需求与当前实现边界：[CRUZR S2 遥操与数采系统需求](../../docs/CRUZR_S2_TELEOPERATION_DATA_COLLECTION_REQUIREMENTS.md)（13 项需求、外部职责与待验收项）。

新机器先看[快速部署](../../docs/portable_data_collection/README.md#新机器快速部署)。

生产采集主机的源码封装入口；运行边界、挂载和启动见[使用说明](../../docs/portable_data_collection/README.md)，外部构建输入见[依赖清单](../../docs/portable_data_collection/DEPENDENCIES.md)。不启动机器人、自检、robot_app、SDK/Mink实验链或真实B录制测试。

此Git仓库不提供私有镜像、离线包、SDK、原厂URDF、现场源码快照或凭据。`Dockerfile`以`FROM scratch`消费由`build.py`生成的context，不能直接在本目录执行一个缺输入的`docker build .`并期待成功。依赖及固定软件版本见`external-inputs.lock.json`。

- `compose.yaml`：数据bind挂载RW；config、专用SSH目录和宿主原生输入状态目录RO。
- `data-collection`：导入/初始化/启动/状态/日志/正常停止；`up`不发人工Start。
- `.env.example`：新电脑路径与UID/GID示例；`IMAGE.env.example`是镜像标识模板，须按实际批准镜像填写。
- `config.example/`：宿主配置、DDS接口示例。实际配置、私钥、许可和数据不提交Git。
- `compose.fixture.yaml`、`fixture_camera.py`、`validate_linux.py`：明确标记的隔离验证；不在CI接入硬件。
- `build.py`、`extract_runtime.py`：在已授权Linux/amd64隔离Docker构建机消费固定外部依赖，绝不自动下载厂商包。

目标SDK v0.4.1的ABI尚未验证；当前固定采集合同为已审计v0.3.0。不是“代码已发布就可以升级机器人”。
