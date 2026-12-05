from collections import Counter
from array import array
from decimal import Decimal
import io
import json
from types import SimpleNamespace
import wave

import pytest

from src.video_pipeline.audio import FPS, RATE, SAMPLES_PER_FRAME, write_wav
from src.video_pipeline import providers
from src.video_pipeline.usage import Usage
from src.video_pipeline.v3 import CUE, WAIT_FRAMES, audio_for, build_timeline, split_speech_batch, story
from src.video_pipeline.v3_alignment import confirm_spans
from src.video_pipeline.v3_content import balance_options, parse_scene, validate_bullets, validate_script


def quiz(n):
    options = {"A": "Alpha", "B": "Beta", "C": "Gamma", "D": "Delta"}
    return [{"question_id": str(i), "question_en": "Which probe has arrived?", "answer_en": "Alpha",
             "options": options.copy(), "correct_option": "A", "headline": "The probe arrives",
             "facts": {"p1": "The probe has reached its station."}} for i in range(n)]


@pytest.mark.parametrize("n", range(1, 21))
def test_balanced_options(n):
    original = quiz(n)
    shuffled = balance_options(original, "2026-11-19")
    assert shuffled == balance_options(original, "2026-11-19")
    counts = Counter(x["correct_option"] for x in shuffled)
    assert max(counts.values()) - min(counts[x] for x in "ABCD") <= 1
    assert all(x["options"][x["correct_option"]] == y["answer_en"] for x, y in zip(shuffled, original))
    assert all(a["correct_option"] != b["correct_option"] for a, b in zip(shuffled, shuffled[1:]))
    assert original == quiz(n)


def test_quota_errors_report_provider_wait_without_leaking_key(capsys):
    class Response:
        status_code = 429
        headers = {"Retry-After": "3600"}

        @staticmethod
        def json():
            return {"error": {"status": "RESOURCE_EXHAUSTED",
                               "message": "Quota for model exceeded; key=AIza123456789012345678901234567890"}}

    class Session:
        @staticmethod
        def request(*args, **kwargs):
            return Response()

    with pytest.raises(providers.Blocked, match="retry after 3600s") as error:
        providers.http(Session(), "flash_tts", "POST", "https://example.test")
    assert "[REDACTED]" in str(error.value)
    output = capsys.readouterr().out
    assert "RESOURCE_EXHAUSTED" in output
    assert "AIza123456789012345678901234567890" not in output


def test_tts_batch_splits_only_at_detected_silence():
    pcm = bytearray()
    for index in range(3):
        pcm.extend(array("h", [5000] * RATE).tobytes())
        if index < 2:
            pcm.extend(bytes(2 * RATE))
    pieces = split_speech_batch(bytes(pcm), 3)
    assert len(pieces) == 3
    assert b"".join(pieces) == bytes(pcm)


def test_audio_for_batches_same_style_segments(monkeypatch, tmp_path):
    import src.video_pipeline.v3 as v3

    class LocalStore:
        def restore(self, path, media=False):
            return False

        def save(self, path, media=False):
            pass

        def save_json(self, path, value):
            path.write_text(json.dumps(value), encoding="utf-8")

    class LocalAligner:
        def measure(self, pcm, beat, seconds):
            return {"spans": [], "coverage": 1, "heard_coverage": 1, "method": "odia-recognition"}

    monkeypatch.setattr(v3, "V3Synchronizer", LocalAligner)

    class Google:
        voice = "voice-test"

        def __init__(self):
            self.calls = []

        def speech(self, texts, role, *, delivery=None):
            self.calls.append((texts, role, delivery))
            pcm = array("h")
            for index in range(len(texts)):
                pcm.extend([5000] * RATE)
                if index + 1 < len(texts):
                    pcm.extend([0] * RATE)
            output = io.BytesIO()
            with wave.open(output, "wb") as audio:
                audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                audio.writeframes(pcm.tobytes())
            return output.getvalue()

    beats = [{"beat_id": f"v3-{n}", "role": "intro", "language": "or", "style": "warm",
              "speech_text": f"Odia line {n}", "visual_cue": {}} for n in range(2)]
    google = Google()
    _, performance = audio_for(tmp_path, LocalStore(), google, beats)
    assert len(google.calls) == 1
    assert google.calls[0][0] == ["Odia line 0", "Odia line 1"]
    assert performance["tts_clips_new"] == 2
    assert performance["tts_requests_new"] == 1


