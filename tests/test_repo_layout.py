"""Checks that keep the agent setup working: doc links resolve and skills load."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / ".agents" / "skills"
SKIP = {".git", ".venv", ".pytest_cache", ".ruff_cache", "node_modules", "reference"}
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)


def markdown_files():
    for path in ROOT.rglob("*.md"):
        if not SKIP.intersection(path.relative_to(ROOT).parts):
            yield path


def test_relative_links_in_docs_resolve():
    broken = []
    for path in markdown_files():
        text = FENCE.sub("", path.read_text(encoding="utf-8"))
        for target in LINK.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            if not (path.parent / target.split("#")[0]).exists():
                broken.append(f"{path.relative_to(ROOT)} -> {target}")
    assert not broken, "broken links:\n" + "\n".join(broken)


def frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.relative_to(ROOT)}: no frontmatter"
    block = text.split("---\n", 2)[1]
    pairs = (line.split(":", 1) for line in block.splitlines() if ":" in line)
    return {key.strip(): value.strip() for key, value in pairs}


@pytest.mark.skipif(not SKILLS.is_dir(), reason="this repository has no skills")
def test_skills_are_folders_agents_can_load():
    stray = [p.name for p in SKILLS.iterdir() if p.is_file()]
    assert not stray, f"a skill is a folder with SKILL.md, not a file: {stray}"
    for folder in SKILLS.iterdir():
        meta = frontmatter(folder / "SKILL.md")
        assert meta.get("name") == folder.name, f"{folder.name}: `name` must match the folder"
        assert meta.get("description"), f"{folder.name}: `description` is required"


@pytest.mark.skipif(not SKILLS.is_dir(), reason="this repository has no skills")
def test_claude_code_reads_the_same_skills():
    link = ROOT / ".claude" / "skills"
    assert link.is_symlink(), ".claude/skills must link to ../.agents/skills"
    assert link.resolve() == SKILLS.resolve()
