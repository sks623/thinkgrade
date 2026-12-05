import json
import os
from pathlib import Path
import wave

import fitz
import pytest

from src.video_pipeline.__main__ import (FINAL_MD, archive_final_video, get_finished, send_finished,
                                         script_stage, Store)
from src.video_pipeline.audio import RATE, SAMPLES_PER_FRAME, ctc_words, split_verified, write_wav
from src.video_pipeline.content import (Blocked, candidates, dates, dump, normalize, read_articles,
                                        validate_candidates, validate_edition)
from src.video_pipeline.lesson import make_timeline, render, wait_seconds
from src.video_pipeline.usage import Usage
from src.video_pipeline.v3_content import balance_options

DATE = "2026-11-19"
CURRENT = "On 18 November, the Odisha Cabinet approved the Nadi Mission for urban flood management."
STATIC = "Odisha has thirty districts and its capital city is Bhubaneswar."
MD = f"""# Publication
**Target Edition Date:** 19 November 2026
**Covering Developments:** 18 November 2026

## SPECIAL SUPPLEMENT: ODISHA
### **Nadi Mission approved**
**BLUF:** {CURRENT}
**Summary:**
- {CURRENT}
**Background:** The previous scheme ran for twenty years.
**Static Points:** {STATIC}
"""


def fixture_pair(tmp):
    markdown = tmp / FINAL_MD
    markdown.write_text(MD, encoding="utf-8")
    pdf = tmp / "digest.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_textbox((50, 50, 550, 660),
                            f"Edition: 19 November 2026\n{CURRENT}\n{STATIC}\n" * 4)
        doc.save(pdf)
    return pdf, markdown


def fixture_quiz(articles):
    key = next(iter(articles))
    return {"article_id": key, "event_key": "Nadi approval", "question_en":
            "Which mission did the Odisha Cabinet approve for urban flood management?",
            "options": {"A": "Nadi Mission", "B": "Pahar Mission", "C": "Jal Jyoti", "D": "Mati Suraksha"},
            "correct_option": "A", "answer_en": "Nadi Mission", "explanation_en": CURRENT,
            "evidence": [{"page": 1, "quote": CURRENT}]}


def test_current_evidence_and_exact_page(tmp_path):
    pdf, md = fixture_pair(tmp_path)
    pages = validate_edition(pdf, md, DATE)
    articles = read_articles(MD)
    raw = fixture_quiz(articles)
    accepted = candidates([raw, raw], articles, pages)
    assert len(accepted) == 1 and accepted[0]["pointers"] == {"p1": CURRENT}
    static = raw | {"evidence": [{"page": 1, "quote": STATIC}], "correct_option": "B",
                    "answer_en": "Bhubaneswar", "options": raw["options"] | {"B": "Bhubaneswar"}}
    assert not candidates([static], articles, pages)
    assert not candidates([raw | {"evidence": [{"page": 2, "quote": CURRENT}]}], articles, pages)
    with pytest.raises(Blocked):
        validate_edition(pdf, md, "2026-11-20")
    assert str(dates("2027-01-01")[1]) == "2026-12-31"


def test_plain_chapter_divider_starts_fresh_article_scope():
    text = """## Chapter 9: Important Days
### National Milk Day 2026
**BLUF:** National Milk Day 2026 released the current milk production statistics.
**Exam Pointers:** The report was released at Patna.
CHAPTER 10 — APPOINTMENTS, AWARDS & SPORTS
**BLUF:** This unheaded text must not be attached to National Milk Day.
## 10.1 IOC Asks India About Its Sporting Base
**BLUF:** The IOC asked India how it will broaden its sporting base beyond cricket.
"""
    articles = read_articles(text)
    milk = next(row for row in articles.values() if "National Milk Day" in row.title)
    ioc = next(row for row in articles.values() if "IOC Asks India" in row.title)
    assert "IOC asked India" not in " ".join(milk.current)
    assert milk.category == "Important Days"
    assert ioc.category == "Sports Affairs"
    assert ioc.lead.startswith("The IOC asked India")


