from __future__ import annotations

from difflib import SequenceMatcher
from functools import cached_property
import io
import math
import os
from pathlib import Path
import re
import subprocess
import wave

from .content import Blocked, normalize

FPS = 30
RATE = 24000
SAMPLES_PER_FRAME = RATE // FPS


def read_wav(data: bytes) -> bytes:
    try:
        with wave.open(io.BytesIO(data), "rb") as source:
            if (source.getframerate(), source.getnchannels(), source.getsampwidth()) != (RATE, 1, 2):
                raise Blocked("Unexpected TTS audio format")
            count = source.getnframes()
            pcm = source.readframes(count)
            if len(pcm) != count * 2 or not pcm:
                raise Blocked("Incomplete TTS audio")
            return pcm
    except (wave.Error, EOFError):
        raise Blocked("Invalid TTS WAV") from None


def write_wav(path: Path, data: bytes) -> None:
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(data)


class Synchronizer:
    @cached_property
    def english(self):
        from faster_whisper import WhisperModel

        return WhisperModel("base.en", device="cpu", compute_type="int8", cpu_threads=2)

    @cached_property
    def odia(self):
        from huggingface_hub import hf_hub_download
        from sherpa_onnx import OfflineRecognizer

        model = "parismitaglobalsolutions/indicconformer-sherpa-onnx"
        revision = "46e904e"
        model_path = os.getenv("VIDEO_ODIA_ONNX") or hf_hub_download(model, "or/model.int8.onnx", revision=revision)
        tokens = os.getenv("VIDEO_ODIA_TOKENS") or hf_hub_download(model, "tokens.txt", revision=revision)
        return OfflineRecognizer.from_nemo_ctc(model=model_path, tokens=tokens, num_threads=2)

    def transcribe(self, pcm: bytes, lang: str) -> list[dict]:
        import numpy as np

        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        if not audio.size or np.max(np.abs(audio)) < 0.01:
            raise Blocked("Empty or inaudible narration")
        resampled = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1",
             "-i", "pipe:0", "-f", "f32le", "-ar", "16000", "pipe:1"],
            input=pcm, capture_output=True, check=True, timeout=30).stdout
        samples = np.frombuffer(resampled, dtype="<f4")
        if lang == "en":
            segments, _ = self.english.transcribe(samples, language="en", beam_size=3,
                                                  word_timestamps=True, condition_on_previous_text=False)
            return [{"text": w.word.strip(), "start": w.start, "end": w.end}
                    for s in segments for w in s.words or []]
        words = []
        for start, end in odia_windows(pcm):
            stream = self.odia.create_stream()
            stream.accept_waveform(16000, samples[round(start * 16000):round(end * 16000)])
            self.odia.decode_stream(stream)
            result = stream.result
            words.extend(dict(w, start=w["start"] + start, end=w["end"] + start) for w in
                         ctc_words(list(result.tokens), list(result.timestamps), end - start))
        return words


def odia_windows(pcm: bytes) -> list[tuple[float, float]]:
    duration = len(pcm) / (2 * RATE)
    if duration <= 35:
        return [(0, duration)]
    detected = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "s16le", "-ar", str(RATE), "-ac", "1",
         "-i", "pipe:0", "-af", "silencedetect=noise=-36dB:d=0.15", "-f", "null", "-"],
        input=pcm, capture_output=True, check=True, timeout=60).stderr.decode(errors="replace")
    starts = re.findall(r"silence_start: ([\d.]+)", detected)
    ends = re.findall(r"silence_end: ([\d.]+)", detected)
    midpoints = [(float(a) + float(b)) / 2 for a, b in zip(starts, ends)]
    cursor, output = 0, []
    while duration - cursor > 35:
        choices = [t for t in midpoints if cursor + 9 < t <= cursor + 35]
        if not choices:
            raise Blocked("Long Odia clip has no safe pause for the alignment model")
        boundary = choices[-1]
        output.append((cursor, boundary))
        cursor = boundary
    output.append((cursor, duration))
    return output


