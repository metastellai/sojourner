# Development Process

How humans and coding agents work in this repository.

## Flow

1. **Spec or issue**: a spec in `specs/` when the change touches a contract (data
   format, wire protocol, CLI, config schema, public API). Otherwise an issue or the
   PR description is enough.
2. **Plan**: steps and verification points, written before large changes.
3. **Branch**: one branch per slice, named `<type>/<short-topic>` (for example
   `feature/episode-export`). Push at least daily and open a draft PR early, so the
   work is visible and backed up.
4. **Implement**: small commits, one intent each.
5. **Verify**: `uv run just check`, plus domain checks (data validation, sim runs,
   runs against fakes). Paste the output in the PR.
6. **Review**: someone other than the author approves. An agent never reviews its
   own work.
7. **Merge**: after CI and review pass. Update `STATUS.md` in the same PR.

If a branch grows past what one reviewer can read in about 15 minutes, split it into
stacked PRs before asking for review.

## Commits

```
Short imperative subject, under 72 characters

- What changed and why, one bullet per point.
- What is not done, or only partly verified.

```

Use full branch type names such as `feature/`, rather than abbreviations.
Do not add automated AI co-author attribution. Keep the authenticated user as the
configured author and committer unless the user explicitly requests otherwise.
Independent review is still required for agent-written code.

## Specs and ADRs

- Spec: before work that changes a contract. Copy
  [000-template.md](../specs/000-template.md).
- ADR: after a decision that is hard to reverse or sets a convention, such as a data
  format, a process boundary or a transport. Copy
  [0000-template.md](adr/0000-template.md) and link it from the PR.

## Quality Gates

- Every PR passes CI (`just check`).
- Simulation or data pipeline changes include their validation output.
- Architecture or convention changes link an ADR.
- Code that talks to hardware has a fake and is tested against it
  ([hardware.md](hardware.md)). CI never connects to hardware.

## Skills Location

Team skills live in `.agents/skills/<name>/SKILL.md`: a folder with `name` and
`description` frontmatter, plus optional `scripts/` and `references/`. Codex reads
`.agents/skills`; Claude Code reads `.claude/skills`, a symlink to the same folder.
`tests/test_repo_layout.py` fails if a skill is a loose file or its `name` does not
match its folder.
