# Trusted release inputs and shell-free capture review

An administrator-controlled release record outside host config pins the source bundle, model,
base image and expected vendor identities. The builder and both launchers use the same record
format and checks. Host config supplies local paths and deployment settings. Legacy bundle
and config layouts remain readable where unambiguous. Local manifest hashes establish source
identity and do not establish a running board identity.

Live collection stays blocked while passive boot, guard, ABI and recorder coverage evidence
is unavailable. Capture code requests no shell, reader process on a board, CC RPC or other
control endpoint. Explicit isolated diagnostics exercise direct DDS receive without claiming
production coverage. The supervisor scans sources on admission and binds source imports at
load time. Ongoing dependency checks consume only admitted or passive evidence.
