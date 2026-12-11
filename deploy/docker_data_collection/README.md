# Portable CRUZR data collection

[初始化和隔离入口](../../docs/docker_data_collection/README.md) ·
[独立发布批准和构建](../../docs/docker_data_collection/DEPENDENCIES.md) ·
[采集权限与现场缺项](../../docs/docker_data_collection/PASSIVE_CAPTURE.md)

本轮 `compose.yaml` 供离线诊断，`compose.fixture.yaml` 使用隔离测试数据。
`data-collection init` 写本机配置。`doctor` 验证本机文件并报告实采缺项。
`direct-probe` 观察合成 ROS CDR。`inspect` 对本地完成段执行只读 SQLite 检查。
镜像、厂商包、现场批准记录和配套外部源由部署管理员在授权存储中管理。
