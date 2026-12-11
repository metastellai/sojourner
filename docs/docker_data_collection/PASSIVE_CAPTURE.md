# 采集权限和被动接口

## 本轮可用范围

`doctor` 只检查本地配置和独立批准的发布字节。其预期 robot_app 标识和 guard SHA
来自批准文件。由于缺实际运行身份，不将声明值用作实测比对结果。常规 Docker `up` 和 uv
`run` 均拒绝实采。采集容器使用隔离网络和私有 PID，只有只读配置和本地数据挂载。
Docker 与 uv 的适配器移除了双板 SSH 健康检查、reader 安装/启动和 SSH 凭据输入。
uv fixture 子进程不继承常用 SSH agent 环境。固定外部历史 recorder 中仍有旧 SSH 代码，
只能由适配器在 localhost/domain 193 的 fixture 路径使用，其实采入口在导入前拒绝。
历史 web 的远端查询由空的本地结果替代，回放和派生作业仍禁用。

`direct-probe` 在隔离 localhost/domain 193 内用普通 ROS 订阅取得有限时间窗口内的
raw CDR 样本计数和首帧摘要。它只订阅当前图中类型精确匹配的项，保留已发现类型与实际收帧
的区别，使用观测到的耐久性类别处理 `/tf_static`。没有采集段、训练资格、控制客户端或
board shell。旧 fixture 可验证合成 B 与原始 bag 的路径，仍使用隔离测试目录。

## 归档核对

- 厂商 SDK 0.3.0 的 CC 文档将 `cc.api.info.get` 定义为客户端 request，按 `list`
  取得所选键。已列键包含型号、序列号和 systemVersion 等。没有定义 motion/vision boot ID、
  guard PID/start tick、代码 SHA、reader ABI、控制器写权限或本次自检结论。没有直接调用 CC，
  也没有周期 RPC。
- 已归档的 guard 实际状态和身份来自板上文件。现有证据没有确认采集主机可订阅等价的 ROS
  证据，尤其无法证明发布方、当前 boot、写入器健康和数据新鲜度。可见的实验 IK topic 不能代替。
- 采集机 ROS 图曾看到 `/mc/actuator_state` 的 `mc_state_msgs/msg/ActuatorState`、夹爪
  status、`/tf_static` 和厂商 `shm_msgs/msg/Image2m` / `Image1m` 端点。图中
  `/mc/teleoperation/web_comm` 有类型但该次采样没有发布者。原始 B 来自守护的 Unix
  socket，归档无等价的直接 ROS 发布端。端点或消息类型相同不足以确认同源、时钟意义或完整性。
- 原生 C++ reader 在双板本地获取 CDR，另带 DDS 发布时间、序号、丢帧/排队与资源回执。
  Python 直接接收探针仅证明接收端 CDR 可见性，是这条迁移的第一步。

## 实采缺项

需独立核对可被动认证的双板 boot、当前加载 robot_app 镜像和 guard 证据、当次厂商自检与
写入器归属、ROS/reader ABI、guarded 原始 B、同语义命令和反馈、相机跨主机传输能力、
源时间/丢帧与完整性验收。已有原始段和厂商处理规则保持由各自现役链路负责。
