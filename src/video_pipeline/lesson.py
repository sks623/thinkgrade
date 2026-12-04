from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import wave

from .audio import FPS, RATE, SAMPLES_PER_FRAME, make_captions, read_wav, split_verified, write_wav
from .content import Blocked, dump, load
from .prompts import INTRO, OUTRO
from .providers import log

ROOT = Path(__file__).resolve().parents[2]
RENDERER = ROOT / "src" / "video_pipeline" / "renderer"


def speech_jobs(quiz, scripts):
    yield "or", [("intro", INTRO)]
    questions, answers = [], []
    for item in quiz:
        key = item["question_id"]
        script = scripts[key]
        questions.append((key + "-question", item["question_en"]))
        answers.append((key + "-teaching", f"{script['reveal_lead_in_or']} "
                        f"{item['answer_en']}. <short pause> {script['explanation_or']}"))
    for start in range(0, len(questions), 4):
        yield "en", questions[start:start + 4]
    for start in range(0, len(answers), 2):
        yield "or", answers[start:start + 2]
    yield "or", [("outro", OUTRO)]


def speech_stage(directory, checkpoint, google, aligner, quiz, scripts, allow_unaligned=False):
    warnings = []

    def confirm_group(group, lang):
        texts = [text for _, text in group]
        key = group[0][0]
        role = key.rsplit("-", 1)[-1]
        identifier = hashlib.sha256(repr((group, role)).encode()).hexdigest()[:16]
        raw = directory / f"speech-original-{identifier}.wav"
        if not checkpoint.restore(raw, media=True):
            response = google.speech(texts, role)
            read_wav(response)
            raw.write_bytes(response)
            checkpoint.save(raw, media=True)
        pcm = read_wav(raw.read_bytes())
        try:
            aligned = split_verified(pcm, texts, aligner.transcribe(pcm, lang))
        except (Blocked, ModuleNotFoundError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            if not allow_unaligned or len(group) != 1 or not pcm:
                if not isinstance(exc, Blocked):
                    raise Blocked(f"Could not verify speech using the aligner ({type(exc).__name__})") from None
                raise
            warnings.append(key)
            log("preview_without_word_alignment", clip=key,
                reason=str(exc) if isinstance(exc, Blocked) else type(exc).__name__)
            aligned = [(pcm, [])]
        for (key, _), (samples, words) in zip(group, aligned):
            audio = directory / f"{key}.wav"
            timing = directory / f"{key}.json"
            write_wav(audio, samples)
            dump(timing, words)
            checkpoint.save(audio, media=True)
            checkpoint.save(timing)
            log("speech_aligned" if words else "speech_preview_saved", clip=key,
                words=len(words), seconds=round(len(samples) / 2 / RATE, 2))

    for lang, clips in speech_jobs(quiz, scripts):
        pending = []
        for key, text in clips:
            if not (checkpoint.restore(directory / f"{key}.wav", media=True) and
                    checkpoint.restore(directory / f"{key}.json") and load(directory / f"{key}.json")):
                pending.append((key, text))
        if not pending:
            continue
        if len(pending) > 1:
            try:
                confirm_group(pending, lang)
                continue
            except Blocked as exc:
                if "HTTP" in str(exc) or "connection" in str(exc):
                    raise
                log("speech_pack_rejected", count=len(pending), reason=str(exc))
        for key, text in pending:
            try:
                confirm_group([(key, text)], lang)
            except Blocked as exc:
                raise Blocked(f"{key}: {exc}") from None
    dump(directory / "alignment_status.json", {"preview_only": bool(warnings), "unaligned_clips": warnings})


def wait_seconds(edition, key):
    return 10 + int(hashlib.sha256(f"{edition}:{key}".encode()).hexdigest()[:8], 16) % 6


def split_display(text: str, limit: int = 275) -> list[str]:
    import textwrap

    chunks = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if chunks and len(chunks[-1]) + len(sentence) + 1 <= limit:
            chunks[-1] += " " + sentence
        else:
            chunks.extend(textwrap.wrap(sentence, width=limit, break_long_words=True))
    return chunks


def make_timeline(directory: Path, edition: str, quiz: list[dict]) -> dict:
    cursor, scenes, words = 0, [], []
    with wave.open(str(directory / "voice.wav"), "wb") as track:
        track.setparams((1, 2, RATE, 0, "NONE", "not compressed"))

        def silence(frames):
            track.writeframesraw(bytes(frames * SAMPLES_PER_FRAME * 2))

        def scene(kind, frames, **fields):
            nonlocal cursor
            if frames < 1:
                raise Blocked("A video scene has no frames")
            scenes.append(dict(kind=kind, start=cursor, length=frames, **fields))
            cursor += frames

        def clip(key):
            with wave.open(str(directory / f"{key}.wav"), "rb") as clip_file:
                pcm = clip_file.readframes(clip_file.getnframes())
            frames = math.ceil(len(pcm) / (2 * SAMPLES_PER_FRAME))
            track.writeframesraw(pcm + bytes(frames * SAMPLES_PER_FRAME * 2 - len(pcm)))
            for entry in load(directory / f"{key}.json"):
                words.append(dict(text=entry["text"], segment=key,
                                  start=round(cursor / FPS + entry["start"], 4),
                                  end=round(cursor / FPS + entry["end"], 4)))
            return frames

        scene("intro", clip("intro"))
        for number, item in enumerate(quiz, 1):
            key = item["question_id"]
            fields = {"item": number - 1}
            scene("question", clip(key + "-question"), **fields)
            seconds = wait_seconds(edition, key)
            silence(seconds * FPS)
            scene("wait", seconds * FPS, seconds=seconds, **fields)
            explanation = split_display(item["explanation_en"])
            frames = clip(key + "-teaching")
            reveal = min(2 * FPS, max(1, frames // 4))
            scene("reveal", reveal, **fields)
            rest = max(frames - reveal, 4 * FPS * len(explanation))
            if rest > frames - reveal:
                silence(rest - frames + reveal)
            for p, paragraph in enumerate(explanation):
                length = rest * (p + 1) // len(explanation) - rest * p // len(explanation)
                scene("explanation", length, text=paragraph, page=p + 1, pages=len(explanation), **fields)
        scene("outro", clip("outro"))
    timeline = {"edition": edition, "fps": FPS, "frames": cursor, "scenes": scenes,
                "words": words, "items": quiz}
    dump(directory / "timeline.json", timeline)
    dump(directory / "words.json", words)
    (directory / "captions.vtt").write_text(make_captions(words), encoding="utf-8")
    return timeline


def write_notes(directory, quiz, scripts):
    answers, narration = ["# Answer key", ""], ["# Odia narration", "", INTRO, ""]
    for i, item in enumerate(quiz, 1):
        script = scripts[item["question_id"]]
        answers += [f"## {i}. {item['question_en']}", "",
                    f"**{item['correct_option']}. {item['answer_en']}**", "",
                    item["explanation_en"], ""]
        narration += [f"## {i}. {item['question_en']}", "",
                      f"{script['reveal_lead_in_or']} {item['answer_en']}.", "",
                      script["explanation_or"], ""]
    narration += [OUTRO, ""]
    (directory / "answer_key.md").write_text("\n".join(answers), encoding="utf-8")
    (directory / "odia_script.md").write_text("\n".join(narration), encoding="utf-8")


def render(directory: Path) -> Path:
    out = directory / "lesson.mp4"
    with tempfile.TemporaryDirectory(prefix="swayamprep-render-") as scratch:
        raw = Path(scratch) / "picture.mp4"
        node = shutil.which("node")
        if node is None:
            raise Blocked("Node is required to render video")
        log("render_start")
        subprocess.run([node, "render.mjs", str(directory / "timeline.json"), str(raw),
                        str(directory / "thumbnail.jpg")], cwd=RENDERER, check=True, timeout=1200)
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(raw), "-i", str(directory / "voice.wav"),
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                        "-af", "loudnorm=I=-16:TP=-1.5:LRA=9", "-ar", "48000",
                        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)],
                       check=True, timeout=180)
    check_media(out, load(directory / "timeline.json")["frames"])
    return out


def check_media(out: Path, frames: int):
    import json

    probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                                "-of", "json", str(out)], timeout=30))
    video = next((s for s in probe["streams"] if s["codec_type"] == "video"), {})
    audio = next((s for s in probe["streams"] if s["codec_type"] == "audio"), {})
    if (video.get("codec_name") != "h264" or audio.get("codec_name") != "aac" or
            (video.get("width"), video.get("height")) != (1280, 720) or
            abs(float(video.get("duration", 0)) - frames / FPS) > 0.12 or
            abs(float(audio.get("duration", 0)) - frames / FPS) > 0.12):
        raise Blocked("Rendered media has an invalid format or A/V length")
    log("render_validated", seconds=round(frames / FPS, 2), bytes=out.stat().st_size)
