# Run with `uv run just <recipe>` (just is a dev dependency) or a system `just`.

default: check

# Install the project and dev tools
setup:
    uv sync

# Lint and format check, as CI runs them
lint:
    uv run ruff check .
    uv run ruff format --check .

# Format and fix lint in place
fmt:
    uv run ruff format .
    uv run ruff check --fix .

test *args:
    uv run pytest {{args}}

# Lint + tests. Run before every commit; CI runs exactly this.
check: lint test

# Native uv entry. No robot Start is issued by this wrapper.
data-collection *args:
    uv run sojourner-data-collection {{args}}

# Verify the source-only station snapshot without connecting to hardware.
check-field-sources:
    uv run python tools/check_field_sources.py
