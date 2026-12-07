# Recorder 修订包补齐 reader 源文件

12 月 6 日现场候选首次启动失败，原版 recorder 已恢复。这个修订仅在 wheel 的 package-data 中补齐此前遗漏的 `native_raw_reader.cpp` 和 `native_raw_reader_vision.cpp`，更新版本与清单。两个 C++ 文件与原版相同，保留现有 reader binary/source pins、Pico mapper/YAML pins 和 ROSA 修订逻辑。

从 wheel 安装到隔离目录，通过实际运行时 `validate_manifest_sources` 检查两份 C++ 源指纹。native reader deploy 与 ROSA base 查询的 12 个单元检查通过。未连接现场 reader、未启动这个版本的 recorder。现行原版服务保留，下一次切此版本待批准。
