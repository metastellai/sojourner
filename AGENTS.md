# AGENTS.md

<One line: what this repository is, and what it is not.>

Read this file first in every session, then [STATUS.md](STATUS.md) for what works
and what is blocked. Terms: [GLOSSARY.md](GLOSSARY.md). Keep changes atomic and
reviewable.

## Commands

```bash
uv sync                      # setup
uv run just check            # lint, format check and tests; CI runs the same
uv run just fmt              # format and fix lint in place
uv run just test -k <name>   # one test
uv run just data-collection --help  # packaged uv data collection CLI (native host runtime)
```

Add repository-specific recipes to the `Justfile` and list them here, so agents and
humans run the same commands.

## Development Process (mandatory)

Details: [docs/dev-process.md](docs/dev-process.md).

1. **Spec when a contract changes**: data format, wire protocol, CLI, config schema
   or public API. Write a short spec in `specs/` first and confirm it before coding.
   Other work needs only an issue or the PR description.
2. **Plan**: Write a short plan (steps + verification points) before large changes.
3. **Small changes**: One intent per commit and per PR. Use full branch types such as
   `feature/`. Push the branch at least daily. Use the human maintainer identity for both
   author and committer. Omit AI signatures, co-author lines, and attribution trailers.
4. **Verify**: Run `just check` and the relevant domain checks; paste the output. Do
   not claim success without it.
5. **Review**: Independent review before merge. No self-merge of agent-written code.
6. **Record**: Add an ADR in `docs/adr/` when an architecture decision or convention
   changes. Update `STATUS.md` when what works changes.

## Boundaries

**Ask first**
- New dependencies, data schema / format changes, or external service integrations.
- Anything that sends commands to a real robot, and any change to safety limits.
- Changes to simulation physics, asset standards, quality gates, or CI.
- Anything under `infra/`, secrets, or production configs.

**Never**
- Commit secrets or credentials, `.env` files or SSH keys.
- Connect CI or tests to a robot or a workstation. Use fakes.
- Edit generated files by hand.
- Force-push or merge without explicit human approval.
- Invent file paths, API behavior, or test results.

## Hardware

Access, fakes and safety rules: [docs/hardware.md](docs/hardware.md).

## Skills

Prefer a skill when the task matches. A skill is a folder,
`.agents/skills/<name>/SKILL.md` (Codex reads it there); `.claude/skills` links to the
same folder for Claude Code. List this repository's skills here:

- `asset-pipeline`: CAD / USD / SimReady conversion and validation (example; delete
  it if this repository does no asset work).
- NVIDIA official skills (Isaac Sim, Omniverse CAD-to-SimReady, etc.) are encouraged when relevant.

## Code & Style

- Prefer existing patterns over new abstractions.
- Small, focused changes. No speculative features.
- Comments explain *why*, not *what*.
- Keep this file short; move details to `docs/` and link them.
