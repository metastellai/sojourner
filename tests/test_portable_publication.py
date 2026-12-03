"""Publication checks use only local source, synthetic receipts and image bytes."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "deploy" / "portable_capture"
DOCS = ROOT / "docs" / "portable_capture"


def test_original_png_and_relative_readme_link():
    lock = json.loads((MODULE / "external-inputs.lock.json").read_text())
    png = DOCS / "assets" / "boot-to-capture.png"
    assert hashlib.sha256(png.read_bytes()).hexdigest() == lock["png_sha256"]
    assert png.stat().st_size == lock["png_bytes"]
    assert "(docs/portable_capture/assets/boot-to-capture.png)" in (ROOT / "README.md").read_text()


def test_linux_receipt_matches_actual_published_compose_and_example():
    receipt = json.loads((DOCS / "mount-validation.json").read_text())
    assert receipt["passed"]
    assert (
        receipt["compose_sha256"]
        == hashlib.sha256((MODULE / "compose.yaml").read_bytes()).hexdigest()
    )
    assert (
        receipt["env_example_sha256"]
        == hashlib.sha256((MODULE / ".env.example").read_bytes()).hexdigest()
    )
    assert receipt["bind_read_only"] == {
        "/data": False,
        "/config": True,
        "/host-native": True,
        "/run/ssh": True,
    }
    assert receipt["rows_after_recreate"] == receipt["rows_after_down"] == 2
    assert receipt["host_sqlite_direct_open"]


def test_source_only_delivery_has_no_runtime_artifacts_or_real_env():
    forbidden_suffixes = {".so", ".db3", ".mcap", ".tar", ".gz", ".pt", ".pth", ".pem"}
    for path in MODULE.rglob("*"):
        if path.is_file():
            assert path.suffix not in forbidden_suffixes, path
            assert path.name not in {".env", "IMAGE.env", "id_ed25519", "known_hosts"}
