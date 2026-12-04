"""Generate and normalize a reusable 30-second Lyria instrumental bed."""
from __future__ import annotations

import argparse
from array import array
import base64
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess

import requests
from dotenv import load_dotenv

from .__main__ import load_workbook_keys, stdout_utf8
from .content import Blocked, dates, dump
from .gmail_access import ROOT
from .preparation import Ledger
from .providers import log, required

MODEL = "lyria-3-clip-preview"
API = "https://generativelanguage.googleapis.com/v1beta/interactions"
RATE = 48000
CHANNELS = 2
DURATION = 30
FADE_SECONDS = 1

PROMPT = """Create an instrumental-only, seamless 30-second loop for a polished Indian current-affairs MCQ lesson. No vocals, lyrics, speech, drums, or prominent percussion. Very slow, spacious 55-70 BPM. Use the harmonic progression Cmaj9 -> Am9 -> Fmaj7(#11) -> G6sus4, one chord every 7.5 seconds, with a gently breathing low-pass filter. Layer a detuned deep obsidian sub-pad, sparse rolled electric Rhodes chords, faint crystalline glass chimes in C5-B5, and subtle room air. Warm 3.2-second hall reverb whose tail joins cleanly across the loop boundary. Keep the arrangement restrained, calm, premium, and unobtrusive under spoken narration; no dramatic drops or fills. Voice-safe midrange, softened highs, smooth fade-free ending designed to loop."""


def extract_audio(response: dict) -> tuple[bytes, str]:
    direct = response.get("output_audio")
    if isinstance(direct, dict) and isinstance(direct.get("data"), str):
        return base64.b64decode(direct["data"], validate=True), direct.get("mime_type", "audio/mpeg")
    blocks = [part for step in response.get("steps", []) if step.get("type") == "model_output"
              for part in step.get("content", []) if part.get("type") == "audio" and part.get("data")]
    if len(blocks) == 1:
        block = blocks[0]
        return base64.b64decode(block["data"], validate=True), block.get("mime_type", "audio/mpeg")
    raise Blocked("Lyria response did not contain exactly one audio clip")


def run_ffmpeg(args: list[str], *, data: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                check=False, timeout=240)
    except (OSError, subprocess.TimeoutExpired):
        raise Blocked("FFmpeg could not process the Lyria music clip") from None
    if result.returncode:
        raise Blocked("FFmpeg rejected the Lyria music clip")
    return result.stdout


def crossfade_pcm(raw: bytes) -> tuple[bytes, int]:
    samples = array("h")
    samples.frombytes(raw)
    if len(samples) % CHANNELS:
        raise Blocked("Lyria audio has an incomplete stereo sample")
    frames = len(samples) // CHANNELS
    if not RATE * 29 <= frames <= RATE * 31:
        raise Blocked(f"Expected a 30-second Lyria clip, received {frames / RATE:.2f} seconds")
    fade = RATE * FADE_SECONDS
    if frames <= fade * 2:
        raise Blocked("Lyria clip is too short for a circular tail fold")
    middle = samples[fade * CHANNELS:(frames - fade) * CHANNELS]
    tail = samples[(frames - fade) * CHANNELS:]
    head = samples[:fade * CHANNELS]
    folded = array("h", middle)
    for frame in range(fade):
        weight = frame / max(1, fade - 1)
        offset = frame * CHANNELS
        for channel in range(CHANNELS):
            value = tail[offset + channel] * (1 - weight) + head[offset + channel] * weight
            folded.append(max(-32768, min(32767, round(value))))
    return folded.tobytes(), frames - fade


def pcm_metrics(raw: bytes) -> dict:
    samples = array("h")
    samples.frombytes(raw)
    peak = max((abs(value) for value in samples), default=0) / 32768
    rms = math.sqrt(sum(value * value for value in samples) / max(1, len(samples))) / 32768
    return {"rms_dbfs": round(20 * math.log10(max(rms, 1e-12)), 2),
            "peak_dbfs": round(20 * math.log10(max(peak, 1e-12)), 2)}