def ctc_words(tokens: list[str], times: list[float], duration: float) -> list[dict]:
    if len(tokens) != len(times):
        raise Blocked("Odia recognizer did not return token timings")
    words, current = [], None
    for i, (token, start) in enumerate(zip(tokens, times)):
        for part in re.split(r"([\s\u2581]+)", token):
            if not part:
                continue
            if re.fullmatch(r"[\s\u2581]+", part):
                if current:
                    words.append(current)
                current = None
                continue
            end = min(duration, start + 0.08, times[i + 1] if i + 1 < len(times) else duration)
            if current:
                current["text"] += part
                current["end"] = end
            else:
                current = {"text": part, "start": start, "end": end}
    if current:
        words.append(current)
    return words


def split_verified(pcm: bytes, texts: list[str], heard: list[dict]) -> list[tuple[bytes, list[dict]]]:
    """Use observed words to split packs; never invent missing timestamps."""
    script = [[x for x in re.sub(r"<(?:short pause|long pause|breath)>", " ", text).split()
               if normalize(x)] for text in texts]
    expected = [word for item in script for word in item]
    heard = [word for word in heard if normalize(word["text"])]
    total_samples = len(pcm) // 2
    duration = total_samples / RATE
    if (not expected or not heard or any(not math.isfinite(w["start"]) or not math.isfinite(w["end"])
            or not 0 <= w["start"] < w["end"] <= duration + 0.02 for w in heard)
            or any(a["start"] > b["start"] for a, b in zip(heard, heard[1:]))):
        raise Blocked("Missing or invalid word timings")
    pairs = SequenceMatcher(None, list(map(normalize, expected)),
                            [normalize(w["text"]) for w in heard], autojunk=False)
    matched = {a + i: b + i for a, b, n in pairs.get_matching_blocks() for i in range(n)}
    if (len(matched) < 0.95 * max(len(expected), len(heard)) or
            any(i not in matched and (re.search(r"\d", word) or
                re.fullmatch(r"[A-Z]{2,}", word.strip(".,!?"))) for i, word in enumerate(expected))):
        raise Blocked("Narration does not match the approved script closely enough")
    out, cursor = [], 0
    # Pad only inside the quiet zone to avoid clipping spoken onsets/ends.
    for words in script:
        last = cursor + len(words) - 1
        if cursor not in matched or last not in matched:
            raise Blocked("No verified speech boundary")
        first_time = heard[matched[cursor]]["start"]
        last_time = min(duration, heard[matched[last]]["end"])
        if (cursor and cursor - 1 not in matched or
                last + 1 < len(expected) and last + 1 not in matched):
            raise Blocked("Unverified word next to a speech boundary")
        prev_end = heard[matched[cursor - 1]]["end"] if cursor else 0
        next_start = heard[matched[last + 1]]["start"] if last + 1 < len(expected) else duration
        if ((cursor and first_time - prev_end < 0.20) or
                (last + 1 < len(expected) and next_start - last_time < 0.20)):
            raise Blocked("Synthesized paragraphs have no safe split")
        start = max(0, first_time - 0.08, (first_time + prev_end) / 2 if cursor else 0)
        end = min(duration, last_time + 0.14, (last_time + next_start) / 2 if last + 1 < len(expected) else duration)
        if len(texts) == 1:
            start, end = 0, duration
        start_sample, end_sample = round(start * RATE), round(end * RATE)
        origin = start_sample / RATE
        timed = [{ "text": expected[i], "start": max(0, heard[matched[i]]["start"] - origin),
                   "end": min(end_sample / RATE, heard[matched[i]]["end"]) - origin}
                 for i in range(cursor, last + 1) if i in matched]
        out.append((pcm[start_sample * 2:end_sample * 2], timed))
        cursor = last + 1
    return out


def vtt_time(value: float) -> str:
    ms = round(value * 1000)
    return f"{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d}.{ms%1000:03d}"


def make_captions(words: list[dict]) -> str:
    from html import escape

    cues, group = ["WEBVTT", ""], []
    for word in words:
        if group and (word["segment"] != group[-1]["segment"] or len(group) >= 7 or
                      word["start"] - group[0]["start"] > 3):
            cues += [f"{vtt_time(group[0]['start'])} --> {vtt_time(group[-1]['end'])}",
                     escape(" ".join(p["text"] for p in group), quote=False), ""]
            group = []
        group.append(word)
    if group:
        cues += [f"{vtt_time(group[0]['start'])} --> {vtt_time(group[-1]['end'])}",
                 escape(" ".join(p["text"] for p in group), quote=False), ""]
    return "\n".join(cues)
