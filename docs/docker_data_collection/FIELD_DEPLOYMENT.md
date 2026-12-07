# Docker host and CRUZR station integration

Use `deploy/docker_data_collection/` for Compose and the host-side `data-collection` command. The `DATA_COLLECTION_*` names in the examples correspond to this branch. Local `.env` and `IMAGE.env` remain on the host.

The images, verified base runtime, native libraries, installed site credentials, and dataset directory are external. Keep the data mount writable and the configuration, native host state, and SSH mounts read only. Use the approved image digest and a dedicated SSH identity with host-key verification.

The [station source snapshot](../../real_robot/README.md) contains the camera and CC UDoke overrides, motion RouDi template, chrony configuration, and [offline SDK restore instructions](../../real_robot/deploy/vendor_sdk/RESTORE_RECORD.md). These station-level files require their own review and deployment authorization. Compose uses existing host state and does not install these overlays.

Run `uv run just check`, `uv run just check-field-sources`, and `docker compose config` with the example settings before packaging. See the [configuration receipt](compose-config-validation.json) and [historical isolated mount test](TEST_RECEIPT.md). Use no robot or production host in tests.
