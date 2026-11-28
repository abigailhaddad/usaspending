"""Every word a reader sees from usaspending_digest/ lives in usaspending_digest/text.yaml: none of it is typed into
the code too, and every text key is used. The topic name (the Buttondown tag) appears in the yaml only.

Single-word values (product names such as "contract", "up", " and ") are skipped in the code check: they are also
identifiers in the code."""
import re
from pathlib import Path

from usaspending_digest.text import TEXT, YAML

ROOT = Path(__file__).resolve().parents[1]
CODE = {p: p.read_text(encoding="utf-8") for p in (ROOT / "usaspending_digest").rglob("*.py")}


def _values(v):
    if isinstance(v, dict):
        for x in v.values():
            yield from _values(x)
    elif isinstance(v, list):
        for x in v:
            yield from _values(x)
    else:
        yield v


def test_no_text_typed_into_code():
    for v in [*_values(TEXT), YAML["topic"], YAML["repo_url"]]:
        if " " not in v.strip():
            continue
        for line in v.splitlines():
            head = line.strip()[:40]
            if not head:
                continue
            for p, text in CODE.items():
                assert head not in text, f"{p.name} repeats text.yaml: {head!r}"


def test_every_text_key_is_used():
    code = "\n".join(CODE.values())
    for k in TEXT:
        assert re.search(rf"""(?:\bt|count)\(["']{k}["']|TEXT\[["']{k}["']\]""", code), k
