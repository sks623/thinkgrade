from collections import Counter

from src.video_pipeline.kinetic_prism_daily import (
    THUMBNAIL_TEMPLATE,
    display_category,
    audio_mix_filter,
    condense_thumbnail_hook,
    major_music_events,
    music_gain_expression,
    select_thumbnail_questions,
    stage_items,
)
from src.video_pipeline.kinetic_prism_pilot import TEMPLATE, kinetic_engine
from src.video_pipeline.youtube import episode_metadata


def test_broad_chapter_never_forces_every_story_to_international():
    chapter = "Chapter 1: National and International Affairs"
    samples = {
        "Shah Defends Delimitation Bill": "National Affairs",
        "2026 El Nino Event Strongest on Record: IMD": "Science and Technology",
        "ICMR-NITAR Develops DNA-based PCR Test": "Science and Technology",
        "B. L. Verma Resigns from Union Council of Ministers": "Appointments and Resignations",
        "India Chairs Kimberley Process Plenary 2026": "Summits and Conferences",
        "India Re-Elected to ITU Council for 2027-2030": "International Affairs",
        "Raksha Mantri Addresses DRDO Directors Conference": "Defence Affairs",
        "PSBs Earn About Rs 8 Lakh Crore Net Profit": "Banking and Finance",
        "SAMAVESH Integrates Scheme Portals on Common Gateway": "Apps and Portals",
        "MoSPI Releases First Overall Index of Services Production": "Reports and Indices",
        "World AIDS Day 2026 Observed with Theme": "Important Days",
    }
    actual = {headline: display_category({"category": chapter, "headline": headline})
              for headline in samples}
    assert actual == samples
    assert Counter(actual.values())["International Affairs"] == 1


def test_source_specific_category_wins_for_odisha_supplement():
    item = {"category": "SPECIAL SUPPLEMENT: Odisha State Affairs",
            "headline": "Sanjeeb Panda Appointed Odisha DGP In-Charge"}
    assert display_category(item) == "Odisha Supplement"


def test_staging_preserves_mcq_and_explanation_for_twenty_items():
    items = [{"question_id": f"q-{i}", "answer_en": f"answer {i}",
              "category": "Chapter 1: National and International Affairs",
              "headline": f"headline {i}", "question_en": f"question {i}",
              "options": {letter: f"{letter}{i}" for letter in "ABCD"},
              "correct_option": "ABCD"[i % 4]}
             for i in range(20)]
    bullets = {item["question_id"]: {"bullets": [{"text": f"verified fact {i}", "group": "news"}]}
               for i, item in enumerate(items)}
    staged = stage_items(items, bullets)
    assert len(staged) == 20
    assert staged[7]["question"] == "question 7"
    assert staged[7]["options"] == ["A7", "B7", "C7", "D7"]
    assert staged[7]["explanationPoints"] == ["verified fact 7"]
    assert staged[7]["visualTheme"] == "civic_axis"


def test_renderer_uses_deterministic_category_motion_profiles():
    source = kinetic_engine(TEMPLATE)
    assert "function motionTransform(cat,p,index=0)" in source
    assert "function drawFrame(c,x,y,w,h,cat,time)" in source
    assert "sculptures.odisha" in source and "sculptures.appointments" in source
    assert "resolveCategory" in source


def test_all_18_canonical_categories_route_to_exact_kimi_template_categories():
    import json
    import subprocess
    from src.video_pipeline.categories import CATEGORIES

    source = kinetic_engine(TEMPLATE)
    # Extract CATEGORIES, CANONICAL_CATEGORY_OVERRIDES, and resolveCategory from the template
    start = source.index("const CATEGORIES = [")
    end = source.index("const DEFAULT_MCQS = [")
    snippet = source[start:end]
    script = (
        snippet
        + "\nconst cats = "
        + json.dumps(list(CATEGORIES))
        + ";\nconst out = {};\nfor (const name of cats) { const r = resolveCategory(name); out[name] = {id: r.id, name: r.name, pill: r.pill}; }\n"
        + "console.log(JSON.stringify(out));\n"
    )
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    mapping = json.loads(res.stdout)
    expected_ids = {
        "National Affairs": "national",
        "Economy": "economy",
        "Banking and Finance": "economy",
        "International Affairs": "international",
        "Science and Technology": "science",
        "Sports Affairs": "sports",
        "Defence Affairs": "defence",
        "Awards and Honours": "awards",
        "Reports and Indices": "reports",
        "Obituaries": "obituaries",
        "Summits and Conferences": "summits",
        "Books and Authors": "books",
        "Important Days": "days",
        "Government Schemes": "schemes",
        "Apps and Portals": "schemes",
        "Appointments and Resignations": "appointments",
        "Persons and Places in News": "persons",
        "Odisha Supplement": "odisha",
    }
    assert set(mapping) == set(CATEGORIES)
    for cat, exp_id in expected_ids.items():
        assert mapping[cat]["id"] == exp_id, f"{cat} routed to {mapping[cat]} instead of {exp_id}"
    assert mapping["Banking and Finance"]["pill"] == "BANKING & FINANCE"
    assert mapping["Economy"]["pill"] == "ECONOMY"
    assert mapping["Apps and Portals"]["pill"] == "APPS & PORTALS"
    assert mapping["Government Schemes"]["pill"] == "GOVERNMENT SCHEMES"


