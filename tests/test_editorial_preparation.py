from decimal import Decimal
import json

import fitz
import pytest

from src.video_pipeline import preparation as p
from src.video_pipeline.content import Blocked, read_articles
from src.video_pipeline.gmail_access import validate_ie_pdf


def test_structure_only_never_reads_page_text(tmp_path, monkeypatch):
    mock_paper = tmp_path / "issue.pdf"
    with fitz.open() as pdf:
        pdf.new_page()
        pdf.save(mock_paper)
    monkeypatch.setattr(fitz.Page, "get_text", lambda *_: pytest.fail("PDF text must not be extracted"))
    assert validate_ie_pdf(mock_paper.read_bytes(), None, structure_only=True)


def test_ie_requires_masthead_validation_and_uses_the_original_file(tmp_path):
    original = tmp_path / "issue.pdf"

    class Fake:
        def ask_google(self, stage, prompt, data, **options):
            assert options["pdf"] == original
            assert "Do not quote or transcribe" in prompt
            return {"edition_date": "2026-11-24", "city": "Kolkata", "pages_reviewed": 18,
                    "articles": [{"headline": "A new programme", "score": 8, "decision": "ALLOWED", "page_no": "2, 4"}]}

    assert p.ie_filter(Fake(), original, 18, "2026-11-24", "rules")[0]["pages"] == [2, 4]
    with pytest.raises(Blocked, match="Kolkata"):
        p.ie_filter(Fake(), original, 18, "2026-11-23", "rules")


def test_local_public_inputs_only_keep_exact_date(tmp_path):
    path = tmp_path / "pib.json"
    path.write_text(json.dumps([{"headline": "Old", "publication_date": "2026-11-22", "full_text": "old body"},
                                {"headline": "New", "publication_date": "2026-11-23", "full_text": "new body"}]))
    rows = p.source_rows(path, "2026-11-23", "PIB")
    assert [r["headline"] for r in rows] == ["New"]


def test_grounding_source_validation_and_budget_guard(tmp_path):
    citations = [{"web": {"uri": "https://vertexaisearch.cloud.google.com/link", "title": "rbi.org.in"}}]
    assert p.official_source("https://www.rbi.org.in/source", citations)
    assert not p.official_source("https://www.un.org/source", citations)
    ledger = p.Ledger(tmp_path, Decimal("0.02"))
    with pytest.raises(Blocked, match="cost limit"):
        ledger.reserve("test", "0.04")


def test_merge_retains_both_inputs_and_routes_odisha():
    rows = [{"id": "IE-1", "headline": "Mission Opens", "source": {"group": "IE"}, "odisha": False},
            {"id": "ODI-1", "headline": "Mission opens!", "source": {"group": "ODISHA"}, "odisha": True}]
    assert p.merge_exact_articles(rows) == [rows[0] | {"odisha": True, "category": "Odisha Supplement", "sources": [
        {"group": "IE"}, {"group": "ODISHA"}]}]


def test_print_booklet_has_separate_question_and_answer_pages(tmp_path):
    pytest.importorskip("reportlab")
    p.export_pdfs(tmp_path, "2026-11-24", "# Example\n\n## Chapter 1\nText\n\n- Verified figure 25%", [
        {"question_en": "Which organisation made the announcement?", "options": dict(zip("ABCD", ("Alpha", "Beta", "Gamma", "Delta"))),
         "correct_option": "B", "answer_en": "Beta", "explanation_en": "Verified in the digest."}])
    with fitz.open(tmp_path / "swayamprep_mcq_2026-11-24.pdf") as pdf:
        assert len(pdf) == 2
        assert pdf[0].get_pixmap().width > 100
    with fitz.open(tmp_path / "swayamprep_daily_digest_2026-11-24.pdf") as pdf:
        content_pages = [page.get_text() for page in pdf]
        assert any("Verified figure 25%" in text for text in content_pages[1:])
        assert any("Verified figure 25%" in text for text in content_pages)


