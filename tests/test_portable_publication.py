"""Publication checks use only local source, synthetic receipts and image bytes."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "deploy" / "portable_data_collection"
DOCS = ROOT / "docs" / "portable_data_collection"


def test_original_png_and_relative_readme_link():
    lock = json.loads((MODULE / "external-inputs.lock.json").read_text())
    png = DOCS / "assets" / "boot-to-data-collection.png"
    assert hashlib.sha256(png.read_bytes()).hexdigest() == lock["png_sha256"]
    assert png.stat().st_size == lock["png_bytes"]
    assert (
        "(docs/portable_data_collection/assets/boot-to-data-collection.png)"
        in (ROOT / "README.md").read_text()
    )


def test_linux_mount_receipt_retains_runtime_evidence():
    receipt = json.loads((DOCS / "mount-validation.json").read_text())
    assert receipt["passed"]
    assert receipt["compose_sha256"] == (
        "64618aa6289a38073cc3e272a21b57edcfc7a3a8552dc6bd12a1a95b638ecad6"
    )
    assert receipt["rows_after_recreate"] == receipt["rows_after_down"] == 2
    assert receipt["host_sqlite_direct_open"]


def test_renamed_compose_config_matches_published_validation():
    receipt = json.loads((DOCS / "compose-config-validation.json").read_text())
    historical = json.loads((DOCS / "mount-validation.json").read_text())
    assert receipt["equivalent_after_renames"]
    assert (
        receipt["compose_sha256"]
        == hashlib.sha256((MODULE / "compose.yaml").read_bytes()).hexdigest()
    )
    assert (
        receipt["env_example_sha256"]
        == hashlib.sha256((MODULE / ".env.example").read_bytes()).hexdigest()
    )
    assert receipt["bind_read_only"] == historical["bind_read_only"]
    assert receipt["root_read_only"] == historical["root_read_only"]


def test_source_only_delivery_has_no_runtime_artifacts_or_real_env():
    forbidden_suffixes = {".so", ".db3", ".mcap", ".tar", ".gz", ".pt", ".pth", ".pem"}
    for path in MODULE.rglob("*"):
        if path.is_file():
            assert path.suffix not in forbidden_suffixes, path
            assert path.name not in {".env", "IMAGE.env", "id_ed25519", "known_hosts"}
