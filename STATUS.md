# Status

What works today, how it was verified, and what is blocked. Agents and new team
members read this after [AGENTS.md](AGENTS.md). Update it in the PR that changes
it; history lives in git, not here.

Last updated: 2026-12-07

## Built

| Area | State | Verified by |
|---|---|---|
| Example: package skeleton and CI | Built | `uv run just check`, CI green |

## Blocked

- Example: hardware adapter waits for workstation access (owner, since YYYY-MM-DD).

## Next

- Example: first real feature.

## Portable data collection publication

- Added source-only data collection packaging, new-host bind examples and the original workflow PNG.
- Robot/SDK/Pico components remain external; the default does not enable SDK/Mink or motion.
- SDK v0.4.1 and real-target hardware remain unqualified; publication checks are recorded separately.

## Native uv data collection

- `sojourner-data-collection` packages init/doctor/run/status/stop and explicit isolated fixture commands.
- Docker remains available; both reuse the same fixed external recorder/web and adapter.
- No live robot deployment or SDK v0.4.1 qualification. See [uv guide](docs/portable_data_collection/UV.md) and its test receipt.

## Current-chain compatibility review

- Shared Docker/uv contract and local finished-episode SQLite inspection; metadata claims are separate from storage observations.
- Vendor runtime v0.4.0 observed; target SDK v0.4.1 mapping/ABI remains UNVERIFIED. Pinned recorder/web baseline retained.
- Missing external guard evidence is reported; doctor returns nonzero on failure. No live installation or control changes.

- [本轮 Docker/uv 隔离回归](docs/VALIDATION_20261202.md)

## PR baselines

- PR #3 targets main and includes the shared Docker publication history plus the native uv entry.
- PR #4 targets #3 and preserves the Docker directory rename. Both require independent review.
- Deployment instructions use the maintained branch; superseded branch history remains in both successors.

## Data collection terminology

- Native uv, Docker, docs, tests and CI share the data collection terminology.
- The Docker Compose configuration resolves to the same effective bind and permission settings after renaming.
- Live CRUZR source and installation evidence remain maintained in the CRUZR repositories.

## CRUZR field source snapshot for 0.2.0

- Teleoperation, recorder, and dashboard/replay sources are registered with their field identities.
- Full-raw data collection and full-body replay are pending candidates. The pi0.5 runtime is retired.
- Dataset and model provenance and open vendor questions are linked from the documentation index.