def test_music_gain_ramps_to_logo_and_pulses_at_saved_scene_frames():
    timeline = {"fps": 30, "frames": 830, "scenes": [
        {"kind": "intro", "start": 0, "length": 300},
        {"kind": "question", "item": "q1", "start": 300, "length": 90},
        {"kind": "wait", "item": "q1", "start": 390, "length": 150},
        {"kind": "reveal", "item": "q1", "start": 540, "length": 70},
        {"kind": "explanation", "item": "q1", "start": 610, "length": 80},
        {"kind": "explanation", "item": "q1", "start": 690, "length": 80},
        {"kind": "glide", "item": "q1", "start": 770, "length": 60},
    ]}
    expression, metadata = music_gain_expression(timeline)
    assert metadata["intro_start_gain"] == 0.48
    assert metadata["logo_crescendo_peak"] == 0.68
    assert metadata["background_gain"] == 0.4
    assert metadata["intro_cut_seconds"] == 10
    assert metadata["intro_logo_crescendo_start_seconds"] == 7
    assert [row["frame"] for row in metadata["transition_events"]] == [300, 390, 540, 610, 770]
    assert "min(0.78," in expression
    assert "0.6800" in expression and "0.4000" in expression


def test_audio_mix_preserves_48khz_stereo_music():
    timeline = {"fps": 30, "frames": 900, "scenes": [
        {"kind": "intro", "start": 0, "length": 300},
        {"kind": "question", "item": "q1", "start": 300, "length": 90},
    ]}
    graph, metadata = audio_mix_filter(timeline)
    assert "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[voice][voice_sc]" in graph
    assert "[bed][voice_sc]sidechaincompress" in graph
    assert "[voice][ducked]amix" in graph
    assert metadata["output_audio"] == "48 kHz stereo AAC"


def test_youtube_metadata_uses_dynamic_date_odia_title_and_tags():
    manifest = {
        "edition": "2026-12-04",
        "covered": "2026-12-03",
        "published_url": "https://swayamprep.in/digest/2026-12-04",
    }
    timeline = {
        "fps": 30,
        "items": [{"question_id": f"q{i}", "category": "Banking and Finance"} for i in range(20)],
        "scenes": [
            {"kind": "intro", "start": 0, "length": 300},
            {"kind": "question", "item": 0, "start": 300, "length": 150},
            {"kind": "question", "item": 1, "start": 600, "length": 150},
        ],
    }
    marker, snippet = episode_metadata(timeline, manifest)
    assert marker == "SwayamPrep edition ID: 2026-12-04"
    assert snippet["title"] == "Current Affairs Today IN ODIA | 4 December 2026 | Daily Current Affairs in odia"
    assert "currentaffairs in odia" in snippet["description"]
    assert "synthetic voice" not in snippet["description"].lower()
    assert marker in snippet["description"].splitlines()
    assert "00:10 Question 1" in snippet["description"]
    assert "00:20 Question 2" in snippet["description"]
    assert "currentaffairs in odia" in snippet["tags"]
    assert "4 December 2026 Current Affairs" in snippet["tags"]
    assert len(",".join(snippet["tags"])) <= 480
    yt_quoted = sum(len(t) + (2 if " " in t else 0) for t in snippet["tags"]) + len(snippet["tags"]) - 1
    assert yt_quoted <= 480


