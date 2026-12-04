from pathlib import Path
import json
import wave

import fitz
import pytest

from src.video_pipeline.audio import RATE, SAMPLES_PER_FRAME, write_wav
from src.video_pipeline.content import Blocked, read_articles
from src.video_pipeline.teaching import (
    approved_images, assert_motion, build_story, teaching_inputs, timeline_for, validate_item, wait_length,
)
from src.video_pipeline.word_timing import align_transcript


def heard(*words):
    return [{"text": word, "start": 0.2 + i * 0.2, "end": 0.35 + i * 0.2}
            for i, word in enumerate(words)]


def test_timestamps_measure_alias_without_inventing_word_boundaries():
    result = align_transcript("H5N1 from NASA", heard("H", "Five", "N", "One", "from", "NASA"), 2)
    assert result["all_matched"] and result["critical_matched"]
    span = result["spans"][0]
    assert span["text"] == "H5N1" and span["first"] == span["last"] == 0
    assert span["start"] == pytest.approx(.2)
    assert span["end"] == pytest.approx(.95)
    wrong = align_transcript("Voyager reached a light-day", heard("Voyager", "reached", "a", "mile"), 2)
    assert not wrong["critical_matched"]
    assert all(span["text"] != "light-day" for span in wrong["spans"])


def sample():
    article = next(iter(read_articles("""## CHAPTER 1: Science
### A satellite distance milestone
**Summary:**
- Alpha probe reached the point.
**Background:** The project began in 2001.
**Static Points:** The lab is in Mumbai.
""").values()))
    quiz = {"question_id": "one", "headline": article.title, "article_id": article.article_id,
            "question_en": "Which probe reached the point?", "correct_option": "B", "answer_en": "Alpha",
            "options": {"A": "Bravo", "B": "Alpha", "C": "Charlie", "D": "Delta"},
            "pointers": {"p1": article.summary[0]}}
    item = teaching_inputs([quiz], {article.article_id: article})[0]
    raw = {"question_id": "one", "template": "distance",
           "teaser": "ଚାଲନ୍ତୁ, ଆଜିର ପ୍ରଥମ ପ୍ରଶ୍ନ ଦେଖିବା।",
           "paraphrase": "କେଉଁ probe ସେଠି ପହଞ୍ଚିଲା?", "think": "ଆପଣ କୋଉଟା ବାଛିବେ?",
           "bridge": "ଚାଲନ୍ତୁ ଆଗକୁ ଯିବା।", "teaching": [
               {"speech": "Alpha probe ସେଇ point ରେ ପହଞ୍ଚିଛି।", "facts": ["p1"], "label": "Alpha probe"},
               {"speech": "ଏଇ project 2001 ରେ ଆରମ୍ଭ ହେଇଥିଲା।", "facts": ["b1"], "label": "2001"},
               {"speech": "ଏହି lab ଟା Mumbai ରେ ଅଛି।", "facts": ["s1"], "label": "Mumbai"}]}
    return item, raw


def test_grounded_script_changes_reject_leaked_answers_and_duration():
    item, raw = sample()
    approved, reason = validate_item(raw, item, set())
    assert not reason and [b["group"] for b in approved["teaching"]] == ["Today's news", "Background", "Static GK"]
    assert not validate_item(raw | {"paraphrase": "ଠିକ୍ ଉତ୍ତର Alpha ହେଲା।"}, item, set())[0]
    overwritten = validate_item(raw | {"think": "ଥରେ 15 seconds ଭାବନ୍ତୁ।"}, item, set())[0]
    assert overwritten and "15" not in overwritten["think"]
    raw["teaching"][1]["speech"] = "ଏଇ project 2008 ରେ ଆରମ୍ଭ ହେଲା।"
    assert not validate_item(raw, item, set())[0]


def test_two_track_join_does_not_pad_speech_and_avoids_static_hold(tmp_path: Path):
    item, raw = sample()
    approved = validate_item(raw, item, set())[0]
    beats = build_story([item], {"one": approved}, None)
    assert not any("Telegram" in b["speech_text"] for b in beats)
    with pytest.raises(Blocked):
        build_story([item], {"one": approved}, "https://t.me/swayamprep")
    report = {}
    for b in beats:
        clip = tmp_path / f"{b['beat_id']}.wav"
        write_wav(clip, b"\x05\x00" * RATE * (18 if b["role"] == "teach" else 1))
        report[b["beat_id"]] = {"audio": clip.name, "spans": [], "coverage": 0, "heard_coverage": 0}
    timeline = timeline_for(tmp_path, "2026-11-19", [item], beats, report)
    wait = next(i for i, r in enumerate(timeline["scenes"]) if r["kind"] == "wait")
    scenes = timeline["scenes"]
    countdown = scenes[wait]
    assert 5 <= countdown["seconds"] == wait_length("2026-11-19", "one") <= 10
    assert scenes[wait - 1]["kind"] == "think" and scenes[wait + 1]["kind"] == "reveal"
    assert countdown["start"] + countdown["length"] == scenes[wait + 1]["start"]
    assert all(len(r["visual_changes"]) == 3 for r in scenes if r["kind"] == "explanation")
    with wave.open(str(tmp_path / "voice.wav")) as audio:
        audio.setpos(countdown["start"] * SAMPLES_PER_FRAME)
        assert not any(audio.readframes(countdown["length"] * SAMPLES_PER_FRAME))
    with pytest.raises(Blocked):
        assert_motion({"frames": 400, "scenes": [{"visual_changes": [0]}]})


def test_twenty_question_storyboard_includes_quick_revision():
    item, raw = sample()
    script = validate_item(raw, item, set())[0]
    items = [item | {"question_id": f"q-{i}"} for i in range(20)]
    beats = build_story(items, {q["question_id"]: script for q in items}, "https://t.me/swayamprep/42")
    assert sum(b["role"] == "question" for b in beats) == 20
    assert sum(b["role"] == "recall_prompt" for b in beats) == 20
    assert sum(b["role"] == "homework" for b in beats) == 1


def test_approved_image_is_attributed_and_never_used_in_teaser(tmp_path: Path):
    item, raw = sample()
    approved = validate_item(raw, item, set())[0]
    image = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 30), 0)
    image.clear_with(70)
    image.save(str(tmp_path / "asset.png"))
    manifest = tmp_path / "images.json"
    metadata = {"path": "asset.png", "attribution": "SwayamPrep original", "license": "Owned"}
    manifest.write_text(json.dumps({"one": metadata}), encoding="utf-8")
    with pytest.raises(Blocked):
        approved_images(manifest, tmp_path, [item])
    manifest.write_text(json.dumps({"one": metadata | {"approved": True}}), encoding="utf-8")
    assets = approved_images(manifest, tmp_path, [item])
    beats = build_story([item], {"one": approved}, None, assets)
    illustrations = [b for b in beats if "image" in b["visual_cue"]]
    assert len(illustrations) == 1 and illustrations[0]["role"] == "teach"
    assert (tmp_path / illustrations[0]["visual_cue"]["image"]["file"]).is_file()
