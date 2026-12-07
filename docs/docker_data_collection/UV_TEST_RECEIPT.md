# uv 验证回执（2026-12-02）

范围：Linux 原生 uv wheel，运行在禁网 Linux Docker 沙箱中；Docker 只提供测试隔离，
`sojourner-data-collection` 本身不调用 Docker。没有机器人凭据、设备、host network/IPC、
宿主 Docker socket 或生产数据挂载；普通 UID、cap-drop ALL、只读系统、独立可写测试目录。

| 检查 | 实测结果 |
|---|---|
| 系统 Python / uv | CPython 3.10.12 / uv 0.12.1 |
| venv | `uv venv --offline --system-site-packages` 创建成功；frozen/no-dev/no-install-project 同步成功 |
| 安装 | `uv pip install --offline --no-deps` 安装构建出的 wheel；从 checkout 外运行已安装 CLI |
| 本地 doctor | 固定源和原厂 URDF 验证通过；rclpy、Quest、sensor_msgs、rosidl_runtime_py、NumPy/Pillow 导入通过；未联网查询 |
| 现役录制 fixture | 15 个用例通过，4 段模拟会话；无机器人域、无原生远程 relay |
| 监督入口 | fixture-run 就绪；第二个相同 root 被文件锁拒绝；status 匹配当前进程身份 |
| 正常停止 | pidfd 发送给匹配的自身监督进程；recorder/web 收尾，状态 stopped/ready=false |
| 再启动与数据 | 再启动、再停止成功；8 个先前 SQLite 文件仍在且 integrity_check=ok，普通宿主用户可读 |
| 本地质量门 | `uv run just check`：ruff/format 和 21 个 pytest 检查通过 |
| 原始流程 PNG | SHA256 `2315f762397a1c8b79d3b43d651f61ace54426385728ac4400be900b06927578`，未改字节 |

15 个现役用例包括：无 Pico 待机、启动时 B 按住、握持/enable 不触发、活动锁所有者、
B 起停、手动段不受 idle 自动停止、不自动重开、下一段、断输入保存不完整段、
重连 B 按住不重开、SQLite 完整性、网页起/B 停、B 起/网页停、任务与会话身份、拒绝过期停止身份。
这些是录制功能验证，不是机器人运动或跨板数据完整性验收。

测试源环境缺 Pillow 时 doctor 确实报未就绪；测试目录另外提供 Pillow 9.0.1 后通过。
没有安装到宿主生产 Python。NumPy 为系统 1.21.5；ROS/消息层使用只读固定外部输入。
Pillow 是外部依赖，不由 uv.lock 假装锁住。

构建 wheel：`sojourner-0.1.0-py3-none-any.whl`。
SHA256：`4cfac3e8660cc9f5c43ec9306785e01d94f6df3896ff05f9fe887e62ebe1e3d4`。
wheel 只包含 sojourner_data_collection、模板兼容包和适配器/XML 白名单资源，不含私有输入。

未验证：真实新电脑/Pico/相机/双板时钟和网络、现场 Start+B/夹爪、真实录制中信号停止、
主机开机服务，以及 SDK v0.4.1/guard/reader ABI。仅在隔离环境使用显式模拟信号，
没有部署或重启生产服务；这些测试不能替代上述实机验收。