def test_thumbnail_hook_and_three_question_selection():
    assert THUMBNAIL_TEMPLATE.is_file()
    long_stem = (
        "Consider the following statements regarding the Reserve Bank of India's "
        "new collateral-free Liquidity Adjustment Facility instrument 1. It sits 25 bps below repo."
    )
    hook = condense_thumbnail_hook(long_stem, "Banking and Finance")
    assert hook.endswith("?")
    assert len(hook) <= 86
    assert "1." not in hook
    sample_items = [
        {"question_id": "q1", "category": "Important Days", "headline": "Day", "question_en": "Q1 stem?", "options": {"A": "a", "B": "b", "C": "c", "D": "d"}, "correct_option": "A"},
        {"question_id": "q2", "category": "Important Days", "headline": "Day 2", "question_en": "Q2 stem?", "options": {"A": "a", "B": "b", "C": "c", "D": "d"}, "correct_option": "B"},
        {"question_id": "q3", "category": "Banking and Finance", "headline": "RBI Repo", "question_en": "Q3 stem?", "options": {"A": "a", "B": "b", "C": "c", "D": "d"}, "correct_option": "C"},
        {"question_id": "q4", "category": "Odisha Supplement", "headline": "Odisha News", "question_en": "Q4 stem?", "options": {"A": "a", "B": "b", "C": "c", "D": "d"}, "correct_option": "D"},
    ]
    picked = select_thumbnail_questions(sample_items, count=3)
    assert len(picked) == 3
    assert [row["category"] for row in picked] == ["Important Days", "Banking and Finance", "Odisha Supplement"]


