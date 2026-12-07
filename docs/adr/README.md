# Architecture Decision Records

Write an ADR after a decision that is hard to reverse or that sets a convention: a
data format, a process boundary, a transport, a dependency the rest of the code
builds on. Link it from the PR.

Copy [0000-template.md](0000-template.md) to `NNNN-short-title.md` with the next
number. Do not rewrite an accepted decision; write a new ADR that supersedes it.

- [0001-portable-data-collection-boundary.md](0001-portable-data-collection-boundary.md): external robot/SDK boundary and host bind mounts (proposed).

- [0002-native-uv-data-collection.md](0002-native-uv-data-collection.md): native uv alongside Docker, shared recorder adapter (proposed).

- [0003-data-collection-terminology.md](0003-data-collection-terminology.md)
