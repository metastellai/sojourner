# 独立发布批准和构建输入

`host.json` 提供本机配置和兼容的已安装版本声明。它不能选择软件批准来源，也不能批准自己。
Linux 上由部署管理员在受保护的 `/etc/sojourner/approved-release.json` 配置发布记录。
运行账户需要读取权限。文件及所有父目录须由 root 持有、禁止组和其他用户写入，路径不接受
软链接。样例字段留空，实际值须通过独立的发布证据取得和复核。批准文件及现场镜像标识保留在授权存储。
[字段样例](../../deploy/docker_data_collection/config.example/approved-release.example.json)

| 输入 | 含义 |
| --- | --- |
| `release_id`、`base_image_id`、`canonical_urdf_sha256` | 独立发布标识、构建机已缓存的精确镜像 ID、原厂模型文件摘要 |
| `profiles.recorder`、`profiles.web`、`profiles.host_native` | 各外部角色 `SOURCE_ORIGIN.json` 的批准摘要。校验同时覆盖发布 manifest、逐文件内容和完整文件集合 |
| `qualified` | 已审计适配器 SDK 基线、recorder 源快照、guard SHA 和预期的不可变 robot_app 镜像标识 |
| `observed_runtime`、`target_sdk` | 历史观察值与未来目标，均不授予 ABI 资格 |

`--bundle`、`--interfaces`、`--imu-interfaces`、`--work` 都是 **Linux/amd64 构建机上的本地路径**。
bundle 的新布局为 `profiles/recorder`、`profiles/web`、`host_native` 和
`model/cruzr_s2_v1.urdf`。`host_native` 描述采集主机原生输入源码的角色，适用于不同机器。
历史展开包的 `native_p6000` 目录仍可读，两个目录同时存在时拒绝。历史 CRUZR 源码检出可改用
`--repo`，脚本支持新旧 profile 父目录中的一种。接口路径是只读、已审核且与目标平台匹配的 ROS install 层。

```bash
python3 deploy/docker_data_collection/build.py \
  --bundle /srv/vendor/approved-data-collection-source \
  --work /srv/build/data-collection-review \
  --interfaces /srv/vendor/ros-interfaces/install \
  --imu-interfaces /srv/vendor/imu-interfaces/install
```

脚本缺省读取系统批准文件。构建者可显式选择另一个同样受 root 保护的批准文件
`--approval`。`--base` 若使用，只断言批准文件中的 ID。脚本核对本地 Docker 真实 ID 和
Linux/amd64 架构，并离线提取运行层。Docker 由管理员交付已确认镜像，批准文件固定在只读镜像
中；管理员控制镜像来源和容器入口。uv 从宿主系统路径读取。给服务账户写批准文件、镜像构建或
更换容器的权限会越过该边界。更新 bundle 及其自带清单不能改变批准身份。发布换版时先另行批准，
再以同一发布记录和相应 bundle 构建或更新宿主。

构建预检和进程启动校验角色完整文件集合。每个外部角色只在自身进程导入前核对其文件集合；
加载器在执行 Python 模块前再次校验实际加载路径和源码字节。受信任的管理员负责只读部署
源码，监督器的周期健康检查不重新哈希 bundle。单独执行 doctor 会重新验证本机文件。

当前历史适配器资格为 SDK **0.3.0**，观察到的厂商运行镜像版本为 **0.4.0**，拟核对的 SDK
为 **0.4.1**。0.4.x ABI、镜像对应及 guard/reader 尚未核准。历史 0.3.0 资格只描述原适配器，
本轮 shell-free 路径在所有版本上都保守拒绝实采。 [现场接口核对](PASSIVE_CAPTURE.md)
