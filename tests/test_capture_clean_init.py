"""A source-only checkout must include the example files consumed by init."""

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_capture_shell_init_from_clean_copy(tmp_path):
    source = ROOT / "deploy/portable_capture"
    shutil.copy2(source / "capture", tmp_path / "capture")
    shutil.copytree(source / "config.example", tmp_path / "config.example")
    result = subprocess.run(
        ["bash", str(tmp_path / "capture"), "init"], capture_output=True, text=True, check=True
    )
    assert "No service started" in result.stdout
    assert (tmp_path / "config/host.json").is_file()
    assert (tmp_path / "config/dds.xml").is_file()
    assert (tmp_path / ".env").is_file()
    assert (tmp_path / "data/episodes").is_dir()
