"""Reads text.yaml, where every word a reader sees lives. Code fills the {placeholders}; {space} is a leading space
(a yaml folded line can't start with one)."""
from __future__ import annotations

from pathlib import Path

import yaml

YAML = yaml.safe_load((Path(__file__).parent / "text.yaml").read_text(encoding="utf-8"))
TOPIC = YAML["topic"]
REPO = YAML["repo_url"]
TEXT = YAML["text"]


def t(key: str, **kw) -> str:
    return TEXT[key].format(space=" ", **kw)


def count(key: str, n: int) -> str:
    one, many = TEXT[key]
    return one if n == 1 else many
