"""Every word a reader sees from usaspending_digest/ lives in usaspending_digest/text.yaml: none of it is typed into
the code too, and every text key is used. The topic name (the Buttondown tag) and repo URL appear in the yaml only."""
from pathlib import Path

from topic_mail import checks

from usaspending_digest.text import TEXT, YAML

ROOT = Path(__file__).resolve().parents[1]
CODE = sorted((ROOT / "usaspending_digest").rglob("*.py"))


def test_no_text_typed_into_code():
    assert not checks.text_in_code_problems(TEXT, CODE)


def test_every_text_key_is_used():
    assert not checks.unused_text_keys(TEXT, CODE)


def test_topic_and_repo_only_in_yaml():
    for p in CODE:
        src = p.read_text(encoding="utf-8")
        for v in (YAML["topic"], YAML["repo_url"]):
            assert v not in src, f"{p.name} repeats text.yaml: {v!r}"
