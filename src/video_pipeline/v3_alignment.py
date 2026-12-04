"""Independently recognized English plus measured, non-interpolated forced spans."""

from functools import cached_property
import re
import subprocess

from .audio import RATE, Synchronizer
from .word_timing import align_transcript, tokens


_ACRONYMS = {
    "RBI", "ISRO", "ICAR", "NIHSAD", "HPAI", "GDP", "MEA", "PIB",
    "OPSC", "UPSC", "OSSC", "OSSSC", "DRDO", "SEBI", "NITI", "UN",
    "WHO", "IMF", "UNESCO", "NPCI", "UPI", "SC", "HC",
}


def pronounce(word):
    raw = word.strip(".,?!;:()")
    if raw in {"A", "B", "C", "D"}:
        return raw
    if raw.upper() in _ACRONYMS:
        return " ".join(raw.upper())
    if re.fullmatch(r"\d[\d,.]*%?", raw):
        from num2words import num2words

        number = raw.rstrip("%").replace(",", "")
        say = num2words(number).replace("-", " ").replace(",", "")
        return say + (" percent" if raw.endswith("%") else "")
    return word


def expand_script_tokens(expected_tokens: list[str]) -> tuple[list[str], str, list[int]]:
    """Expand ground-truth display tokens into spoken forms for forced alignment."""
    variants: list[str] = []
    for word in expected_tokens:
        try:
            variants.append(pronounce(word))
        except (ValueError, ImportError):
            variants.append(word)
    slots: list[int] = []
    for index, variant in enumerate(variants):
        slots.extend([index] * max(1, len(tokens(variant))))
    return variants, " ".join(variants), slots


def confirm_spans(recognized, forced, tolerance=.20, *, option_letter=False):
    measured = {(w["first"], w["last"]): w for w in recognized["spans"]}
    spans = []
    for word in forced["spans"]:
        edge = word["first"], word["last"]
        other = measured.get(edge)
        if not other:
            continue
        a, b = word["start"], word["end"]
        c, d = other["start"], other["end"]
        overlap = min(b, d) - max(a, c)
        if option_letter and edge == (1, 1) and abs(a - c) <= .55 and abs(b - d) <= .65:
            spans.append(word)
        elif abs(a - c) <= tolerance or (overlap >= .45 * min(b - a, d - c) and abs(a - c) <= .55):
            if abs(b - d) <= .60:
                spans.append(word)
    return spans


class V3Synchronizer(Synchronizer):
    @cached_property
    def forced_model(self):
        import whisperx
        import torch

        torch.set_num_threads(2)
        return whisperx.load_align_model(language_code="en", device="cpu")

    def force(self, pcm, transcript, seconds):
        import numpy as np
        import whisperx

        samples = subprocess.check_output(
            ["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1",
             "-i", "pipe:0", "-f", "f32le", "-ar", "16000", "pipe:1"], input=pcm, timeout=30)
        model, metadata = self.forced_model
        audio = np.frombuffer(samples, dtype="<f4").copy()
        result = whisperx.align([{"start": 0, "end": seconds, "text": transcript}], model, metadata,
                                audio, "cpu", interpolate_method="ignore")
        return [dict(w, start=float(w["start"]), end=float(w["end"])) for w in result["word_segments"]
                if "start" in w and "end" in w and w.get("score", 0) >= .30]

    def measure(self, pcm, beat, seconds):
        text = beat["speech_text"]
        heard = self.transcribe(pcm, beat["language"])
        recognized = align_transcript(text, heard, seconds)
        if beat["language"] != "en":
            return recognized | {"method": "odia-recognition"}
        expected_tokens = tokens(text)
        variants, spoken, script_slots = expand_script_tokens(expected_tokens)
        try:
            measured = self.force(pcm, spoken, seconds) if spoken else []
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            return recognized | {"spans": [], "critical_matched": False, "all_matched": False,
                                 "method": "english-unverified", "error": type(exc).__name__}
        phonetic = align_transcript(spoken, [{"text": w["word"], "start": w["start"], "end": w["end"]}
                                            for w in measured], seconds)
        boundaries = {}
        for word in phonetic["spans"]:
            for index in range(word["first"], word["last"] + 1):
                boundaries[index] = word
        forced_words, left = [], 0
        for index, variant in enumerate(variants):
            right = left + max(1, len(tokens(variant)))
            if all(n in boundaries for n in range(left, right)):
                first, last = boundaries[left], boundaries[right - 1]
                if script_slots[first["first"]] == index == script_slots[last["last"]]:
                    forced_words.append({"text": expected_tokens[index], "start": first["start"], "end": last["end"]})
            left = right
        forced = align_transcript(text, forced_words, seconds)
        confirmed = confirm_spans(recognized, forced, tolerance=.37, option_letter=beat["role"] == "reveal")
        confirmed_units = sum(w["last"] - w["first"] + 1 for w in confirmed)
        forced_units = sum(w["last"] - w["first"] + 1 for w in forced["spans"])
        expected = len(expected_tokens)
        use_forced = forced_units > confirmed_units and (forced_units / max(1, expected)) >= 0.85 and bool(heard)
        spans = forced["spans"] if use_forced else confirmed
        units = forced_units if use_forced else confirmed_units
        crit = forced["critical_matched"] if use_forced else recognized["critical_matched"]
        return recognized | {"spans": spans, "coverage": units / max(1, expected),
                             "heard_coverage": max(recognized["heard_coverage"], forced["heard_coverage"] if use_forced else 0.0),
                             "critical_matched": crit and units >= expected * .9,
                             "all_matched": units == expected, "method": "recognition+whisperx"}