def generate(edition: str, output: Path | None = None) -> Path:
    load_dotenv(ROOT / ".env")
    if not os.getenv("VIDEO_GEMINI_API_KEY") and (ROOT / "api keys.xlsx").is_file():
        load_workbook_keys(ROOT / "api keys.xlsx")
    key = required("VIDEO_GEMINI_API_KEY")
    directory = output or ROOT / "outputs" / edition / "corridor-pilot"
    directory.mkdir(parents=True, exist_ok=True)
    original = directory / "lyria_music_original.mp3"
    final = directory / "lyria_ambient_bed_30s.wav"

    ledger = Ledger(directory, None)
    ledger.reserve("lyria_music", "0.04")
    response = requests.post(API, headers={"x-goog-api-key": key, "Content-Type": "application/json",
                                            "Api-Revision": "2026-05-20"},
                             json={"model": MODEL, "input": PROMPT, "store": False}, timeout=360)
    if not response.ok:
        raise Blocked(f"Lyria request failed with HTTP {response.status_code}; check key access or quota")
    audio, mime_type = extract_audio(response.json())
    if len(audio) < 100_000:
        raise Blocked("Lyria returned an unexpectedly small audio file")
    original.write_bytes(audio)

    filtered = run_ffmpeg([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(original), "-vn",
        "-af", "highpass=f=32,equalizer=f=1200:t=q:w=0.9:g=-3,highshelf=f=6000:g=-2,loudnorm=I=-18:TP=-5.02:LRA=7",
        "-ar", str(RATE), "-ac", str(CHANNELS), "-f", "s16le", "pipe:1"])
    folded, folded_frames = crossfade_pcm(filtered)
    speed = folded_frames / (RATE * DURATION)
    run_ffmpeg([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", str(RATE), "-ac", str(CHANNELS),
        "-i", "pipe:0", "-af", f"atempo={speed:.10f},apad=whole_dur={DURATION},atrim=duration={DURATION}",
        "-ar", str(RATE), "-ac", str(CHANNELS), "-c:a", "pcm_s16le", "-y", str(final)], data=folded)

    import wave
    with wave.open(str(final), "rb") as track:
        if (track.getnchannels(), track.getsampwidth(), track.getframerate(), track.getnframes()) != (
                CHANNELS, 2, RATE, RATE * DURATION):
            raise Blocked("Normalized Lyria file failed the exact 30-second WAV check")
        pcm = track.readframes(track.getnframes())
    samples = array("h")
    samples.frombytes(pcm)
    samples[-CHANNELS:] = samples[:CHANNELS]
    with wave.open(str(final), "wb") as track:
        track.setnchannels(CHANNELS)
        track.setsampwidth(2)
        track.setframerate(RATE)
        track.writeframes(samples.tobytes())

    ledger.record("lyria_music", {"songs": 1, "model": MODEL, "mime_type": mime_type})
    metadata = {"model": MODEL, "prompt": PROMPT, "created_at": datetime.now(timezone.utc).isoformat(),
                "source_audio": original.name, "output_audio": final.name, "duration_seconds": DURATION,
                "sample_rate": RATE, "channels": CHANNELS, "sample_format": "signed 16-bit PCM",
                "circular_crossfade_seconds": FADE_SECONDS, **pcm_metrics(samples.tobytes()),
                "estimated_cost_usd": "0.04", "provider_actual_charge": "Not returned by generation response"}
    dump(directory / "lyria_music_metadata.json", metadata)
    (directory / "lyria_music_prompt.txt").write_text(PROMPT + "\n", encoding="utf-8")
    log("lyria_music_ready", path=str(final), **{k: v for k, v in metadata.items()
                                                  if k in ("duration_seconds", "sample_rate", "rms_dbfs", "peak_dbfs")})
    return final


def main():
    stdout_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    dates(args.date)
    try:
        print(generate(args.date, args.output))
    except Blocked as exc:
        log("lyria_music_blocked", reason=str(exc))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