def test_citations_and_spoken_ids_are_locked():
    item = quiz(1)[0]
    bullet = {"theme": "probe", "bullets": [{"fact_id": "p1", "text": item["facts"]["p1"]}]}
    approved = validate_bullets(bullet, item["facts"])
    with pytest.raises(ValueError):
        validate_bullets(bullet | {"bullets": [{"fact_id": "p1", "text": "The probe has flown to India."}]}, item["facts"])
    script = {"question_id": "0", "brief": "\u0b06\u0b38\u0b28\u0b4d\u0b24\u0b41 \u0b26\u0b47\u0b16\u0b3f\u0b2c\u0b3e", "paraphrase": "\u0b15\u0b4b\u0b09\u0b1f\u0b3e \u0b2a\u0b39\u0b1e\u0b4d\u0b1a\u0b3f\u0b32\u0b3e?", "teaching": [
        {"id": "line1", "speech": "Probe station \u0b30\u0b47 \u0b2a\u0b39\u0b1e\u0b4d\u0b1a\u0b3f\u0b1b\u0b3f\u0964"}]}
    assert validate_script(script, item, approved["bullets"]) == script
    with pytest.raises(ValueError, match="introduced digits"):
        validate_script(script | {"teaching": [{"id": "line1", "speech": "Probe 2020 \u0b30\u0b47 \u0b06\u0b38\u0b3f\u0b32\u0b3e\u0964"}]}, item,
                        approved["bullets"])


def test_spoken_ordinal_digits_match_written_amendment_names():
    item = quiz(1)[0] | {
        "headline": "TRAI issues Seventeenth and Second Amendment regulations",
        "question_en": "Which amendments did TRAI issue?",
        "answer_en": "Seventeenth and Second Amendment regulations",
        "facts": {"p1": "TRAI issued the Seventeenth Amendment and Second Amendment regulations."},
    }
    bullets = validate_bullets({"theme": "institution", "bullets": [
        {"fact_id": "p1", "text": item["facts"]["p1"]}
    ]}, item["facts"])["bullets"]
    script = {
        "question_id": item["question_id"],
        "brief": "ଆସନ୍ତୁ, ଖବରଟି ଶୁଣିବା।",
        "paraphrase": "ଏହି ନିଯମଗୁଡ଼ିକ ବୁଝିବା।",
        "teaching": [{"id": "line1", "speech": "TRAI 17 ତମ ଏବଂ 2 ଯା ଦ୍ଵିତୀୟ ସଂଶୋଧନ ଜାରି କରିଛି।"}],
    }
    assert validate_script(script, item, bullets) == script


def test_model_code_is_only_a_literal_scene():
    mesh = {"type": "capsule", "at": [0, 0, 0], "scale": [1, 2, 1], "rotate": [0, 0, 0],
            "tone": "silver", "motion": "drift"}
    line = f"scene.add({json.dumps(mesh)});"
    good = "\n".join([line] * 4)
    assert parse_scene(good) == [mesh] * 4
    for bad in (good + "\nfetch('https://example.org');", good.replace("capsule", "script"),
                good.replace("[1, 2, 1]", "[1, true, 1]"), good.replace("[1, 2, 1]", "[1, 99, 1]")):
        with pytest.raises(ValueError):
            parse_scene(bad)


def test_glm_scene_call_uses_exact_model_and_zai_metering(monkeypatch, tmp_path):
    monkeypatch.setenv("VIDEO_ZAI_API_KEY", "test-token")
    measured = {"prompt_tokens": 1000, "completion_tokens": 500,
                "prompt_tokens_details": {"cached_tokens": 250}}

    def request(session, stage, method, url, **kwargs):
        assert (stage, method, url) == ("scene_glm", "POST", providers.ZAI)
        assert session.headers["Authorization"] == "Bearer test-token"
        assert kwargs["json"]["model"] == "glm-5.3"
        assert kwargs["json"]["thinking"] == {"type": "enabled"}
        assert kwargs["json"]["reasoning_effort"] == "low"
        assert not kwargs["retry"]
        return SimpleNamespace(text=json.dumps({"model": "glm-5.3", "usage": measured, "choices": [
            {"finish_reason": "stop", "message": {"content": '{"scenes":[]}'}}]}))

    monkeypatch.setattr(providers, "http", request)
    receipt = Usage(tmp_path)
    assert providers.zai_scene("scene rules", {"items": []}, model="glm-5.3", usage=receipt) == {"scenes": []}
    assert len(receipt.rows) == 1
    assert Decimal(receipt.rows[0]["standard_price_estimate_usd"]) == Decimal("0.003315")


