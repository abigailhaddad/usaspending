"""How this topic's email is made. Shown on data-stories.abigailhaddad.com/usaspending/#how (from
methods/usaspending.md, which `python -m usaspending_digest.methods` writes from text.yaml's `methods`); each email
ends with one line linking there. Keep it in step with releases.py, facts.py, render.py and run.py;
tests/test_usaspending_digest.py checks the committed file matches.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .text import REPO, t

SITE = "https://data-stories.abigailhaddad.com"
SLUG = "usaspending"
G = f"{REPO}/blob/main"


def footer() -> str:
    return t("footer", site=SITE, slug=SLUG, repo=REPO)


def text() -> str:
    return t("methods", code=G)


def write(root: Path) -> Path:
    p = root / "methods" / f"{SLUG}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text(), encoding="utf-8")
    return p


if __name__ == "__main__":
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
