from collections import Counter

from src.video_pipeline.categories import (
    CATEGORIES,
    PDF_TAGS,
    VIDEO_THEMES,
    canonical_category,
    category_prompt_parts,
    compose_article_prompt,
)
from src.video_pipeline.preparation import ARTICLE, write_articles
from src.video_pipeline.kinetic_prism_daily import display_category, stage_items


GUIDE = r"D:\think grade\strict prompt rules .md"


def test_every_final_category_has_a_strict_prompt_and_visual_theme():
    library = open(GUIDE, encoding="utf-8").read()
    _, prompts = category_prompt_parts(library)
    assert set(prompts) == set(CATEGORIES)
    assert set(PDF_TAGS) == set(CATEGORIES)
    assert set(VIDEO_THEMES) == set(CATEGORIES)
    assert len(set(VIDEO_THEMES.values())) == len(CATEGORIES)
    assert {canonical_category(category) for category in CATEGORIES} == set(CATEGORIES)


def test_category_aliases_resolve_only_to_the_canonical_list():
    cases = [
        ("Polity & Governance", "Delimitation Bill introduced", "IE", "National Affairs"),
        ("Economy", "RBI announces a new liquidity facility", "PIB", "Banking and Finance"),
        ("International Relations", "India re-elected to an international council", "PIB", "International Affairs"),
        ("Environment & Ecology", "IMD reports a strong El Nino event", "PIB", "Science and Technology"),
        ("Government Schemes", "Government launches a new citizen portal", "PIB", "Apps and Portals"),
        ("Awards and Reports", "MoSPI releases a new production index", "PIB", "Reports and Indices"),
        ("Appointments", "Sanjeeb Panda appointed Odisha DGP", "ODISHA", "Odisha Supplement"),
    ]
    for source_label, headline, group, expected in cases:
        result = canonical_category(source_label, headline, group)
        assert result == expected
        assert result in CATEGORIES


def test_shared_prompt_composition_uses_only_matching_source_and_category_text():
    library = open(GUIDE, encoding="utf-8").read()
    universal, prompts = category_prompt_parts(library)
    source_rules, section_prompt = prompts["Sports Affairs"]
    composed = compose_article_prompt(library, "Sports Affairs", ARTICLE)
    assert universal in composed
    assert source_rules in composed
    assert section_prompt in composed
    assert "tournament finals and results" in composed
    assert "RBI" not in section_prompt
    assert ARTICLE in composed


def test_article_generation_is_batched_by_one_category_at_a_time(tmp_path):
    library = open(GUIDE, encoding="utf-8").read()

    class FakeFlow:
        directory = tmp_path

        def __init__(self):
            self.calls = []

        def ask_seek(self, stage, prompt, data, **kwargs):
            manifest = data["manifest"]
            self.calls.append((stage, prompt, manifest))
            assert 1 <= len(manifest) <= 5
            categories = {row["category"] for row in manifest}
            assert categories == {data["category"]}
            return {
                "items": [{"id": row["id"], "headline": row["headline"], "bluf": "A supported BLUF.",
                           "pointers": ["A supported exam pointer."], "details": ["Supported detail."],
                           "background": [], "static": []} for row in manifest],
                "skipped": [],
            }

    rows = [{"id": f"sports-{index}", "headline": f"Tournament result {index}",
             "category": "Sports Affairs", "group": "PIB"} for index in range(6)]
    rows += [{"id": "bank-1", "headline": "RBI policy decision", "category": "Banking and Finance", "group": "PIB"}]
    flow = FakeFlow()
    result = write_articles(flow, "prepare_digest_national", rows, library, "2026-12-03", "")

    assert [len(call[2]) for call in flow.calls] == [1, 5, 1]
    assert len({row["category"] for row in result}) == 2
    assert all("Sports Affairs" in call[1] or "Banking and Finance" in call[1] for call in flow.calls)
    assert Counter(row["category"] for row in result) == {"Sports Affairs": 6, "Banking and Finance": 1}


def test_mcq_visual_theme_uses_saved_category_not_headline_guess():
    item = {"question_id": "q-1", "category": "Banking and Finance", "headline": "A climate-related headline",
            "answer_en": "RBI", "question_en": "Who announced the facility?", "options": dict(zip("ABCD", "WXYZ")),
            "correct_option": "A"}
    bullets = {"q-1": {"bullets": [{"text": "RBI announced the facility.", "group": "today"}]}}
    assert display_category(item) == "Banking and Finance"
    staged = stage_items([item], bullets)[0]
    assert staged["category"] == "Banking and Finance"
    assert staged["visualTheme"] == "capital_orbit"
    assert staged["visualAccent"] == "#34D399"


def test_article_prompt_mentions_json_for_deepseek_json_object_mode():
    library = open(GUIDE, encoding="utf-8").read()
    composed = compose_article_prompt(library, "National Affairs", ARTICLE)
    assert "json" in composed.casefold()


def test_write_articles_retries_only_omitted_ids_in_a_batch(tmp_path):
    library = open(GUIDE, encoding="utf-8").read()

    class PartialFlow:
        directory = tmp_path

        def __init__(self):
            self.manifests = []

        def ask_seek(self, stage, prompt, data, **kwargs):
            manifest = data["manifest"]
            self.manifests.append(([row["id"] for row in manifest], data.get("retry_attempt", 0)))
            returned = manifest[:1] if len(manifest) > 1 else manifest
            return {
                "items": [{"id": row["id"], "headline": row["headline"], "bluf": "A supported BLUF.",
                           "pointers": ["A supported exam pointer."], "details": ["Supported detail."],
                           "background": [], "static": []} for row in returned],
            }

    rows = [
        {"id": "PIB-1", "headline": "National bill approved", "category": "National Affairs", "group": "PIB"},
        {"id": "PIB-2", "headline": "Ministry launches portal", "category": "National Affairs", "group": "PIB"},
    ]
    flow = PartialFlow()
    written = write_articles(flow, "prepare_digest_national", rows, library, "2026-12-05", "")
    assert [row["source"]["id"] for row in written] == ["PIB-1", "PIB-2"]
    assert flow.manifests == [(["PIB-1", "PIB-2"], 0), (["PIB-2"], 1)]
