"""Every link between the documentation's pages leads somewhere.

The pages point at each other's headings, and a heading that is reworded breaks
those links without a sound.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[2]
ON_GITHUB = "https://github.com/Gamso/petkit-local/blob/main/"
PAGES = [ROOT / name for name in (
    "README.md", "CONTRIBUTING.md", "SECURITY.md", "ARCHITECTURE.md",
    "addon/README.md", "addon/DOCS.md")] + sorted((ROOT / "docs").glob("*.md"))


def _text(page: Path) -> str:
    """The page without its code blocks, where `#` and `[]()` mean something else."""
    return re.sub(r"^ *```.*?^ *```", "", page.read_text(encoding="utf-8"), flags=re.S | re.M)


def _anchors(page: Path) -> set[str]:
    """The names GitHub gives the page's headings."""
    titles = re.findall(r"^#+ (.+)$", _text(page), flags=re.M)
    return {re.sub(r"[^\w\- ]", "", re.sub(r"\]\([^)]*\)", "", title).lower()).replace(" ", "-")
            for title in titles}


def _links(page: Path) -> list[str]:
    return re.findall(r"\]\(([^)\s]+)\)", _text(page))


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_links_lead_somewhere(page: Path):
    broken = []
    for link in _links(page):
        base, target = page.parent, link
        if link.startswith(ON_GITHUB):
            base, target = ROOT, link.removeprefix(ON_GITHUB)
        elif re.match(r"[a-z]+:", link):
            continue
        path, _, anchor = target.partition("#")
        found = (base / unquote(path)).resolve() if path else page
        if not found.exists() or (anchor and anchor not in _anchors(found)):
            broken.append(link)
    assert not broken


def test_every_page_is_listed():
    index = set(_links(ROOT / "docs" / "README.md"))
    assert {p.name for p in (ROOT / "docs").glob("*.md")} - {"README.md"} <= index
