import os

import pytest

_old_date = os.environ.get("SWAYAMPREP_EDITION_DATE")
os.environ["SWAYAMPREP_EDITION_DATE"] = "2026-12-01"
try:
    import run_production_pipeline_v2 as production
finally:
    if _old_date is None:
        os.environ.pop("SWAYAMPREP_EDITION_DATE", None)
    else:
        os.environ["SWAYAMPREP_EDITION_DATE"] = _old_date


def test_factcheck_parser_detects_national_and_odisha_entries():
    text = """## 1.1 National Story
**BLUF:** National current development.
**Background**
Claim.
CHAPTER 10
## O.1 Odisha Story
OPSC Relevance: State development.
**Static Points**
Claim.
"""
    national, odisha = production.parse_articles_for_factcheck(text)
    assert [row["headline"] for row in national] == ["National Story"]
    assert [row["headline"] for row in odisha] == ["Odisha Story"]
    assert "Claim." in national[0]["background"]


def test_factcheck_refuses_zero_parsed_articles():
    with pytest.raises(RuntimeError, match="zero articles"):
        production.run_task_a_factcheck([], [])


def test_chapter9_requires_complete_exact_date_headings_and_official_theme():
    theme = "The Constitution @77: Dr. B.R. Ambedkar's Constitutional Vision and the Future of Indian Democracy"
    source = [{"title": "Constitution Day theme", "text": f"The official theme is ‘{theme}’."}]
    valid = f"### World AIDS Day 2026 — November 30\n\n{theme}"
    production.validate_chapter9(valid, ["World AIDS Day"], source)
    with pytest.raises(RuntimeError, match="official Constitution Day theme"):
        production.validate_chapter9(valid.replace("@77", "@76"), ["World AIDS Day"], source)
    with pytest.raises(RuntimeError, match="dated heading"):
        production.validate_chapter9("### World AIDS Day 2026 — December 1", ["World AIDS Day"], [])
