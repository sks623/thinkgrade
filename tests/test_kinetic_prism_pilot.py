from src.video_pipeline.kinetic_prism_pilot import (
    OLD, SUMMARIES, TEMPLATE, kinetic_engine, load_pilot, stage_items,
)
from src.video_pipeline.content import normalize
from src.video_pipeline.v3 import THINK_CUES, story


def test_kinetic_template_is_adapted_for_full_timeline_and_canvas_only_render():
    adapter = kinetic_engine(TEMPLATE)
    assert 'window.addEventListener("load",' not in adapter
    assert "initThree()" in adapter
    assert "state.timer = 5" in adapter
    assert "if (typeof ctx.reset === 'function') ctx.reset()" in adapter
    assert "slice.syncedNoteIndex" in adapter
    assert "window.videoDraw" in adapter
    assert "resolveCategory" in adapter


def test_pinned_five_questions_use_one_english_stem_and_one_short_odia_gist():
    items, original_scripts, bullets = load_pilot()
    scripts = {key: value.copy() for key, value in original_scripts.items()}
    for key, summary in SUMMARIES.items():
        assert len(summary) <= 100
        assert all(cue not in summary for cue in THINK_CUES)
        scripts[key]["paraphrase"] = summary
    beats = story(items, scripts, bullets)
    assert not any(row["role"] == "teaser" for row in beats)
    for index, item in enumerate(items):
        assert normalize(item["answer_en"]) not in normalize(SUMMARIES[item["question_id"]])
        row = [beat for beat in beats if beat.get("item") == index]
        assert [beat["role"] for beat in row].count("question") == 1
        assert [beat["role"] for beat in row].count("paraphrase") == 1
        assert [beat["role"] for beat in row].count("think") == 1
        assert next(beat for beat in row if beat["role"] == "question")["speech_text"] == item["question_en"]
        assert next(beat for beat in row if beat["role"] == "paraphrase")["speech_text"] == SUMMARIES[item["question_id"]]
        assert next(beat for beat in row if beat["role"] == "think")["speech_text"] == THINK_CUES[index % len(THINK_CUES)]


def test_prism_payload_keeps_all_approved_options_and_explanation_bullets():
    items, _, bullets = load_pilot()
    payload = stage_items(items, bullets)
    assert len(payload) == 5
    for source, rendered in zip(items, payload):
        assert rendered["options"] == [source["options"][letter] for letter in "ABCD"]
        assert rendered["options"][rendered["correctIndex"]] == source["answer_en"]
        assert rendered["explanationPoints"] == [row["text"] for row in bullets[source["question_id"]]["bullets"]]
    assert any("Important Days" in source["category"] for source in items)
    assert OLD.is_dir()