def test_validate_inputs_accepts_both_44100hz_and_48000hz_ambient_beds(tmp_path):
    import wave
    import pytest
    from src.video_pipeline.content import Blocked
    from src.video_pipeline.kinetic_prism_daily import _validate_inputs

    voice = tmp_path / "voice.wav"
    with wave.open(str(voice), "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00" * 24000)
    timeline = {"fps": 30, "frames": 30, "items": [{"question_id": "q1"}]}

    for rate in (44100, 48000):
        music = tmp_path / f"bed_{rate}.wav"
        with wave.open(str(music), "wb") as wav:
            wav.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            wav.writeframes(b"\x00\x00\x00\x00" * (rate * 30))
        _validate_inputs(timeline, timeline["items"], voice, music)

    bad_music = tmp_path / "bed_bad.wav"
    with wave.open(str(bad_music), "wb") as wav:
        wav.setparams((2, 2, 22050, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00\x00\x00" * (22050 * 30))
    with pytest.raises(Blocked, match="44.1 or 48 kHz"):
        _validate_inputs(timeline, timeline["items"], voice, bad_music)


def test_modal_renderer_shards_and_hardware_webgl_guard():
    import pytest
    from src.video_pipeline.modal_renderer import assert_hardware_webgl, compute_shards, title_intro_time

    shards = compute_shards(66429, 8)
    assert len(shards) == 8
    assert shards[0][0] == 0
    assert shards[-1][1] == 66429
    assert all(shards[i][1] == shards[i + 1][0] for i in range(len(shards) - 1))
    assert sum(e - s for s, e in shards) == 66429

    small = compute_shards(5000, 8)
    assert len(small) == 3

    assert_hardware_webgl("ANGLE (NVIDIA, Vulkan 1.3.277 Device (NVIDIA L4))")
    with pytest.raises(RuntimeError, match="software renderer"):
        assert_hardware_webgl("Google SwiftShader")
    with pytest.raises(RuntimeError, match="software renderer"):
        assert_hardware_webgl("ANGLE (Vulkan 1.3 lavapipe)")

    assert title_intro_time([{"start": 0, "length": 100, "intro_index": 0}], 0)[0] == "intro"


def test_kinetic_prism_daily_modal_backend_delegates_to_modal_renderer(monkeypatch, tmp_path):
    import json
    import wave
    from src.video_pipeline import kinetic_prism_daily, modal_renderer

    monkeypatch.setattr(kinetic_prism_daily, "ROOT", tmp_path)
    (tmp_path / "swayamprep_kimi_k3_1_pro_16cat_3d_mcq_studio.html").write_text(
        '<script>function getSlice(time) {}\nwindow.addEventListener("load", ()=>{});/*masterCanvas renderFrame*/</script>',
        encoding="utf-8",
    )
    (tmp_path / "SCREENSHOT.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "intro code.html").write_text(
        '<script>function renderCompositeFrame(t){}\nwindow.onload = function () {};/*masterCanvas*/</script>',
        encoding="utf-8",
    )
    (tmp_path / "outputs" / "2026-12-05" / "editorial-preparation").mkdir(parents=True)
    (tmp_path / "outputs" / "2026-12-05" / "corridor-pilot").mkdir(parents=True)
    inp = tmp_path / "outputs" / "2026-12-05" / "corridor-pilot"
    src = tmp_path / "outputs" / "2026-12-05" / "editorial-preparation"
    out = tmp_path / "outputs" / "2026-12-05" / "kinetic-prism-review"
    (inp / "three-r128.min.js").write_text("// three", encoding="utf-8")
    (inp / "captions.vtt").write_text("WEBVTT\n", encoding="utf-8")
    (inp / "answer_key.md").write_text("# Answers\n", encoding="utf-8")
    timeline = {
        "edition": "2026-12-05",
        "fps": 30,
        "frames": 30,
        "items": [{"question_id": "q1", "category": "National Affairs", "headline": "H", "question_en": "Q?",
                   "options": {"A": "a", "B": "b", "C": "c", "D": "d"}, "correct_option": "A", "answer_en": "a"}],
        "scenes": [{"kind": "intro", "start": 0, "length": 15}, {"kind": "question", "item": 0, "start": 15, "length": 15}],
    }
    (inp / "timeline.json").write_text(json.dumps(timeline), encoding="utf-8")
    (src / "teaching_bullets.json").write_text(
        json.dumps({"q1": {"bullets": [{"text": "Point 1", "group": "today"}]}}), encoding="utf-8"
    )
    with wave.open(str(inp / "voice.wav"), "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00" * 24000)
    music = inp / "obsidian_ambient_bed_30s.wav"
    with wave.open(str(music), "wb") as wav:
        wav.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00\x00\x00" * (48000 * 30))

    monkeypatch.setattr(kinetic_prism_daily, "TEMPLATE", tmp_path / "swayamprep_kimi_k3_1_pro_16cat_3d_mcq_studio.html")
    monkeypatch.setattr(kinetic_prism_daily, "THUMBNAIL_TEMPLATE", tmp_path / "SCREENSHOT.html")
    monkeypatch.setattr(kinetic_prism_daily, "intro_engine", lambda: "// intro")
    monkeypatch.setattr(kinetic_prism_daily, "kinetic_engine", lambda _path: "// kinetic")

    called = {}

    def fake_render_via_modal(**kwargs):
        called.update(kwargs)
        kwargs["result_mp4"].write_bytes(b"mp4")
        return kwargs["result_mp4"], 12.5

    monkeypatch.setattr(modal_renderer, "render_via_modal", fake_render_via_modal)
    video = kinetic_prism_daily.run("2026-12-05", input_dir=inp, output_dir=out, music_path=music, backend="modal")
    assert video == out / "swayamprep_1mcq_kinetic_prism_2026-12-05.mp4"
    assert called["run_key"].startswith("2026-12-05-1-30-")
    assert "[voice][ducked]amix" in called["audio_filter"]


def test_modal_renderer_imports_without_fitz_or_pipeline_deps(monkeypatch):
    import importlib
    import sys
    import src.video_pipeline.modal_renderer as modal_renderer

    for mod in ("fitz", "src.video_pipeline.content", "src.video_pipeline.providers"):
        monkeypatch.setitem(sys.modules, mod, None)
    reloaded = importlib.reload(modal_renderer)
    try:
        assert reloaded.DEFAULT_SHARDS == 8
        assert reloaded.compute_shards(16719, reloaded.DEFAULT_SHARDS) == [
            (0, 2090), (2090, 4180), (4180, 6270), (6270, 8360),
            (8360, 10450), (10450, 12540), (12540, 14630), (14630, 16719),
        ]
    finally:
        monkeypatch.undo()
        importlib.reload(modal_renderer)


def test_modal_renderer_probe_frame_count_strips_trailing_comma(monkeypatch, tmp_path):
    from src.video_pipeline import modal_renderer

    monkeypatch.setattr(modal_renderer.subprocess, "check_output", lambda *a, **k: "4180,\n")
    assert modal_renderer._probe_frame_count(tmp_path / "chunk_000.mp4") == 4180
