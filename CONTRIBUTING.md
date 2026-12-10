# Contributing and releasing

Use the human maintainer identity for author and committer. Omit AI signatures, co-author lines, and attribution trailers. Follow the [project glossary](GLOSSARY.md).

1. Update `VERSION`, the package version in `pyproject.toml`, and `CHANGELOG.md`. Use semantic versioning after checking CLI, configuration, and data contract compatibility.
2. Run `uv sync --locked`, `uv run just check`, and offline checks for affected modules. Review the staged credential scan and field source checks when the field snapshot is included.
3. Obtain independent review and required CI approval. Reviewers merge the relevant PRs into the release branch.
4. The release maintainer verifies the merged commit and release notes, then creates and pushes an annotated `v<version>` tag on that reviewed commit. Never reuse a released tag.

Dataset bytes, checkpoints, credentials, and vendor runtime packages stay in their authorized storage.
