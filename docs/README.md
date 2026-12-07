# Docs

需求与当前实现边界：[CRUZR S2 遥操与数采系统需求](CRUZR_S2_TELEOPERATION_DATA_COLLECTION_REQUIREMENTS.md)（13 项需求、外部职责与待验收项）。

Maintained guides. Keep each one current; superseded plans live in git history.

- [dev-process.md](dev-process.md): branches, commits, PRs, review, quality gates.
- [hardware.md](hardware.md): robot and workstation access, fakes, safety rules.
- [adr/](adr/README.md): architecture decision records.
- [specs](../specs/README.md): specs for contract changes.

- [portable_data_collection/README.md](portable_data_collection/README.md): source-only data collection container, mounts and workflow PNG.

- [Native uv data collection](portable_data_collection/UV.md): Linux host deployment and external ABI requirements.

- [统一采集合同与升级边界](DATA_COLLECTION_CONTRACT.md): Docker/uv raw data layout, version evidence and offline inspection.

- [本轮 Docker/uv 隔离回归](VALIDATION_20261202.md)

- [Dataset and model registry](registry/README.md)
- [CRUZR S2 v0.4.0 vendor interface observations](vendor/cruzr_s2_v040.md)
- [Field software and source checks](../real_robot/README.md)
