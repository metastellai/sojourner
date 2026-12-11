# uv 原生离线采集入口

本轮 uv 交件分支是 `review/sojourner-b-least-privilege`，基于更新后的 Docker 共享适配器。
远端待发布。本地审查时将 `SOJOURNER_SOURCE` 设为持有该分支的本地仓库。Linux fixture 使用
系统 CPython 3.10 和已审核的 ROS Humble install 层。

```bash
git clone --no-local --branch review/sojourner-b-least-privilege --single-branch "${SOJOURNER_SOURCE:-https://github.com/metastellai/sojourner.git}" sojourner
cd sojourner
uv venv --python /usr/bin/python3.10 --system-site-packages .venv
uv sync --frozen --no-dev --python /usr/bin/python3.10
sojourner_cmd=.venv/bin/sojourner-data-collection
"$sojourner_cmd" --root /tmp/sojourner-review init
"$sojourner_cmd" --root /tmp/sojourner-review contract
"$sojourner_cmd" --root /tmp/sojourner-review doctor
```

`contract` 中的版本、预期 guard 和 recorder 身份来自系统批准文件。系统管理员负责独立核对和
装载该文件，`host.json` 只用于本机配置。已有字段原样保留，其中过时的 `ssh_dir` 和
`native_input_root` 不再被读取或挂载。wheel 带共享适配器和隔离模板，现场批准文件及运行层外置。
`doctor --external` 是旧入口兼容选项，返回当前缺项。实采 `run` 保守拒绝。
[批准和文件布局](DEPENDENCIES.md) · [接口证据和未完成范围](PASSIVE_CAPTURE.md)

在禁网 Linux 测试环境，使用新的测试根及已批准资料。 `direct-probe` 只需本机可用的 ROS
消息类型，不读取 bundle，也不写训练数据。

```bash
"$sojourner_cmd" --root /tmp/sojourner-review direct-probe
"$sojourner_cmd" --root /tmp/sojourner-review fixture
"$sojourner_cmd" --root /tmp/sojourner-review fixture-run
```

`fixture-run` 以前台监督器运行，`status` 只认可本轮 supervisor 自己的新鲜报告，
`stop` 通过本地 pidfd 请求收尾。同一根目录内遗留子进程会阻止重复启动。隔离合成产物
在 `SIMULATION_ONLY.json` 标记的独立数据根内。进程就绪只覆盖当前夹具。
