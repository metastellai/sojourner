# CRUZR S2 双板离线恢复

在 vision 的 `/home/walker/vendor_sdk/<版本>/` 以 walker 运行 `bash install.sh --check` 查看包校验和两板空间。只有得到实际维护授权后才运行 `bash install.sh --apply`。需要现场确认无人遥操、无录制、物理急停、拔充电器、电量充足。SSH 和 rsync 走 vision 到 motion 的 LAN，严格使用已有的主机密钥。motion 的镜像从 vision 以流式方式交给 Docker，避免在 motion 额外落一份大 tar。脚本只为当前这台机器人和已审查的 v0.4.1 主机基线准备。

- **v0.4.0** 是当前运行的 v0.4.0 标签镜像和配置的恢复快照。两板主机软版本是 v0.4.1，恢复不把主机降级成 v0.4.0。保存了 motion 5 个、vision 20 个不同 ID，含当前 Compose 管理的少数已停止单元所用依赖，以及各自原标签。
- **v0.4.1** 包含原始通用离线主包、BYX 配置变体、厂商手册和模型原件。脚本固定使用通用主包的两板原始 `images.tar`；随后补齐快照所需的同版本依赖/原标签。BYX 原件保留，当前恢复路径不选择该变体。
- `original/*/config.tar` 包含板卡实际 UDoke 元文件与 Compose、现场系统与标定原件、UDoke 服务描述和 vision CC 服务描述。恢复仅应用 UDoke 配置。系统/标定/服务描述留作核查。motion 的 `cruzr_gripper_pico_tele.yaml` 单独记录当前容器内现场修改，SHA 开头 bb34f54b。若重建后的容器内 SHA 改变，须在退出急停前依现场配置回退手册核准后恢复，请勿直接验收动作。
- 真实 UDoke 0.9.6 deb 的 SHA 和大小与 v0.4.1 主包指针逐字节匹配。恢复先载入并验证两板镜像及原标签、补装相应架构 UDoke，再按现役元文件恢复原 Compose 并执行 `udoke up -c walker`，vision 另恢复 `ros2_udesk`。固定从备份的 Compose 启动以保留现场入口和挂载。准备替换前备份当时目录至恢复暂存区，失败即停并保留两板暂存路径。没有自动回退或系统重启。

## 厂商完整升级和本包的适用范围

厂商手动 SOP 的步骤是先加载两板镜像和核对 UDoke deb，随后按目标版 `replace.json` 安装配置、执行目标板宿主步骤、重建容器与现场验收。UDoke 0.9.6 提供 `udoke replace --file <目标版本厂商配置tar.gz> --endpoint 192.168.11.2:9000` 作为配套整栈变更入口。

完整厂商变更的 hooks 涉及 OTA/驱动、网络、apt、CC host proxy 和时间同步。v0.4.1 中 `install_netdata_from_apt.sh`、`install_host_proxy_deb.sh` 等含在线下载分支。这个包能从 vision 离线恢复当前 SDK 运行栈。全新板卡或涉及宿主固件、驱动、网络或 CC host proxy 的完整升级须先备齐对应版本的离线依赖并取得另外授权，再按厂商顺序处理；脚本没有自动执行这些 hooks，也没有全新板卡安装验收。此处将保留原始厂商资料以供离线审核。

当前整理只做了语法和归档核查，没有执行 `install.sh`。
