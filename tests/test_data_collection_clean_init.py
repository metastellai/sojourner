"""A source-only checkout must include the example files consumed by init."""

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_data_collection_shell_init_from_clean_copy(tmp_path):
    source = ROOT / "deploy/portable_data_collection"
    shutil.copy2(source / "data-collection", tmp_path / "data-collection")
    shutil.copytree(source / "config.example", tmp_path / "config.example")
    result = subprocess.run(
        ["bash", str(tmp_path / "data-collection"), "init"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "No service started" in result.stdout
    assert (tmp_path / "config/host.json").is_file()
    assert (tmp_path / "config/dds.xml").is_file()
    assert (tmp_path / ".env").is_file()
    assert (tmp_path / "data/episodes").is_dir()