def test_verified_observance_is_available_to_the_quiz():
    day = p.important_days("2026-11-24")
    md = p.digest_markdown("2026-11-25", "2026-11-24", [], day)
    articles = p.read_articles(md)
    article, = articles.values()
    assert article.category == "Important Days"
    assert "## SPECIAL SUPPLEMENT: Odisha State Affairs" in md
    assert any("Humanitarian Action" in line for line in article.summary)
    assert any("KSrelief" in line for line in article.summary)


def test_public_source_collection_keeps_only_exact_ist_day_one(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "ROOT", tmp_path)
    covered = "2026-11-30"
    edition = "2026-12-01"
    target = tmp_path / "downloads" / edition
    target.mkdir(parents=True)
    (target / f"pib_national_{covered}.json").write_text(json.dumps([
        {"item_id": "pib-1", "publication_date": covered, "headline": "Exact PIB",
         "full_text": "Exact-date release body"},
        {"item_id": "pib-old", "publication_date": "2026-11-29", "headline": "Old PIB",
         "full_text": "Must be dropped"},
    ]), encoding="utf-8")

    class Response:
        content = b"""<?xml version='1.0'?><rss xmlns:content='http://purl.org/rss/1.0/modules/content/'><channel>
          <item><title>Exact Odisha</title><link>https://example.test/exact</link>
            <pubDate>Mon, 30 Nov 2026 23:30:00 +0530</pubDate>
            <content:encoded><![CDATA[<p>Exact date Odisha body.</p>]]></content:encoded></item>
          <item><title>Wrong IST day</title><link>https://example.test/wrong</link>
            <pubDate>Mon, 30 Nov 2026 22:00:00 GMT</pubDate>
            <description>Must be excluded.</description></item>
        </channel></rss>"""

        @staticmethod
        def raise_for_status():
            pass

    monkeypatch.setattr(p.requests, "get", lambda *args, **kwargs: Response())
    p.collect_public_sources(edition)
    rows = json.loads((target / f"odisha_feed_{edition}.json").read_text(encoding="utf-8"))
    assert len(rows) == 1
    assert rows[0]["publication_date"] == covered
    assert rows[0]["headline"] == "Exact Odisha"
    assert rows[0]["full_text"] == "Exact date Odisha body."
    pib = json.loads((target / f"pib_national_{covered}.json").read_text(encoding="utf-8"))
    assert [row["headline"] for row in pib] == ["Exact PIB"]


def test_sse_json_handles_token_stream_boundaries():
    assert list(p.sse_json([b'event: message',b'data: {"phase":1}',b'',
                            b'data: {"phase":2}',b'',b'data: [DONE]',b''])) == [
        {"phase":1},{"phase":2}]


def test_make_quiz_validates_answer_against_current_news_fact(tmp_path):
    current = "On 30 November 2026, RBI announced a new liquidity facility."
    markdown = f"""# SwayamPrep Daily Current Affairs
**Target Edition Date:** 2026-12-01
**Covering Developments:** 2026-11-30

CHAPTER 2 — ECONOMY
## 2.1 RBI announces new liquidity facility
**BLUF:** {current}
**Exam Pointers:**
- {current}
**Background:** RBI was established in 1935.
"""
    articles = read_articles(markdown)
    article_id = next(iter(articles))
    candidate = {
        "article_id": article_id,
        "event_key": "RBI liquidity facility announcement",
        "question_en": "Which institution announced the liquidity facility on 30 November 2026?",
        "options": {"A": "RBI", "B": "SEBI", "C": "NABARD", "D": "SBI"},
        "correct_option": "A",
        "answer_en": "RBI",
        "explanation_en": current,
        "evidence": [{"page": 1, "quote": current, "digest_quote": current}],
        "answer_fact_ids": ["n1"],
        "explanation_fact_ids": ["n1"],
    }

    class FakeFlow:
        directory = tmp_path

        def ask_google(self, stage, prompt, payload, **kwargs):
            if stage == "prepare_mcq":
                return {"items": [candidate]}
            return {"accepted_ids": [f"q-{article_id}"]}

    quiz, _ = p.make_quiz(FakeFlow(), "2026-12-01", markdown, 1)
    assert len(quiz) == 1
    assert quiz[0]["answer_en"] == "RBI"
    assert quiz[0]["options"][quiz[0]["correct_option"]] == "RBI"