def test_pdf_quote_and_digest_quote_can_be_independently_grounded():
    articles = read_articles(MD)
    key = next(iter(articles))
    source_quote = "The Odisha Cabinet approved Nadi Mission for urban flood management on 18 November."
    digest_quote = "On 18 November, the Odisha Cabinet approved the Nadi Mission for urban flood management."
    raw = fixture_quiz(articles) | {"evidence": [{"page": 1, "quote": source_quote,
                                                    "digest_quote": digest_quote}]}
    accepted, rejected = validate_candidates([raw], articles, [normalize(source_quote)])
    assert len(accepted) == 1
    assert rejected == []
    invalid = raw | {"evidence": [{"page": 1, "quote": source_quote,
                                    "digest_quote": "Odisha has thirty districts and its capital city is Bhubaneswar."}]}
    accepted, rejected = validate_candidates([invalid], articles, [normalize(source_quote)])
    assert not accepted
    assert "digest_quote" in rejected[0]["reason"]


def test_full_quiz_answer_letters_are_balanced_deterministically():
    rows = [{"question_id": f"q{i}", "correct_option": "A",
             "options": {"A": f"answer {i}", "B": f"wrong b {i}",
                         "C": f"wrong c {i}", "D": f"wrong d {i}"}}
            for i in range(20)]
    first = balance_options(rows, "2026-11-30")
    second = balance_options(rows, "2026-11-30")
    counts = {letter: sum(row["correct_option"] == letter for row in first) for letter in "ABCD"}
    assert counts == {"A": 5, "B": 5, "C": 5, "D": 5}
    assert first == second
    assert all(row["options"][row["correct_option"]] == f"answer {i}"
               for i, row in enumerate(first))


class ArchiveDrive:
    def __init__(self):
        self.files = {}
        self.json_files = {}
        self.put_calls = []

    def folder(self, parent, name):
        return f"{parent}/{name}"

    def find(self, parent, name):
        if (parent, name) in self.files:
            return {"id": self.files[(parent, name)][0], "name": name}
        if (parent, name) in self.json_files:
            return {"id": self.json_files[(parent, name)][0], "name": name}
        return None

    def permits_archive(self, proposed_bytes):
        return True

    def put(self, parent, local, name):
        self.put_calls.append(name)
        identifier = f"file-{len(self.put_calls)}"
        self.files[(parent, name)] = (identifier, local.read_bytes())
        return identifier

    def put_json(self, parent, name, value):
        existing = self.json_files.get((parent, name))
        identifier = existing[0] if existing else f"json-{len(self.json_files) + 1}"
        self.json_files[(parent, name)] = (identifier, value.copy())
        return identifier

    def json(self, identifier):
        return next(value for _, value in self.json_files.values() if _ == identifier)

    def fetch(self, identifier, destination):
        destination.write_bytes(next(value for key, value in self.files.values() if key == identifier))


def test_final_video_is_archived_separately_from_expiring_checkpoints(monkeypatch, tmp_path):
    monkeypatch.setenv("VIDEO_DRIVE_FOLDER", "drive-root")
    drive = ArchiveDrive()
    video = tmp_path / "lesson.mp4"
    video.write_bytes(b"rendered video")
    timeline = {"items": [{"id": "q1"}], "frames": 900, "fps": 30}

    first = archive_final_video(drive, "2026-12-04", "render-version", video, timeline)
    second = archive_final_video(drive, "2026-12-04", "render-version", video, timeline)

    assert first == second
    assert first["name"].startswith("swayamprep-video-")
    assert not first["name"].startswith("video-media-")
    assert drive.put_calls == [first["name"]]
    index = drive.json(drive.find("drive-root/published-videos/2026-12-04", "archive.json")["id"])
    assert index["videos"] == [first]


class FakeDrive:
    def __init__(self):
        self.items, self.payload = {}, {}

    def folder(self, parent, name):
        identity = f"{parent}/{name}"
        self.items[parent, name] = {"id": identity}
        return identity

    def find(self, parent, name):
        return self.items.get((parent, name))

    def put(self, parent, local, name=None):
        key = self.folder(parent, name or local.name)
        self.payload[key] = local.read_bytes()
        return key

    def put_json(self, parent, name, value):
        key = self.folder(parent, name)
        self.payload[key] = json.dumps(value).encode()

    def json(self, key):
        return json.loads(self.payload[key])

    def fetch(self, key, target):
        target.write_bytes(self.payload[key])


