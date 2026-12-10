# Docker / uv 本轮隔离回归（2026-12-02）

本文件只有模拟验证摘要，不含现场日志、设备身份、凭据或真实采集。
运行端完整链路尚未验收；当前厂商 runtime v0.4.0 与目标 SDK v0.4.1 的对应/ABI 未核准。

| 项目 | 实测 |
|---|---|
| 两分支仓库门禁 | uv run just check：ruff/format + 29 个 pytest 通过 |
| Docker 构建 | 已核对 ID 的既有批准运行层 + 本次 adapter 覆盖层；构建禁网，不声称干净宿主/新 SDK 构建 |
| Docker 导出/导入 | 完整 docker save、移除本次测试 tag、docker load 后 image ID 相同；21 个验证命令通过 |
| Docker 模拟录制 | 15 个现役 B/网页用例，4 段会话、8 个 SQLite；完整性通过 |
| Docker 启停 | 无配置等待依赖；显式模拟就绪；重复 up 同实例；正常收尾、force-recreate 换实例，原数据 SHA 不变 |
| uv 安装 | Linux CPython 3.10.12 / uv 0.12.1，system-site-packages venv，离线 wheel 安装，无自动下载 Python |
| uv 模拟录制 | 同15用例/4段/8库；重复启动检查、pidfd停止、再启动及原数据可读通过 |
| RGB + 活动段停止 | Docker 每路16帧，uv每路19帧；三路 sensor_msgs/Image，B停止与录制中SIGTERM收尾均通过 |
| 新诊断 | Docker/uv contract 输出相同；inspect 扫描完成段成功，Docker整个数据bind只读时也通过 |
| 挂载 | /data RW；/config、/host-native、/run/ssh RO；根只读；普通宿主用户直接打开数据，重建/down后仍有2条模拟行 |

以上容器均 network=none、private IPC、无真实设备/密钥/宿主 Docker socket；
ROS domain193 / localhost 明确模拟。宿主 uv 运行方式在 Docker 沙箱内测试，uv程序本身不调用 Docker。
模拟段始终 `data_complete=false`；真实机器人 shm_msgs/ImageXm、带宽/丢帧、
Pico设备、厂商自检、真实Start/B、夹爪和新SDK ABI未据此验收。
未在生产启用开机服务、未部署/重启 robot_app/guard/录制器。

只读目录测试发现SQLite可能尝试创建共享内存文件：现对已结束且无非空WAL的库使用
immutable只读；有非空WAL则报告收尾未证实，既不写盘也不忽略WAL。新增回归覆盖该情况。

- 测试 adapter SHA256：`ab5c4ba375c864cf899ffe5748cc2197665a76c5b8cd293c7e6256699e013b71`。
- Docker 测试 image ID：`sha256:d672c0def971ef08f42a0a3c4d761afb6111f47feefff497ac1d6fe0474bf2fc`。
- 完整内部测试导出 SHA256：`c3abb5bf09202d62eeb1911f513c2dbeed3eab4dc5861445e68a99e146609596`，352840786 字节；未上传。
- uv wheel SHA256：`32333c89f5a605f7da257abc0d4c446f7d47489e3c748e646dbd44b7f45919a3`；wheel源码资源白名单，不含私有输入。

历史回执仍保留原时间/哈希；本文件对应本轮代码，不将历史回执改成新验证。

PR #3 独立工作树另行构建并离线安装验证：wheel SHA256 `28f8cebd6ab842861348254e55b199d5a0fbd5d2715e4e5a400fc2b2183b3977`；同15用例/4段/8库、待机/停止/再启动、contract/inspect通过；三RGB各19帧、活动段SIGTERM正常收尾。上文另一wheel指整合Docker命名工作树，两者未混用为同一包。
