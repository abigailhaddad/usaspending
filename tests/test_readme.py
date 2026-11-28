"""README.md stays short enough not to go out of date: no model ids, no dollar amounts, no numbers outside links
and code, and it links the Hugging Face dataset and the website. Every relative link points at a file that exists."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
ALLOWED_NUMBERS = set()


def _prose(md):
    md = re.sub(r"```.*?```", " ", md, flags=re.S)       # code blocks
    md = re.sub(r"`[^`]*`", " ", md)                     # inline code
    return re.sub(r"\[[^\]]*\]\([^)]*\)", " ", md)          # links, text and target


def test_readme_has_no_model_id_dollars_or_numbers():
    assert "claude-" not in README.lower()
    assert not re.search(r"\$\s?\d", README)
    assert set(re.findall(r"\d[\d,.]*", _prose(README))) <= ALLOWED_NUMBERS


def test_readme_links_the_data_and_the_website():
    assert "https://huggingface.co/datasets/abigailhaddad/usaspending-bulk-awards" in README
    assert "https://data-stories.abigailhaddad.com/usaspending/" in README


def test_readme_relative_links_exist():
    for target in re.findall(r"\]\(([^)#]+)\)", README):
        if not re.match(r"[a-z]+:", target):
            assert (ROOT / target).exists(), target
