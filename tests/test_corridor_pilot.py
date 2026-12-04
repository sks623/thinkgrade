import pytest

from src.video_pipeline.content import Blocked
from src.video_pipeline.corridor_pilot import (CORRIDOR, HERE, INTRO, PictureTiming,
                                               answer_supported_by_news, choose_items, engine,
                                               parse_object, selected_items, validate_pilot_content)


def test_template_animation_engines_export_without_starting_the_studio():
    for path, corridor in ((INTRO, False), (CORRIDOR, True)):
        adapter = engine(path, corridor=corridor)
        assert "window.onload = " not in adapter
        assert "window.videoInit" in adapter
        assert "window.videoDraw" in adapter
        marker = "if (timelineSlice)" if corridor else "renderCompositeFrame(clamp(t,0,1))"
        assert marker in adapter


def test_explanation_is_a_separate_full_width_red_focus_section():
    adapter = engine(CORRIDOR, corridor=True)
    assert "morph = 1;" in adapter
    assert "const qAlpha = clamp(arriveP * 3.2, 0, 1) * (1 - morph) * exitAlpha;" in adapter
    assert "const mainW = stageW * 0.72;" in adapter
    assert "rgba(255, 66, 92, 0.92)" in adapter
    assert "ctx.shadowBlur = 14 + pulse * 18;" in adapter
    assert "const sAlpha = 0;" in adapter


def test_deepseek_object_runs_behind_all_mcq_and_explanation_phases():
    bridge = (HERE / "renderer" / "corridor_bridge.js").read_text(encoding="utf-8")
    assert "['arrive','timer','reveal','briefing'].includes(phase)" in bridge
    assert "emissiveIntensity:.58" in bridge
    assert "window.videoDraw" in bridge


def test_revised_export_reuses_the_saved_five_question_order():
    quiz = [{"question_id": key, "headline": str(n), "category": "", "correct_option": "ABCD"[n % 4]}
            for n, key in enumerate("abcde")]
    assert [row["question_id"] for row in selected_items(quiz, 5, "edcba")] == list("edcba")
    with pytest.raises(Blocked, match="no longer matches"):
        selected_items(quiz, 5, ["a", "b", "c", "d", "missing"])


def test_full_episode_accepts_twenty_distinct_balanced_questions():
    rows, scripts, bullets = [], {}, {}
    for index in range(20):
        key = f"q{index:02d}"
        letter = "ABCD"[index // 5]
        answer = f"Fact {index}"
        fact = f"The current report confirms {answer} for this edition."
        rows.append({"question_id": key, "category": "Chapter 1: National Affairs",
                     "headline": f"Current report {index}", "question_en": f"Question {index}?",
                     "answer_en": answer,
                     "options": {"A": answer if letter == "A" else f"A {index}",
                                 "B": answer if letter == "B" else f"B {index}",
                                 "C": answer if letter == "C" else f"C {index}",
                                 "D": answer if letter == "D" else f"D {index}"},
                     "correct_option": letter, "explanation_en": fact,
                     "evidence": [fact], "facts": {"p1": fact}})
        bullets[key] = {"theme": "institution", "bullets": [{"fact_id": "p1", "text": fact}]}
        scripts[key] = {"question_id": key, "brief": "ଆସନ୍ତୁ ଖବରଟି ଶୁଣିବା।",
                        "paraphrase": "ଏହି ଖବରଟିର ଅର୍ଥ ବୁଝିବା।",
                        "teaching": [{"id": "line1", "speech": f"ଏହି ଖବରରେ {index} ନମ୍ବର ତଥ୍ୟ ରହିଛି।"}]}
    validate_pilot_content(rows, rows, scripts, bullets)


def test_twenty_question_limit_is_the_episode_cap():
    assert "range(1,21)" in (HERE / "corridor_pilot.py").read_text(encoding="utf-8")


def test_current_news_support_can_be_in_verified_headline_or_pointer():
    facts = {"p1": "Researchers at the National Institute of Technology-Rourkela (NIT-R) developed a process."}
    assert answer_supported_by_news("NIT-Rourkela", "NIT-Rourkela Develops a New Process", facts)
    assert not answer_supported_by_news("ISRO", "NIT-Rourkela Develops a New Process", facts)


def test_audio_boundaries_drive_the_corridor():
    rows = [
        ("intro", None, 0, 90, {}), ("intro", None, 90, 90, {}),
        ("teaser", 0, 180, 60, {}), ("question", 0, 240, 180, {}),
        ("paraphrase", 0, 420, 150, {}), ("wait", 0, 570, 150, {}),
        ("reveal", 0, 720, 55, {"reveal_at":728}), ("explanation", 0, 775, 70, {"bullet_at":777}),
        ("explanation", 0, 845, 85, {"bullet_at":848}), ("outro", None, 930, 60, {}),
    ]
    t = PictureTiming({"frames":990,"scenes":[{"kind":kind,"item":idx,"start":start,"length":length,
                     **extra} for kind,idx,start,length,extra in rows]}, 1)
    assert t.at(0) == ("intro",0)
    assert t.at(179) == ("intro",1)
    assert t.at(569)[1]["phase"] == "arrive"
    assert t.at(570)[1]["phase"] == t.at(719)[1]["phase"] == "timer"
    assert t.at(720)[1]["phase"] == "arrive"
    assert t.at(728)[1]["phase"] == "reveal"
    assert t.at(776)[1]["active"] == -1
    assert t.at(777)[1]["active"] == 0
    assert t.at(848)[1]["active"] == 1


def test_pilot_picks_varied_topics_and_keeps_the_published_answer_letters():
    items = [{"headline": hl, "category": "", "correct_option": letter}
             for hl, letter in [("Inflation falls","B"),("Banking policy","B"),("Satellite launch","D"),
                                ("Climate accord","C"),("Bilateral treaty","A"),("Science award","B")]]
    assert choose_items(items,4) == [items[i] for i in (0,2,4,3)]


def test_object_can_omit_last_semicolon_without_executing_code():
    part = 'scene.add({"type":"box","at":[0,0,0],"scale":[1,1,1],"rotate":[0,0,0],"tone":"silver","motion":"still"})'
    assert len(parse_object(";\n".join([part]*4))) == 4