def test_prepare_scripts_retries_only_failed_question_with_validator_feedback(tmp_path):
    markdown = """CHAPTER 2 — ECONOMY
## 2.1 RBI announces a liquidity facility
**BLUF:** On 30 November 2026, RBI announced a new liquidity facility.
**Exam Pointers:**
- RBI announced a new liquidity facility.
**Background:** Reserve Bank of India was established in 1935.
**Static Points:** RBI headquarters is in Mumbai.
"""
    article = next(iter(read_articles(markdown).values()))
    item = {
        "question_id": "q-rbi-1",
        "article_id": article.article_id,
        "question_en": "Which institution announced the new liquidity facility?",
        "options": {"A": "RBI", "B": "SEBI", "C": "NABARD", "D": "SBI"},
        "correct_option": "A",
        "answer_en": "RBI",
        "explanation_en": "RBI announced a new liquidity facility.",
        "headline": article.title,
        "pointers": {"p1": "RBI announced a new liquidity facility."},
    }
    calls = []

    class FakeFlow:
        directory = tmp_path

        def ask_google(self, stage, prompt, payload, **kwargs):
            calls.append((stage, prompt, payload))
            if stage == "prepare_odia_script":
                packet = payload["items"][0]
                speech = ([
                    {"id": "line1", "speech": "ଏହି ସୁବିଧା 17 ଥର ଘୋଷଣା ହୋଇଛି।"},
                    {"id": "line2", "speech": "Reserve Bank of India 1935 ମସିହାରେ ଗଠିତ ହୋଇଥିଲା।"},
                    {"id": "line3", "speech": "RBI ର ମୁଖ୍ୟାଳୟ ମୁମ୍ବାଇରେ ଅବସ୍ଥିତ।"},
                ] if not payload.get("repair_feedback") else [
                    {"id": "line1", "speech": "ଏହି ସୁବିଧାର ଘୋଷଣା ଆଜିର ଖବରର ମୁଖ୍ୟ ବିଷୟ।"},
                    {"id": "line2", "speech": "Reserve Bank of India 1935 ମସିହାରେ ଗଠିତ ହୋଇଥିଲା।"},
                    {"id": "line3", "speech": "RBI ର ମୁଖ୍ୟାଳୟ ମୁମ୍ବାଇରେ ଅବସ୍ଥିତ।"},
                ])
                return {"items": [{"question_id": packet["question_id"],
                                   "brief": "ନମସ୍କାର, ଆଜିର ଖବର ଶୁଣିବା।",
                                   "paraphrase": "ଏହି ଖବରର ମୁଖ୍ୟ କଥା ବୁଝିବା।",
                                   "teaching": speech}]}
            packet = payload["items"][0]
            return {"items": [{"question_id": packet["question_id"], "theme": "economy",
                "bullets": [{"fact_id": "p1", "text": "RBI announced a new liquidity facility."},
                            {"fact_id": "b1", "text": "Reserve Bank of India was established in 1935."},
                            {"fact_id": "s1", "text": "RBI headquarters is in Mumbai."}]}]}

    p.prepare_scripts(FakeFlow(), [item], {article.article_id: article})
    script_calls = [call for call in calls if call[0] == "prepare_odia_script"]
    assert len(script_calls) == 2
    feedback = script_calls[1][2]["repair_feedback"][item["question_id"]]
    assert "introduced digits 17" in feedback
    assert "Repair only the listed question IDs" in script_calls[1][1]
