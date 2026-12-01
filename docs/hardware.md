# Hardware

Fill in the access section for this repository. Keep the rules.

## Access

- Workstation: `<host>`, reached from `<machine>` with `<command>`. Never copy, print
  or move SSH keys.
- Long runs (deploys, soak tests, recordings) go in `tmux` on the workstation, so
  they survive a dropped connection.
- Logs: `<where to read them>`.
- Robot: `<model, network, and how to put it in a safe state>`.

## Rules

- Ask a human before anything that sends commands to a real robot, and before
  changing a safety limit (position, velocity, acceleration, force, timeouts).
- CI and `just check` never connect to a robot or a workstation.
- Every hardware boundary (robot, cameras, model server, clock) has a fake with the
  same interface. Tests drive the real control path against the fakes; only the
  thin adapter to the device is left for hardware testing.
- A run on real hardware records what it commanded and why, so a failure can be
  reviewed afterwards.

## Porting existing code

When reproducing behavior from code you do not own, freeze a copy under
`reference/`, record each file's sha256 in a manifest, and add a
`just reference-verify` recipe. Equivalence tests then compare against a copy that
cannot drift.
