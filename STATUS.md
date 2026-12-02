# Status

What works today, how it was verified, and what is blocked. Agents and new team
members read this after [AGENTS.md](AGENTS.md). Update it in the PR that changes
it; history lives in git, not here.

Last updated: YYYY-MM-DD

## Built

| Area | State | Verified by |
|---|---|---|
| Example: package skeleton and CI | Built | `uv run just check`, CI green |

## Blocked

- Example: hardware adapter waits for workstation access (owner, since YYYY-MM-DD).

## Next

- Example: first real feature.

## Portable capture publication

- Added source-only capture packaging, new-host bind examples and the original workflow PNG.
- Robot/SDK/Pico components remain external; the default does not enable SDK/Mink or motion.
- SDK v0.4.1 and real-target hardware remain unqualified; publication checks are recorded separately.