def test_ready_last_and_checksum(monkeypatch, tmp_path):
    monkeypatch.setenv("VIDEO_DRIVE_FOLDER", "root")
    pdf, md = fixture_pair(tmp_path)
    drive = FakeDrive()
    assert get_finished(drive, DATE, tmp_path) is None
    send_finished(drive, DATE, pdf, md)
    assert list(drive.payload)[-1].endswith("/ready.json")
    manifest = get_finished(drive, DATE, tmp_path)
    drive.payload[manifest["files"]["pdf"]["id"]] = b"altered"
    with pytest.raises(Blocked, match="checksum"):
        get_finished(drive, DATE, tmp_path)


def test_hydrogen_only_resends_missing_items(tmp_path):
    questions = [{"question_id": f"q{i}", "pointers": {"p1": CURRENT}} for i in range(7)]
    calls = []

    class Google:
        def narrate(self, prompt, payload):
            ids = [row["question_id"] for row in payload["items"]]
            calls.append(ids)
            result = [{"question_id": key, "reveal_lead_in_or": "\u0b09\u0b24\u0b4d\u0b24\u0b30",
                       "explanation_or": "\u0b15\u0b25\u0b3e", "covered_pointer_ids": ["p1"],
                       "unexplained_pointer_ids": []} for key in ids]
            return {"items": result[:-1] if len(calls) == 1 else result}

    assert len(script_stage(tmp_path, Store(), Google(), questions)) == 7
    assert list(map(len, calls)) == [5, 1, 2]
    assert len(script_stage(tmp_path, Store(), Google(), questions)) == 7 and len(calls) == 3


def test_alignment_rejects_fabricated_or_unsplit_audio():
    audio = bytes(RATE * 2 * 3)
    words = [{"text": word, "start": start, "end": end}
             for word, start, end in [("one", .1, .3), ("two", .31, .5),
                                      ("three", 1.2, 1.4), ("four", 1.41, 1.6)]]
    aligned = split_verified(audio, ["one two", "three four"], words)
    assert [[w["text"] for w in clip] for _, clip in aligned] == [["one", "two"], ["three", "four"]]
    with pytest.raises(Blocked):
        split_verified(audio, ["one two", "three five"], words)
    with pytest.raises(Blocked):
        split_verified(audio, ["one two", "three four"], [w | {"start": .1} for w in words])
    assert ctc_words(["\u2581one", "\u2581two"], [.1, .2], 1)[1]["text"] == "two"


def test_usage_keeps_separate_pipeline_totals(tmp_path):
    ledger = Usage(tmp_path)
    ledger.record("pdf_parse", pages=10)
    ledger.record("hydrogen", {"promptTokenCount": 1000, "candidatesTokenCount": 100,
                               "thoughtsTokenCount": 200})
    ledger.record("tts", {"total_input_tokens": 20, "total_output_tokens": 250})
    ledger.record("tts", {})
    report = json.loads(ledger.path.read_text())
    assert report["by_stage"]["pdf_parse"]["known_estimate_usd"] == "0.00225000"
    assert report["by_stage"]["hydrogen"]["known_estimate_usd"] == "0.00375000"
    assert report["by_stage"]["tts"]["output_tokens"] == 250
    assert report["by_stage"]["tts"]["missing_usage"] == 1
    assert report["actual_charge"].startswith("Not available")


def test_usage_summary_has_provider_neutral_heading(tmp_path):
    ledger = Usage(tmp_path)
    ledger.write_summary()
    assert ledger.path.with_suffix(".md").read_text(encoding="utf-8").startswith("# API usage\n")


def fake_lesson(tmp_path):
    articles = read_articles(MD)
    quiz = candidates([fixture_quiz(articles)], articles, [normalize(CURRENT)])
    key = quiz[0]["question_id"]
    for clip in ("intro", key + "-question", key + "-teaching", "outro"):
        write_wav(tmp_path / f"{clip}.wav", b"\x05\x00" * RATE)
        dump(tmp_path / f"{clip}.json", [{"text": "\u0b15\u0b25\u0b3e", "start": .1, "end": .7}])
    return make_timeline(tmp_path, DATE, quiz)


