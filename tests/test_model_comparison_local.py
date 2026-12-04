import codecs
import json

import pytest

from src.video_pipeline.content import Blocked
from src.video_pipeline import model_comparison as compare


def test_gaps_are_not_classified_as_rejections():
    saved = [{"headline": "Project clears environmental review", "page_no": "2, 9",
              "score": 9, "decision": "ALLOWED"}]
    peer = [{"headline": "Project clears environmental review", "page_no": 9,
             "score": 4, "decision": "REJECTED"},
            {"headline": "Budget approved", "page_no": 6, "score": 6, "decision": "ALLOWED"}]
    both, missing = list(compare.compare_filters(saved, peer))
    assert both["agreement"] == "DIFFERENT_DECISION"
    assert missing["gemini_decision"] == "NOT_RETURNED"
    assert missing["sol_decision"] == "ALLOWED"


def test_date_on_masthead_does_not_require_extracted_spaces():
    assert compare.matches_masthead("ThURSDAY,NoVEMBER19,2026", "2026-11-19")
    assert not compare.matches_masthead("ThURSDAY,NoVEMBER18,2026", "2026-11-19")
    assert compare.matches_masthead("01 November, 2026", "2026-11-01")


def test_router_reads_final_metering_and_does_not_resubmit(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-for-unit-test")

    class Response:
        ok = True
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return None
        def iter_lines(self, **kwargs):
            events = [{"choices": [{"delta": {"content": '{"items":'}, "index": 0}]},
                      {"choices": [{"delta": {"content": '[]}'}, "finish_reason": "stop"}]},
                      {"id": "sample", "usage": {"cost": 0, "prompt_tokens": 3, "completion_tokens": 2}, "choices": []}]
            yield b": heartbeat"
            yield b""
            for event in events:
                yield ("data: " + json.dumps(event)).encode()
                yield b""
            yield b"data: [DONE]"
            yield b""

    calls = []
    def post(url, **kwargs):
        calls.append(kwargs)
        assert kwargs["json"]["stream"]
        assert kwargs["json"]["model"] == compare.MODELS["sol"]
        return Response()

    monkeypatch.setattr(compare.requests, "post", post)
    route = compare.Router(tmp_path)
    assert route.json("quiz", "sol", "rules", {"edition": "2026-11-24"}) == {"items": []}
    assert route.json("quiz", "sol", "rules", {"edition": "2026-11-24"}) == {"items": []}
    assert len(calls) == 1
    compare.report(tmp_path, [])
    assert (tmp_path/"usage_by_call.csv").read_bytes().startswith(codecs.BOM_UTF8)
    assert ",0,OpenRouter reported," in (tmp_path/"usage_by_call.csv").read_text(encoding="utf-8-sig")


def test_direct_gemini_is_separately_routed_cached_and_metered(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-router-for-unit-test")
    calls = []

    class Google:
        def __init__(self, usage):
            self.usage = usage

        def narrate(self, prompt, payload, **options):
            calls.append((prompt, payload, options))
            self.usage.record(options["stage"], {
                "promptTokenCount": 100, "cachedContentTokenCount": 20,
                "candidatesTokenCount": 10, "thoughtsTokenCount": 5,
            })
            return {"items": [{"test": True}]}

    monkeypatch.setattr(compare, "GoogleModels", Google)

    def unexpected_router_post(*args, **kwargs):
        pytest.fail("Direct Gemini must not send a request through OpenRouter")

    monkeypatch.setattr(compare.requests, "post", unexpected_router_post)
    route = compare.Router(tmp_path, gemini_direct=True)
    for _ in range(2):
        assert route.json("quiz", "gemini", "rules", {"edition": "2026-11-24"}) == {"items": [{"test": True}]}
    assert len(calls) == 1
    assert calls[0][2] == {"stage": "quiz", "thinking": "LOW", "max_tokens": 6500}

    compare.report(tmp_path, [], gemini_direct=True)
    ledger = (tmp_path/"usage_by_call.csv").read_text(encoding="utf-8-sig")
    assert "100,15,5,20,0.000234,Google standard-rate estimate" in ledger
    assert "Sol uses OpenRouter streaming" in (tmp_path/"report.md").read_text(encoding="utf-8")


def test_indian_express_evidence_checks_pdf_spacing_and_preserves_numeric_values():
    sources = {"IE-1": {"source_id": "IE-1", "headline": "New approval | Another story", "date": "2026-11-24",
                        "url": "", "text": "Theca binet approved the flood protectionplan on Monday. "
                                       "The outlay will be 125 crore for all districts."}}
    row = {"source_id": "IE-1", "title": "New approval", "category": "National Affairs",
           "facts": ["The cabinet approved the flood protection plan on Monday.",
                     "The outlay will be 125 crore for all districts."]}
    assert len(list(compare.verified_digest_rows({"items": [row]}, sources, require_allowed_headline=True))) == 1
    wrong_number = dict(row, facts=[f.replace("125", "152") for f in row["facts"]])
    wrong_title = dict(row, title="Settlement reached")
    assert not list(compare.verified_digest_rows({"items": [wrong_number, wrong_title]}, sources,
                                                 require_allowed_headline=True))
