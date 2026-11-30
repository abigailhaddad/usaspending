"""Fixes from the 2026-11-30 review of the November 2026 email (posts/usaspending/2026-11-01.md), one test per
problem. The real values are from that send's facts (workflow run 46307944437)."""
import copy

from usaspending_digest import render

from test_usaspending_digest import sample_facts

TERMINATION = {"id": "28321322FA0010338", "recipient": "IT CONCEPTS, INC.", "agency": "Social Security Administration",
               "amount": -20922095.92, "action_type": "TERMINATE FOR CONVENIENCE (COMPLETE OR PARTIAL)",
               "url": "https://www.usaspending.gov/award/CONT_AWD_28321322FA0010338_2800_28321320A00040024_2800/"}


def test_largest_termination_is_vendor_first_and_says_it_deobligated():
    f = sample_facts()
    f["cur"]["contracts"]["terminations"]["largest"] = TERMINATION
    line = next(b for b in render.bullets(f) if b.startswith("**Contract terminations:**"))
    assert line.endswith(f"Largest: [IT Concepts, Inc.]({TERMINATION['url']}), the Social Security Administration, "
                         "28321322FA0010338, which deobligated $20.9 million.")
    assert "Largest: [28321322FA0010338]" not in line


def test_note_sentences_are_plain():
    f = sample_facts()
    f["cur"]["assistance"]["removed"] = {"n": 4422, "net": 476_700_000.0}
    f["cur"]["contracts"].setdefault("duplicates", {})["same_action"] = {"n_counted": 39, "net_counted": 4747.0}
    f["cur"]["assistance"].setdefault("duplicates", {})["same_action"] = {"n_counted": 1390, "net_counted": -5.6e6}
    note = render.note(f)
    assert ("4,422 assistance transactions (net $476.7 million) that were in the October files are not in this "
            "release's files.") in note
    assert ("The totals above include 39 contract rows ($4,747) and 1,390 assistance rows (-$5.6 million) that match "
            "another new row on award, modification, action date and amount.") in note
    assert "Counted, though identical" not in note and "are gone from this release's." not in note


def test_top_item_heads_only_the_biggest_change():
    f = sample_facts()
    body = render.body(f)
    top, rest = body.split("## Also in this release\n\n", 1)
    assert top == ("## Top item\n\nThe biggest change in USAspending's November award data: new assistance obligations, "
                   "up $13.0 billion from the October release.\n\n")
    assert rest.startswith("- **Contracts:**")
    assert "year-end spending" in rest.split("\n*", 1)[1]                          # the caveat is in the note
    # no top item: no heading over the opening line or the list
    g = copy.deepcopy(f)
    g["comparable"] = False
    b = render.body(g)
    assert not any(ln.startswith("#") for ln in b.splitlines()) and b.startswith("USAspending's November 2026 award")


def test_names_and_descriptions_are_in_title_case():
    cases = {"IT CONCEPTS, INC.": "IT Concepts, Inc.", "TOTE SERVICES, LLC": "Tote Services, LLC",
             "MCKESSON CORPORATION": "McKesson Corporation", "LOCKHEED MARTIN CORPORATION": "Lockheed Martin Corporation",
             "NEW YORK STATE OFFICE OF TEMPORARY & DISABILITY ASSISTANCE":
                 "New York State Office of Temporary & Disability Assistance",
             "COMBAT SHIPS AND LANDING VESSELS": "Combat Ships and Landing Vessels",
             "AIRCRAFT, FIXED WING": "Aircraft, Fixed Wing", "SGL-HCI JOINT VENTURE LLC": "SGL-HCI Joint Venture LLC",
             "SOS INTERNATIONAL LLC": "SOS International LLC", "U.S. BANK": "U.S. Bank", "4 STAR TECHNOLOGIES, INC.":
                 "4 Star Technologies, Inc.", "Already Mixed Case Inc": "Already Mixed Case Inc"}
    for raw, want in cases.items():
        assert render.title_case(raw) == want, raw
    line = render._award_line({"recipient": "MCKESSON CORPORATION", "url": "u", "amount": 1.5e9,
                               "agency": "Department of Veterans Affairs", "id": "36C24026K1012",
                               "what": "DRUGS AND BIOLOGICALS"})
    assert line == "[McKesson Corporation](u): $1.5 billion from the Department of Veterans Affairs, 36C24026K1012; " \
                   "Drugs and Biologicals"


def test_assistance_program_is_named_not_numbered():
    assert render.what_label("93.568 LOW-INCOME HOME ENERGY ASSISTANCE") == "Low-Income Home Energy Assistance"
    assert render.what_label("19.707 ASSESSED CONTRIBUTIONS FOR STATE DEPARTMENT") == \
        "Assessed Contributions for State Department"
    assert render.what_label("93.568 ") == "Assistance Listing 93.568"           # no title: say what the number is