def test_countdown_is_silent_and_reveal_uses_next_frame(tmp_path):
    timeline = fake_lesson(tmp_path)
    intro, question, wait, reveal, explanation, outro = timeline["scenes"]
    assert [scene["kind"] for scene in timeline["scenes"]] == ["intro", "question", "wait", "reveal",
                                                               "explanation", "outro"]
    assert 10 <= wait["seconds"] == wait_seconds(DATE, timeline["items"][0]["question_id"]) <= 15
    assert wait["start"] + wait["length"] == reveal["start"]
    with wave.open(str(tmp_path / "voice.wav"), "rb") as track:
        track.setpos(wait["start"] * SAMPLES_PER_FRAME)
        assert track.readframes(wait["length"] * SAMPLES_PER_FRAME) == bytes(wait["length"] * SAMPLES_PER_FRAME * 2)
        assert track.readframes(2) != bytes(4)
        assert track.getnframes() == timeline["frames"] * SAMPLES_PER_FRAME
    assert not any(wait["start"] <= w["start"] * 30 < reveal["start"] for w in timeline["words"])


@pytest.mark.skipif(not os.getenv("SWAYAMPREP_TEST_VIDEO_RENDER"), reason="explicit local browser/FFmpeg smoke test")
def test_real_three_remotion_ffmpeg_render(tmp_path):
    target = os.getenv("SWAYAMPREP_RENDER_OUTPUT")
    directory = Path(target) if target else tmp_path
    directory.mkdir(parents=True, exist_ok=True)
    fake_lesson(directory)
    assert render(directory).stat().st_size > 10000
    assert (directory / "thumbnail.jpg").stat().st_size > 10000


def test_kinetic_prism_chromium_args_enable_swiftshader_and_linux_sandbox(monkeypatch):
    from src.video_pipeline import kinetic_prism_daily

    monkeypatch.setenv("VIDEO_SOFTWARE_RENDER", "1")
    monkeypatch.setattr(kinetic_prism_daily.sys, "platform", "linux")
    args = kinetic_prism_daily._chromium_args()
    assert "--use-gl=angle" in args
    assert "--use-angle=swiftshader" in args
    assert "--enable-unsafe-swiftshader" in args
    assert "--no-sandbox" in args


def test_youtube_finalize_sets_thumbnail_and_captions_while_processing(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import googleapiclient.discovery as discovery
    import googleapiclient.http as ghttp
    from src.video_pipeline.youtube import YouTube

    (tmp_path / "thumbnail.jpg").write_bytes(b"jpg")
    (tmp_path / "captions.vtt").write_text("WEBVTT\n", encoding="utf-8")

    calls = []

    class FakeApi:
        def thumbnails(self):
            return SimpleNamespace(set=lambda **kw: SimpleNamespace(
                execute=lambda **ek: calls.append(("thumb", kw["videoId"]))))

        def captions(self):
            return SimpleNamespace(
                list=lambda **kw: SimpleNamespace(execute=lambda: {"items": []}),
                insert=lambda **kw: SimpleNamespace(execute=lambda: (
                    calls.append(("caption", kw["body"]["snippet"]["videoId"])),
                    {"snippet": {"status": "serving"}},
                )[1]),
            )

    monkeypatch.setattr(discovery, "build", lambda *a, **k: FakeApi())
    monkeypatch.setattr(ghttp, "MediaFileUpload", lambda path, mimetype=None: (path, mimetype))

    yt = YouTube.__new__(YouTube)
    yt.session = SimpleNamespace(credentials=object())
    yt.persist = lambda state: calls.append(("persist", state.copy()))
    yt.status = lambda vid: {
        "status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
        "processingDetails": {"processingStatus": "processing"},
    }
    state = {"video_id": "vid123"}
    yt.finalize(state, tmp_path, schedule=False)
    assert state["thumbnail"] is True
    assert state["captions"] is True
    assert state["state"] == "private_review"
    assert ("thumb", "vid123") in calls and ("caption", "vid123") in calls

    yt.status = lambda vid: {
        "status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
        "processingDetails": {"processingStatus": "failed"},
    }
    with pytest.raises(Blocked, match="YouTube processing: failed"):
        yt.finalize({"video_id": "vid123"}, tmp_path, schedule=False)
