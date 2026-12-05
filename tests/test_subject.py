"""The subject (2026-11-30): the topic name and a short version of the top item, written by code, with no date or
month (the owner: no "week of November 23–29, 2026" in any subject), at most render.SUBJECT_MAX_CHARS characters,
and only the lead's own number."""
import copy
import re

import pytest

from usaspending_digest import render
from usaspending_digest.text import TOPIC

from test_usaspending_digest import sample_facts

MONTHS = ("January February March April May June July August September October November December "
          "Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec").split()


def no_date(s: str) -> bool:
    return not re.search(r"\b(?:%s)\b|\b(?:19|20)\d\d\b|week of" % "|".join(MONTHS), s, re.I)


def no_awards(f):
    """The subject names the largest new award (2026-12-04); these tests are of the form it falls back to when the data
    has no new award."""
    f = copy.deepcopy(f)
    for p in ("contracts", "assistance"):
        f["cur"][p]["top_awards"] = []
    return f


def hhs(f):
    """The November 2026 edition's top item (posts/usaspending/2026-11-01.md): new assistance obligations at HHS,
    up $264.8 billion from the October release."""
    f = no_awards(f)
    f["agency_names"]["075"] = "Department of Health and Human Services"
    f["prev"]["assistance"]["by_agency"]["075"] = {"net": 60.0e9}
    f["cur"]["assistance"]["by_agency"]["075"] = {"net": 324.8e9}
    for p in ("contracts", "assistance"):
        f["cur"][p]["net"] = f["prev"][p]["net"] = 1e9
        f["cur"][p]["deobligated"] = f["prev"][p]["deobligated"] = 0.0
    return f


def numbers(s):
    return re.findall(r"\d[\d,.]*\d|\d", s)


def test_sample_subject_is_topic_and_lead_with_no_date():
    f = sample_facts()
    s = render.subject(f)
    assert s.startswith(TOPIC + ": ") and no_date(s) and len(s) <= render.SUBJECT_MAX_CHARS
    assert all(n in render.lead(f) for n in numbers(s))


def test_the_subject_names_the_largest_new_award():
    f = sample_facts()
    assert render.subject(f) == "USAspending awards: $7 billion assistance award to State X"
    f["cur"]["assistance"]["top_awards"][0]["recipient"] = "MISCELLANEOUS FOREIGN AWARDEES AND OTHER VERY LONG NAMES"
    s = render.subject(f)
    assert len(s) <= render.SUBJECT_MAX_CHARS and s.endswith("…") and "$7 billion" in s and no_date(s), s


def test_the_november_edition_uses_the_short_agency_name():
    f = hhs(sample_facts())
    assert render.lead_pick(f)[3] == ("agency", "assistance", "075")
    assert render.subject(f) == "USAspending awards: HHS assistance obligations up $264.8 billion"
    assert "$264.8 billion" in render.lead(f)


def test_full_agency_name_when_it_fits():
    f = hhs(sample_facts())
    f["agency_names"]["075"] = "Peace Corps"   # not in subject_agency_short
    assert render.subject(f) == "USAspending awards: Peace Corps assistance up $264.8 billion"
    f["agency_names"]["075"] = "Denali Commission"
    assert render.subject(f) == "USAspending awards: Denali Commission assistance up $264.8 billion"
    f["agency_names"]["075"] = "Corps"
    assert render.subject(f) == "USAspending awards: Corps assistance obligations up $264.8 billion"


def test_unlisted_long_agency_is_cut_at_a_word_and_keeps_the_number():
    f = hhs(sample_facts())
    f["agency_names"]["075"] = "Corporation for National and Community Service"
    s = render.subject(f)
    assert len(s) <= render.SUBJECT_MAX_CHARS and s.endswith("… assistance up $264.8 billion"), s
    assert s.split("…")[0].split()[-1].lower() not in render._DANGLING


@pytest.mark.parametrize("comparable", [False, True])
def test_no_lead_is_the_topic_and_no_date(comparable):
    f = no_awards(sample_facts())
    f["comparable"] = comparable
    if comparable:   # nothing moved $1 billion
        f["prev"] = copy.deepcopy(f["cur"])
    assert render.lead_pick(f) is None
    s = render.subject(f)
    assert s == f"{TOPIC}: new award data is out" and no_date(s)


def test_every_short_name_subject_fits():
    f = hhs(sample_facts())
    for name in render.TEXT["subject_agency_short"]:
        f["agency_names"]["075"] = name
        s = render.subject(f)
        assert len(s) <= render.SUBJECT_MAX_CHARS and no_date(s) and "…" not in s and s.endswith("$264.8 billion"), s
