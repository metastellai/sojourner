历史夹具的挂载和镜像证据对应当时发布。当前 Compose 配置见 [离线指南](README.md)。

# 发布验证回执

本文件只保留合成验证结论与软件文件SHA，不上传原始日志、容器/设备ID、现场路径或数据库。

## 本次待发布Compose与路径示例

实际执行[verify_mounts.py](../../deploy/docker_data_collection/verify_mounts.py)，消费本次[compose.yaml](../../deploy/docker_data_collection/compose.yaml)及[.env.example](../../deploy/docker_data_collection/.env.example)，通过`docker compose config --format json`解析真实绑定；不是手写另一份挂载表后声称验证过。

执行位置为已获准Linux Docker隔离环境，不在CI连接工作站。使用已存在的批准Linux镜像，仅以Python标准库写合成SQLite；测试覆盖层将网络设none、PID/user namespace设默认private、入口替换为合成fixture、关闭健康检查。**四个bind及其RW/RO模式不覆盖**；没有真实配置、凭据、设备、输入后端或生产数据挂载。

[机器可读回执](mount-validation.json)记录：

| 检查 | 实测 |
|---|---|
| `/data` RW | 写入合成SQLite/session成功 |
| `/config`、`/host-native`、`/run/ssh` RO | 实际写入均被拒绝，Docker inspect挂载模式一致 |
| 容器根文件系统 | 只读 |
| 宿主权限 | 文件UID与非root宿主数据所有者一致，宿主直接只读打开SQLite，quick_check=ok |
| 容器强制重建 | 生成不同容器，第二次读到前次记录并追加，行数2 |
| down后宿主直接打开 | 文件保留，行数仍2 |
| 实际Compose/示例一致 | 回执SHA与发布文件SHA一致，由CI检查防漂移 |

可在单独授权、无生产数据的Linux环境复现（镜像需自行提供）：

```bash
python3 deploy/docker_data_collection/verify_mounts.py \
  --image your-approved-local-linux-image \
  --work /srv/test/brand-new-empty-mount-case
```

脚本不拉取镜像，不运行live入口；工作目录必须全新，拒绝root执行，以验证普通宿主用户直接访问数据。它不是完整B录制或硬件验证。

## 本次源码与PNG

- 运行仓库原有`uv run just check`，不调整CI、依赖锁或质量门。
- 新增mock门控测试：无配置不查询外部、未核验SDK不放行、当前boot/guard身份、只读探测程序可编译。CI不连接机器人或工作站。
- PNG按原字节复制；外部输入锁记录SHA，测试核对图片及README相对链接。未裁剪、重绘或重新压缩。
- 公开代码为内部封装的格式/仓库布局适配；它会产生新的adapter SHA/构建image ID。**本次没有重建包含私有输入的生产镜像**，不把内部既有镜像结果冒充本次公开提交的完整镜像验收。

## 先前内部镜像基线（未上传二进制或现场证据）

先前Linux/amd64封装已做过离线导入、15类B fixture、三路合成RGB、录制中SIGTERM、重复启动与重建数据保留。这是前次镜像的隔离基线，不是本次新发布源码/真实Pico/真实相机的验收。338MiB离线包、专有SDK/模型与原始数据不在Git发布中。

## 未验证

另一台裸机、真实宿主Pico/正式桌面Start/B/夹爪、真实shm相机带宽及全话题时钟覆盖，目标SDK v0.4.1/guard/reader ABI、其他Docker版本均未通过本次测试。厂商自检采用操作者核对厂商UI并绑定当前boot的外部确认，未验证官方自动判定接口。无真实动作、无厂商升级、无生产开机服务启用。

2026-12-06 术语迁移后重新解析了 Docker Compose。除项目命名的服务和路径外，解析后的挂载和权限配置与历史回执一致。当前配置摘要见 [compose-config-validation.json](compose-config-validation.json)。历史 Linux 回执保留原始 SHA。