def test_only_independently_confirmed_words_are_used():
    def span(i, a, b):
        return {"first": i, "last": i, "start": a, "end": b}

    recognized = {"spans": [span(0, .1, .4), span(1, .5, .8), span(2, .9, 1.1)]}
    forced = {"spans": [span(0, .13, .41), span(1, .78, .9), span(2, .91, 1.13), span(3, 1.15, 1.3)]}
    assert confirm_spans(recognized, forced) == [forced["spans"][0], forced["spans"][2]]


def test_five_second_mix_and_measured_reveal(tmp_path):
    item = quiz(1)[0]
    bullet = {"theme": "probe", "bullets": [{"id": "line1", "fact_id": "p1", "text": item["facts"]["p1"],
                                              "group": "Today's news"}]}
    beats = story([item], {"0": {"brief": "Brief", "paraphrase": "Paraphrase",
                                 "teaching": [{"speech": "Explainer"}]}}, {"0": bullet})
    report = {}
    for beat in beats:
        path = tmp_path / (beat["beat_id"] + ".wav")
        write_wav(path, b"\0\0" * (RATE//10) + b"\xf4\x01" * (RATE//2))
        spans = [{"first": 1, "last": 1, "start": .25, "end": .39, "text": "A"}] if beat["role"] == "reveal" else []
        report[beat["beat_id"]] = {"audio": path.name, "speech_origin": RATE//10,
                                   "spans": spans, "method": "recognition+whisperx", "pass_for_release": True}
    actual = build_timeline(tmp_path, "2026-11-19", [item], beats, report)
    quiz_kinds = [r for r in actual["scenes"] if r["item"] == 0]
    assert [s["kind"] for s in quiz_kinds] == ["question", "paraphrase", "wait", "reveal", "explanation"]
    wait, reveal, teach = quiz_kinds[-3:]
    assert wait["length"] == WAIT_FRAMES == 5*FPS
    assert wait["start"] + wait["length"] == reveal["start"] < reveal["reveal_at"]
    assert reveal["reveal_verified"] is True
    assert teach["bullet_at"] == teach["start"] + 2
    with wave.open(str(tmp_path / "voice.wav")) as sound:
        sound.setpos((wait["start"] + FPS)*SAMPLES_PER_FRAME)
        assert any(sound.readframes(RATE // 22))
        assert not any(sound.readframes(RATE // 2))


def test_unverified_reveal_keeps_preview_anchor_but_is_flagged(tmp_path):
    from src.video_pipeline.corridor_pilot import PictureTiming

    item = quiz(1)[0]
    bullet = {"theme": "probe", "bullets": [{"id": "line1", "fact_id": "p1", "text": item["facts"]["p1"],
                                                 "group": "Today's news"}]}
    beats = story([item], {"0": {"brief": "Brief", "paraphrase": "Paraphrase",
                                  "teaching": [{"speech": "Explainer"}]}}, {"0": bullet})
    next(beat for beat in beats if beat["role"] == "reveal")["answer_starts_clip"] = True
    report = {}
    for beat in beats:
        path = tmp_path / (beat["beat_id"] + ".wav")
        write_wav(path, b"\0\0" * (RATE//10) + b"\xf4\x01" * (RATE//2))
        report[beat["beat_id"]] = {"audio": path.name, "speech_origin": RATE//10,
                                   "spans": [], "method": "english-unverified", "pass_for_release": False}
    timeline = build_timeline(tmp_path, "2026-11-19", [item], beats, report)
    timing = PictureTiming(timeline, 1)
    reveal = next(row for row in timeline["scenes"] if row["kind"] == "reveal")
    assert "reveal_at" in reveal
    assert reveal["reveal_verified"] is False
    assert timing.unverified_reveal_ids == [reveal["beat_id"]]


def test_corridor_story_can_use_a_silent_thinking_window():
    item = quiz(1)[0]
    bullet = {"theme": "probe", "bullets": [{"id": "line1", "fact_id": "p1", "text": item["facts"]["p1"],
                                                "group": "Today's news"}]}
    beats = story([item], {"0": {"brief": "Brief", "paraphrase": "Paraphrase",
                                  "teaching": [{"speech": "Explainer"}]}}, {"0": bullet}, silent_think=True)
    wait = next(row for row in beats if row["role"] == "think")
    assert not any(row["role"] == "teaser" for row in beats)
    assert wait["speech_text"] == ""
    assert wait["silent_wait"] is True


def test_thinking_cue_is_once_and_varies_across_questions():
    items = quiz(5)
    scripts, approved = {}, {}
    for item in items:
        key = item["question_id"]
        approved[key] = {"theme": "probe", "bullets": [
            {"id": "line1", "fact_id": "p1", "text": item["facts"]["p1"], "group": "Today's news"}]}
        scripts[key] = {"brief": "Brief", "paraphrase": f"ପ୍ରଶ୍ନ {key} ର ଅର୍ଥ ବୁଝିବା।",
                        "teaching": [{"speech": f"ଏହା ହେଉଛି ପ୍ରଶ୍ନ {key} ର ତଥ୍ୟ।"}]}
    beats = story(items, scripts, approved)
    cues = [beat["speech_text"] for beat in beats if beat["role"] == "think"]
    assert cues[0] == CUE
    assert len(set(cues)) == len(cues) == 5
    assert not any(beat.get("silent_wait") for beat in beats if beat["role"] == "think")


def test_silent_timer_skips_tts_and_word_alignment(tmp_path):
    class LocalStore:
        def restore(self, path, media=False):
            return False

        def save(self, path, media=False):
            pass

        def save_json(self, path, value):
            path.write_text(json.dumps(value), encoding="utf-8")

    class NoSpeechAPI:
        voice = "local-only"

        def speech(self, *args, **kwargs):
            raise AssertionError("A silent countdown must not call TTS")

    beat = {"beat_id": "silent", "role": "think", "speech_text": "", "language": "or",
            "style": "silent", "silent_wait": True}
    report, performance = audio_for(tmp_path, LocalStore(), NoSpeechAPI(), [beat])
    assert report["silent"]["method"] == "silent-timer"
    assert report["silent"]["pass_for_release"] is True
    assert report["silent"]["spans"] == []
    assert performance["tts_clips_new"] == 0


def test_dynamic_intro_bridges_and_unique_twenty_think_cues(tmp_path):
    items = quiz(7)
    scripts, approved = {}, {}
    for idx, item in enumerate(items):
        key = item["question_id"]
        approved[key] = {"theme": "probe", "bullets": [
            {"id": "line1", "fact_id": "p1", "text": item["facts"]["p1"], "group": "Today's news"}]}
        scripts[key] = {
            "brief": f"ଏବେ ଆସନ୍ତୁ ପ୍ରଶ୍ନ {idx + 1} ଆଡ଼କୁ ଯିବା।",
            "paraphrase": f"ପ୍ରଶ୍ନ {key} ର ଅର୍ଥ ବୁଝିବା।",
            "teaching": [{"speech": f"ଏହା ହେଉଛି ପ୍ରଶ୍ନ {key} ର ତଥ୍ୟ।"}],
        }
    intro_lines = [(f"Intro {i}", f"ସ୍ୱାଗତ ଭାଗ {i}") for i in range(1, 8)]
    beats = story(items, scripts, approved, intro_lines=intro_lines,
                  outro_text="ଆସନ୍ତାକାଲି ପୁଣି ଭେଟିବା।", include_bridge=True)
    intros = [b for b in beats if b["role"] == "intro"]
    bridges = [b for b in beats if b["role"] == "bridge"]
    thinks = [b["speech_text"] for b in beats if b["role"] == "think"]
    outro = next(b for b in beats if b["role"] == "outro")
    assert [b["speech_text"] for b in intros] == [line for _, line in intro_lines]
    assert len(bridges) == 6
    assert bridges[0]["item"] == 0  # transitions out Q1 before Q2 arrives
    assert len(set(thinks)) == 7
    assert outro["speech_text"] == "ଆସନ୍ତାକାଲି ପୁଣି ଭେଟିବା।"

    report = {}
    for beat in beats:
        path = tmp_path / (beat["beat_id"] + ".wav")
        write_wav(path, b"\0\0" * (RATE // 10) + b"\xf4\x01" * (RATE // 2))
        report[beat["beat_id"]] = {"audio": path.name, "speech_origin": RATE // 10,
                                   "spans": [], "method": "recognition+whisperx", "pass_for_release": True}
    timeline = build_timeline(tmp_path, "2026-12-04", items, beats, report, glide_frames=36)
    glides = [row for row in timeline["scenes"] if row["kind"] == "glide"]
    assert len(glides) == 6
    assert glides[0]["beat_id"] == bridges[0]["beat_id"]


def test_script_grounded_english_alignment_recovers_option_letter_and_acronyms():
    from src.video_pipeline.v3_alignment import V3Synchronizer, expand_script_tokens

    variants, spoken, slots = expand_script_tokens(["A.", "UN."])
    assert variants == ["A", "U N"]
    assert spoken == "A U N"
    assert slots == [0, 1, 1]

    class StubAligner(V3Synchronizer):
        def transcribe(self, pcm, lang):
            return [{"text": "okay", "start": 0.1, "end": 0.3}]

        def force(self, pcm, transcript, seconds):
            assert transcript == "A U N"
            return [
                {"word": "A", "start": 0.05, "end": 0.20, "score": 0.9},
                {"word": "U", "start": 0.35, "end": 0.50, "score": 0.9},
                {"word": "N", "start": 0.52, "end": 0.68, "score": 0.9},
            ]

    res = StubAligner().measure(b"\x00\x00" * 16000, {"speech_text": "A. UN.", "language": "en", "role": "reveal"}, 1.0)
    assert res["method"] == "recognition+whisperx"
    assert res["critical_matched"] is True
    assert any(w["first"] == w["last"] == 1 for w in res["spans"])


def test_google_speech_retries_rate_limits_and_incomplete_audio(monkeypatch):
    import base64
    from src.video_pipeline import providers

    calls = []
    sleeps = []

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    def fake_http(_session, _op, _method, _url, **_kwargs):
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            raise providers.Blocked("flash_tts: HTTP 429; retry after 2s")
        if len(calls) == 2:
            return FakeResp({"steps": []})
        return FakeResp({
            "steps": [{"type": "model_output", "content": [
                {"type": "audio", "data": base64.b64encode(b"RIFFdemo").decode("ascii")},
            ]}],
        })

    monkeypatch.setenv("VIDEO_GEMINI_API_KEY", "AIzaTestKey")
    monkeypatch.setattr(providers, "http", fake_http)
    monkeypatch.setattr(providers.time, "sleep", lambda s: sleeps.append(s))

    client = providers.GoogleModels()
    assert client.speech(["Hello"], "question") == b"RIFFdemo"
    assert len(calls) == 3
    assert sleeps and sleeps[0] >= 2


def test_audio_for_waves_five_parallel_with_cooldown_and_batches_alignment_saves(monkeypatch, tmp_path):
    import src.video_pipeline.v3 as v3

    saved_json = []

    class LocalStore:
        def restore(self, path, media=False):
            return False

        def save(self, path, media=False):
            pass

        def save_json(self, path, value):
            saved_json.append(path.name)
            path.write_text(json.dumps(value), encoding="utf-8")

    class LocalAligner:
        def measure(self, pcm, beat, seconds):
            return {"spans": [], "coverage": 1, "heard_coverage": 1, "method": "odia-recognition"}

    monkeypatch.setattr(v3, "V3Synchronizer", LocalAligner)

    sleeps = []
    monkeypatch.setattr(v3.time, "sleep", lambda s: sleeps.append(s))

    class Google:
        voice = "voice-test"

        def __init__(self):
            self.calls = 0

        def speech(self, texts, role, *, delivery=None):
            self.calls += 1
            pcm = array("h")
            for index in range(len(texts)):
                pcm.extend([5000] * RATE)
                if index + 1 < len(texts):
                    pcm.extend([0] * RATE)
            output = io.BytesIO()
            with wave.open(output, "wb") as audio:
                audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                audio.writeframes(pcm.tobytes())
            return output.getvalue()

    # 7 distinct styles -> 7 batches -> 2 waves (5 + 2) -> one 8s wave cooldown
    beats = [{"beat_id": f"v3-{n:03d}", "role": "intro", "language": "or", "style": f"style-{n}",
              "speech_text": f"Odia line {n}", "visual_cue": {}} for n in range(7)]
    google = Google()
    _, performance = audio_for(tmp_path, LocalStore(), google, beats,
                               tts_parallel=5, tts_rpm=10, tts_wave_gap_seconds=8.0)
    assert google.calls == 7
    assert performance["tts_requests_new"] == 7
    assert 8.0 in sleeps
    assert saved_json.count("alignment_status.json") == 1
