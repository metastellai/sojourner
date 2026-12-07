# Embodied AI Agent Template

需求与当前实现边界：[CRUZR S2 遥操与数采系统需求](docs/CRUZR_S2_TELEOPERATION_DATA_COLLECTION_REQUIREMENTS.md)（13 项需求、外部职责与待验收项）。

Starting point for an embodied AI / Physical AI repository: Python with uv and just,
CI that really checks, and the files coding agents (Claude Code, Codex, Cursor) read
first.

## Quick start

1. Create a repository from this template (GitHub: "Use this template").
2. Rename the package: the `template/` folder, `name` and `packages` in
   `pyproject.toml`, and the import in `tests/test_smoke.py`. Then run `uv lock`.
3. Replace the first line of [AGENTS.md](AGENTS.md) with what this repository is,
   the examples in [STATUS.md](STATUS.md) and [GLOSSARY.md](GLOSSARY.md), and the
   access section of [docs/hardware.md](docs/hardware.md).
4. Check that everything is green:

   ```bash
   uv sync
   uv run just check
   ```

5. Keep the example skill only if this repository does asset work.

`uv sync` installs `just` as a dev dependency, so `uv run just <recipe>` works
without a system install.

## Structure

```
AGENTS.md                       agent entry point, read first (CLAUDE.md points here)
STATUS.md                       what is built, verified and blocked
GLOSSARY.md                     one word per concept
Justfile                        every command: setup, lint, fmt, test, check
pyproject.toml, uv.lock         dependencies (uv) and tool settings (ruff, pytest)
sojourner_data_collection/              native uv data collection CLI (external ROS/SDK inputs)
template/                       retained template smoke-test compatibility
tests/                          pytest; test_repo_layout.py checks doc links and skills
docs/
  README.md                     index of maintained docs
  dev-process.md                branches, commits, PRs, review, quality gates
  hardware.md                   robot and workstation access, fakes, safety rules
  adr/                          architecture decision records (copy 0000-template.md)
specs/                          specs for contract changes (copy 000-template.md)
.agents/skills/<name>/SKILL.md  team skills (Codex reads this folder)
.claude/skills                  symlink to .agents/skills (Claude Code reads this one)
.github/workflows/ci.yml        runs `just check` on every push and PR
.github/pull_request_template.md
```

## Philosophy

- Maximize useful AI assistance; keep agent context small and accurate.
- One command list: what you run locally is what CI runs.
- Small, verified, reviewed changes. Evidence before "done".
- Every hardware boundary has a fake, so CI never needs the robot.

Rules: [AGENTS.md](AGENTS.md) and [docs/dev-process.md](docs/dev-process.md).

## Portable CRUZR data collection host

Source, mount examples and operator instructions: [portable data collection](docs/portable_data_collection/README.md).
New machine: [quick deployment](docs/portable_data_collection/README.md#新机器快速部署).
External SDK/model/runtime inputs are documented; no private binary, data or image archive is included.

![Boot, factory self-check, robot_app and data collection workflow](docs/portable_data_collection/assets/boot-to-data-collection.png)

The image is preserved byte-for-byte. Its experimental right-hand branch is explanatory only and is
not enabled by the portable container. See the guide for the actual startup boundary.

Native host deployment with uv: [new-machine uv guide](docs/portable_data_collection/UV.md).
