# Portable data collection publication

Scope: publish the user-approved existing container packaging as source, new-host examples,
documentation and the original final workflow PNG. Do not distribute private SDK/model/runtime
artifacts, credentials, device observations, site logs or acquisition data.

The existing runtime contract remains manual Start followed by B-controlled data-collection. Robot boards,
factory self-check, robot_app and host Pico input remain external. The data bind is RW; config,
SSH and native-input binds are RO. Host UID/GID and paths are explicit; container recreation must
retain directly readable host files. No experimental SDK/Mink default is added.

Acceptance: existing repository checks plus mocked source checks, byte-identical PNG, and isolated
Linux verification that consumes the published Compose and path example. Publishing uses Hugh53,
a normal branch push and PR; independent review is required before merge. After push, compare the
GitHub commit/tree and downloaded PNG blob with local bytes.

Not qualified: a new full production image built from this public commit, real-target hardware,
SDK v0.4.1 ABI or automated official factory self-check status. See the
[receipt](../docs/portable_data_collection/TEST_RECEIPT.md).
