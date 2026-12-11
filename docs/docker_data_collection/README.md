# 开机、自检到采集落盘

需求与当前实现边界：[CRUZR S2 遥操与数采系统需求](../CRUZR_S2_TELEOPERATION_DATA_COLLECTION_REQUIREMENTS.md)（13 项需求、外部职责与待验收项）。

## 新机器快速部署

本轮采集入口仅供离线验证。实采需要 [被动证据和直接采集资格](PASSIVE_CAPTURE.md)。

**只有 Git 代码：**本轮 Docker 交件分支是 `review/sojourner-a-least-privilege`，远端待发布。
获准发布后可从 GitHub clone。现在本地评审时，将 `SOJOURNER_SOURCE` 设为持有该分支的本地
Sojourner 仓库绝对路径。同一分支和命令适用于两种来源。使用新的工作目录和由当前用户可写的
空部署目录，本地评审可用 `DATA_COLLECTION_HOST_DIR` 指向临时目录。

```bash
git clone --no-local --branch review/sojourner-a-least-privilege --single-branch "${SOJOURNER_SOURCE:-https://github.com/metastellai/sojourner.git}" sojourner
git -C sojourner rev-parse HEAD
host_dir="${DATA_COLLECTION_HOST_DIR:-/srv/cruzr-data-collection}"
install -d -m 0750 "$host_dir"
cp -a sojourner/deploy/docker_data_collection/. "$host_dir/"
cd "$host_dir"
./data-collection init
```

初始化只生成本机配置和目录。构建测试镜像所需的独立批准文件、外部源和 ROS 运行层见
[构建输入](DEPENDENCIES.md)。使用获准且已缓存的本轮镜像后，可运行 `contract`、`inspect`、
`doctor` 及隔离的 `fixture-test` 与 `direct-probe`。doctor 的 `fixed_source_verified`
仅表示发布字节匹配，当前仍返回未就绪。常规 `up` 返回实采阻塞。

`compose.yaml` 在隔离网络中使用 `/data` 的本地可写挂载和 `/config` 的只读挂载。
`compose.fixture.yaml` 使用独立测试数据目录。历史离线镜像、隔离回执和现场操作步骤适用于
原发布，按其对应 SHA 查阅。 [历史验证回执](TEST_RECEIPT.md)

![CRUZR 历史开机、自检及采集流程](assets/boot-to-data-collection.png)

[原厂 PICO 遥操调用链](PICO_TELEOP.md)

[uv 原生离线入口](UV.md)
