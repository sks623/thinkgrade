"""Private V3 episode builder. Digest and MCQ sourcing stay in the existing pipeline."""

from array import array
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.parse import urlsplit

from .audio import FPS, RATE, SAMPLES_PER_FRAME, make_captions, read_wav, write_wav
from .content import Blocked, dump, load, sha
from .lesson import render
from .providers import TTS_MODEL, log
from .teaching import assert_motion, teaching_inputs
from .teaching_prompt import END, OPENING, START, STYLES, TELEGRAM
from .v3_alignment import V3Synchronizer
from .v3_content import DEFAULT_SCENE_MODELS, MODELS, balance_options, bullets_for, fingerprint, model_scenes, scripts_for

WAIT_FRAMES = 5 * FPS
CUE = "ଚେଷ୍ଟା କରନ୍ତୁ।"
THINK_CUES = (
    CUE,
    "ଏବେ ମନେ ମନେ ଉତ୍ତରଟି ଭାବନ୍ତୁ।",
    "କେଉଁ ବିକଳ୍ପ ଠିକ୍, ନିଜେ ଭାବନ୍ତୁ।",
    "ଉତ୍ତର ଦେଖିବା ପୂର୍ବରୁ ନିଜେ ମିଳାନ୍ତୁ।",
    "ଆପଣଙ୍କ ଉତ୍ତର କଣ ହେବ, ଭାବି ନିଅନ୍ତୁ।",
)
THINK_FALLBACK_CUES = (
    *THINK_CUES,
    "ଠିକ୍ ଉତ୍ତରଟି ବାଛିବା ପାଇଁ ଟିକିଏ ଭାବନ୍ତୁ।",
    "ଆଜିର ପଢ଼ିଥିବା ତଥ୍ୟକୁ ମନେ ପକାନ୍ତୁ।",
    "ଏହି ପ୍ରଶ୍ନର ଉତ୍ତର ଆପଣଙ୍କୁ ଜଣାଥିବ, ଭାବନ୍ତୁ।",
    "କେଉଁ ଅପ୍ସନ୍ ସଠିକ୍ ଲାଗୁଛି, ଚିହ୍ନଟ କରନ୍ତୁ।",
    "ସଠିକ୍ ବିକଳ୍ପ ଉପରେ ନଜର ରଖନ୍ତୁ।",
    "ଧୀରେ ସୁସ୍ଥେ ଭାବି ଉତ୍ତରଟି ବାଛନ୍ତୁ।",
    "ଆସନ୍ତୁ ଦେଖିବା, ଆପଣ କେତେ ଠିକ୍ ଭାବୁଛନ୍ତି।",
    "ନିଜ ପ୍ରସ୍ତୁତିକୁ ଏଠାରେ ପରୀକ୍ଷା କରନ୍ତୁ।",
    "କେଉଁ ତଥ୍ୟଟି ଏଠାରେ ଖାପ ଖାଉଛି, ଭାବନ୍ତୁ।",
    "ମନେ ପକାଇ ଉତ୍ତରଟି ଠିକ୍ କରନ୍ତୁ।",
    "ଏହି ଅପ୍ସନ୍ ମଧ୍ୟରୁ ସଠିକ୍ ଉତ୍ତର ବାଛନ୍ତୁ।",
    "ତଥ୍ୟ ଅନୁଯାୟୀ କେଉଁ ବିକଳ୍ପ ଠିକ୍ ହେବ?",
    "ଥରେ ପୁଣି ପ୍ରଶ୍ନଟିକୁ ଭାବି ଉତ୍ତର ଦିଅନ୍ତୁ।",
    "ନିଜ ମନରେ ସଠିକ୍ ଉତ୍ତରଟି ସ୍ଥିର କରନ୍ତୁ।",
    "ଆଗକୁ ଉତ୍ତର ଦେଖିବା ପୂର୍ବରୁ ନିଜେ ବାଛନ୍ତୁ।",
)


def story(items, scripts, approved, telegram=None, *, silent_think=False,
          intro_lines=None, outro_text=None, include_bridge=False):
    if telegram:
        parts = urlsplit(telegram)
        if parts.scheme != "https" or parts.netloc != "t.me" or not re.fullmatch(r"/(?:c/)?[A-Za-z0-9_]+/\d+/?", parts.path):
            raise Blocked("Use the verified Telegram post for this edition's PDF")
    beats = []

    def add(role, spoken, *, index=None, label="", lang="or", **cue):
        beats.append({"beat_id": f"v3-{len(beats)+1:03d}", "role": role, "item": index,
                      "speech_text": spoken, "language": lang, "style": STYLES[role],
                      "visual_cue": {"label": label, **cue}})

    opening = intro_lines if intro_lines else (*OPENING, *(TELEGRAM if telegram else ()), START)
    for label, line in opening:
        add("intro", line, label=label)
    used_think = set()
    for i, item in enumerate(items):
        key = item["question_id"]
        script, packet = scripts[key], approved[key]
        if include_bridge and i >= 1 and str(script.get("brief") or "").strip():
            add("bridge", script["brief"].strip(), index=i - 1, label=f"Question {i + 1}")
        add("question", item["question_en"], index=i, lang="en")
        add("paraphrase", script["paraphrase"].strip(), index=i)
        if silent_think:
            beats.append({"beat_id": f"v3-{len(beats)+1:03d}", "role": "think", "item": i,
                          "speech_text": "", "language": "or", "style": STYLES["think"],
                          "silent_wait": True, "visual_cue": {"label": ""}})
        else:
            custom_think = str(script.get("think") or "").strip()
            if custom_think and custom_think.casefold() not in used_think:
                cue_text = custom_think
            elif include_bridge:
                cue_text = next(
                    (c for c in THINK_FALLBACK_CUES if c.casefold() not in used_think),
                    THINK_FALLBACK_CUES[i % len(THINK_FALLBACK_CUES)],
                )
            else:
                cue_text = THINK_CUES[i % len(THINK_CUES)]
            used_think.add(cue_text.casefold())
            add("think", cue_text, index=i)
        add("reveal", f"Option {item['correct_option']}, {item['answer_en']}.", index=i, lang="en")
        for n, (beat, bullet) in enumerate(zip(script["teaching"], packet["bullets"])):
            add("teach", beat["speech"], index=i, label=bullet["text"], bullet=n, theme=packet["theme"],
                fact_id=bullet["fact_id"], bullet_id=bullet["id"], group=bullet["group"])
    add("outro", outro_text or END[1], label=END[0])
    return beats


def write_review(directory, store, beats, items, telegram):
    store.save_json(directory / "storyboard.json", {"version": 3, "telegram_pdf": telegram, "beats": beats})
    script = ["# SwayamPrep V3 narration"]
    answer = ["# Answer key", ""]
    for beat in beats:
        script += ["", f"## {beat['beat_id']} | {beat['role']}", "", beat["speech_text"]]
    for n, item in enumerate(items, 1):
        answer += [f"## {n}. {item['question_en']}", "",
                   f"**{item['correct_option']}. {item['answer_en']}**", "", item["explanation_en"], ""]
    for name, lines in (("odia_script.md", script), ("answer_key.md", answer)):
        path = directory / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        store.save(path)


def speech_origin(samples):
    step = RATE // 100
    for i in range(0, len(samples), step):
        window = samples[i:i+step]
        if window and sum(int(x) ** 2 for x in window) >= len(window) * 180**2:
            return i
    return None


def split_speech_batch(pcm, count):
    if count == 1:
        return [pcm]
    duration = len(pcm) / (2 * RATE)
    candidates = []
    for threshold in ("-20dB", "-28dB", "-36dB"):
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0",
             "-af", f"silencedetect=noise={threshold}:d=0.35", "-f", "null", "-"],
            input=pcm, capture_output=True, check=False, timeout=60)
        if result.returncode:
            continue
        text = result.stderr.decode(errors="replace")
        starts = [float(value) for value in re.findall(r"silence_start:\s*([\d.]+)", text)]
        ends = [float(value) for value in re.findall(r"silence_end:\s*([\d.]+)", text)]
        candidates = [(start, end, end - start) for start, end in zip(starts, ends)
                      if start > 0.12 and end < duration - 0.12 and end - start >= 0.35]
        if len(candidates) >= count - 1:
            break
    if len(candidates) < count - 1:
        raise Blocked(f"TTS batch had {count} segments but fewer than {count - 1} verified pause boundaries")
    chosen = sorted(sorted(candidates, key=lambda row: row[2], reverse=True)[:count - 1])
    points = [0, *(round((start + end) * 0.5 * RATE) * 2 for start, end, _ in chosen), len(pcm)]
    segments = [pcm[left:right] for left, right in zip(points, points[1:])]
    if any(len(segment) < RATE for segment in segments):
        raise Blocked("TTS pause detection produced an implausibly short speech segment")
    return segments


def audio_for(directory, store, google, beats, *, old_audio=None, tts_gap_seconds=0,
              tts_parallel=5, tts_rpm=10, tts_wave_gap_seconds=8.0):
    aligner, report = V3Synchronizer(), {}
    elapsed, synthesized, reused, requests = 0., 0, 0, 0
    batches, pending = {}, 0
    beat_paths: dict[str, Path] = {}
    for beat in beats:
        key = beat["beat_id"]
        identity = [google.voice, beat["style"], beat["speech_text"]]
        if beat.get("silent_wait"):
            identity.append("silent-timer-v1")
        old = directory if old_audio is None else old_audio
        legacy = sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]
        path = directory / f"speech-v3-{fingerprint([TTS_MODEL, *identity])}.wav"
        beat_paths[key] = path
        if store.restore(path, media=True):
            reused += 1
        else:
            source = next((candidate for candidate in (
                old / path.name,
                old / f"speech-v2-{legacy}.wav",
            ) if candidate.is_file()), None)
            if source:
                read_wav(source.read_bytes())
                if source.resolve() != path.resolve():
                    shutil.copyfile(source, path)
                store.save(path, media=True)
                reused += 1
            elif beat.get("silent_wait"):
                write_wav(path, bytes(2 * (RATE // 4)))
                store.save(path, media=True)
            else:
                batches.setdefault((beat["role"], beat["language"], beat["style"]), []).append((beat, path))
                pending += 1

    remote_batches = []
    ready_pieces: list[tuple[dict, Path, bytes]] = []
    for (role, language, style), rows in batches.items():
        for offset in range(0, len(rows), 4):
            batch = rows[offset:offset + 4]
            identity = [TTS_MODEL, google.voice, role, language, style,
                        [[beat["beat_id"], beat["speech_text"]] for beat, _ in batch]]
            batch_path = directory / f"speech-batch-v3-{fingerprint(identity)}.wav"
            if store.restore(batch_path, media=True):
                combined = read_wav(batch_path.read_bytes())
                log("tts_batch_cache_hit", role=role, count=len(batch))
                for (beat, path), pcm in zip(batch, split_speech_batch(combined, len(batch))):
                    temp = path.with_suffix(".tmp")
                    write_wav(temp, pcm)
                    temp.replace(path)
                    store.save(path, media=True)
                    ready_pieces.append((beat, path, pcm))
                synthesized += len(batch)
            else:
                remote_batches.append((role, style, batch, batch_path))

    # Align already-cached local beats & newly generated TTS waves on a single background worker
    # while TTS API calls / cooldowns wait, keeping all Drive Store I/O on the main thread.
    alignment_futures = {}
    cached_timings: dict[str, tuple[Path, dict | None, int | None]] = {}

    def _run_align(pcm_bytes: bytes, beat_row: dict, dur: float):
        start = time.monotonic()
        try:
            res = aligner.measure(pcm_bytes, beat_row, dur)
        except (RuntimeError, ImportError, OSError, ValueError, Blocked) as exc:
            res = {"spans": [], "coverage": 0, "heard_coverage": 0, "error": type(exc).__name__}
        return res, time.monotonic() - start

    def _queue_alignment(executor, beat_row: dict, path: Path, pcm_bytes: bytes) -> None:
        key = beat_row["beat_id"]
        if beat_row.get("silent_wait"):
            cached_timings[key] = (path, {"spans": [], "coverage": 1, "heard_coverage": 1, "method": "silent-timer"}, 0)
            return
        origin = speech_origin(array("h", pcm_bytes))
        timing = directory / f"timing-v3-{fingerprint([sha(path), beat_row['language'], beat_row['speech_text'], 3])}.json"
        if store.restore(timing):
            cached_timings[key] = (timing, load(timing), origin)
        else:
            cached_timings[key] = (timing, None, origin)
            alignment_futures[key] = executor.submit(_run_align, pcm_bytes, beat_row, len(pcm_bytes) / (2 * RATE))

    with ThreadPoolExecutor(max_workers=1) as align_pool:
        for beat in beats:
            key = beat["beat_id"]
            if beat.get("silent_wait"):
                _queue_alignment(align_pool, beat, beat_paths[key], b"")
            elif any(b["beat_id"] == key for _, _, batch, _ in remote_batches for b, _ in batch):
                continue
            elif any(b["beat_id"] == key for b, _, _ in ready_pieces):
                pcm = next(p for b, _, p in ready_pieces if b["beat_id"] == key)
                _queue_alignment(align_pool, beat, beat_paths[key], pcm)
            else:
                pcm = read_wav(beat_paths[key].read_bytes())
                _queue_alignment(align_pool, beat, beat_paths[key], pcm)

        if remote_batches:
            wave_size = max(1, int(tts_parallel if tts_gap_seconds <= 0 else (1 if tts_parallel <= 1 else tts_parallel)))
            if tts_gap_seconds > 0 and tts_wave_gap_seconds <= 0:
                wave_size = 1
            rpm_window: deque[float] = deque()
            with ThreadPoolExecutor(max_workers=wave_size) as tts_pool:
                for start_idx in range(0, len(remote_batches), wave_size):
                    wave = remote_batches[start_idx:start_idx + wave_size]
                    now = time.monotonic()
                    if tts_rpm > 0:
                        while rpm_window and now - rpm_window[0] >= 61.0:
                            rpm_window.popleft()
                        if len(rpm_window) + len(wave) > tts_rpm:
                            idx = len(rpm_window) + len(wave) - tts_rpm - 1
                            wait = max(0.0, (rpm_window[idx] + 61.0) - now)
                            if wait > 0:
                                log("tts_rate_limit_pause", seconds=round(wait, 1), beat=wave[0][2][0][0]["beat_id"])
                                time.sleep(wait)
                    wave_start = time.monotonic()
                    for _ in wave:
                        rpm_window.append(wave_start)
                    futures = [
                        (item, tts_pool.submit(
                            google.speech, [b["speech_text"] for b, _ in item[2]], item[0], delivery=item[1]))
                        for item in wave
                    ]
                    for (role, _style, batch, batch_path), fut in futures:
                        data = fut.result()
                        combined = read_wav(data)
                        write_wav(batch_path, combined)
                        store.save(batch_path, media=True)
                        requests += 1
                        pieces = split_speech_batch(combined, len(batch))
                        for (beat, path), pcm in zip(batch, pieces):
                            temp = path.with_suffix(".tmp")
                            write_wav(temp, pcm)
                            temp.replace(path)
                            store.save(path, media=True)
                            _queue_alignment(align_pool, beat, path, pcm)
                        synthesized += len(batch)
                    if start_idx + wave_size < len(remote_batches):
                        gap = tts_wave_gap_seconds if wave_size > 1 else tts_gap_seconds
                        if gap > 0:
                            log("tts_wave_cooldown", seconds=round(gap, 1), next_beat=remote_batches[start_idx + wave_size][2][0][0]["beat_id"])
                            time.sleep(gap)

        if pending != sum(len(rows) for rows in batches.values()):
            raise Blocked("Internal TTS batch accounting mismatch")

        total_beats = len(beats)
        for index, beat in enumerate(beats, 1):
            key = beat["beat_id"]
            path = beat_paths[key]
            seconds = len(read_wav(path.read_bytes())) / (2 * RATE)
            timing_path, measured, origin = cached_timings[key]
            if measured is None:
                measured, dur = alignment_futures[key].result()
                elapsed += dur
                if not measured.get("error"):
                    store.save_json(timing_path, measured)
            role = beat["role"]
            clean = (beat.get("silent_wait") or
                     (origin is not None and min(measured["coverage"], measured["heard_coverage"]) >= .90))
            if role in ("question", "reveal"):
                clean = clean and measured.get("method") == "recognition+whisperx" and measured.get("critical_matched")
            if role == "reveal":
                clean = bool(clean and any(w["first"] == w["last"] == 1 for w in measured["spans"]))
            report[key] = measured | {"role": role, "seconds": seconds, "audio": path.name,
                                      "speech_origin": origin, "pass_for_release": bool(clean)}
            dump(directory / "alignment_status.json", report)
            if index % 25 == 0 or index == total_beats:
                store.save_json(directory / "alignment_status.json", report)
            log("v3_audio", beat=key, role=role, seconds=round(seconds, 2), verified=bool(clean),
                method=measured.get("method"), error=measured.get("error"))
    return report, {"local_alignment_seconds": round(elapsed, 2), "tts_clips_new": synthesized,
                    "tts_clips_reused": reused, "tts_requests_new": requests}


def mix_wait(pcm, start):
    samples = array("h", pcm)[start:]
    length = WAIT_FRAMES * SAMPLES_PER_FRAME
    if len(samples) > length:
        raise Blocked("Countdown narration does not fit into five seconds")
    output = array("h", samples)
    output.extend([0] * (length - len(output)))
    for n in range(5):
        for i in range(RATE // 22):
            s = n * RATE + i
            volume = 340 if s < len(samples) else 1050
            tick = volume * math.exp(-i / 200) * math.sin(2 * math.pi * 1180 * i / RATE)
            output[s] = max(-32768, min(32767, output[s] + round(tick)))
    return output.tobytes()


def build_timeline(directory, edition, items, beats, report, *, glide_frames=0):
    cursor, words, rows, track, intro = 0, [], [], bytearray(), 0
    for index, beat in enumerate(beats):
        data = report[beat["beat_id"]]
        role = beat["role"]
        pcm = read_wav((directory / data["audio"]).read_bytes())
        onset = data.get("speech_origin")
        if onset is None:
            raise Blocked(f"No audible speech in {beat['beat_id']}")
        # Trim just the detected leading silence and use the same offsets for sound and picture.
        trim = max(0, onset - (0 if role in ("intro", "think") else RATE // 25))
        if role == "think":
            chunk = mix_wait(pcm, trim)
            length = WAIT_FRAMES
        else:
            chunk = pcm[trim * 2:]
            length = math.ceil(len(chunk) / (2 * SAMPLES_PER_FRAME))
            if role == "bridge" and glide_frames:
                length = max(length, glide_frames)
        track.extend(chunk)
        track.extend(bytes(length * 2 * SAMPLES_PER_FRAME - len(chunk)))
        cue = beat["visual_cue"]
        row = {"kind": {"teach": "explanation", "think": "wait", "bridge": "glide"}.get(role, role),
               "item": beat["item"], "beat_id": beat["beat_id"], "start": cursor, "length": length,
               "cue": cue, "spoken_spans": [], "visual_changes": [cursor]}
        for w in data["spans"]:
            left = max(0., w["start"] - trim / RATE)
            right = min(length / FPS, w["end"] - trim / RATE)
            if right <= left:
                continue
            span = w | {"segment": beat["beat_id"], "start": round(cursor / FPS + left, 5),
                        "end": round(cursor / FPS + right, 5)}
            words.append(span)
            row["spoken_spans"].append(span)
        if role == "intro":
            row["intro_index"] = intro
            intro += 1
            row["visual_changes"] = list(range(cursor, cursor + length, 3 * FPS))
        elif role == "think":
            row["seconds"] = 5
            row["visual_changes"] = list(range(cursor, cursor + length, FPS))
        elif role == "teach":
            row["bullet_at"] = cursor + math.ceil((onset - trim) / SAMPLES_PER_FRAME)
            row["visual_changes"] += [row["bullet_at"], *range(cursor + 6*FPS, cursor + length, 6*FPS)]
        elif role == "reveal":
            row["reveal_verified"] = bool(data.get("pass_for_release"))
            if beat.get("answer_starts_clip"):
                row["reveal_at"] = cursor + math.ceil((onset - trim) / SAMPLES_PER_FRAME)
                row["reveal_anchor"] = "answer clip speech onset"
            elif data.get("method") == "recognition+whisperx":
                anchor = next((w for w in row["spoken_spans"] if w["first"] == w["last"] == 1), None)
                if anchor:
                    row["reveal_at"] = math.ceil(anchor["start"] * FPS - 1e-9)
        if role == "question":
            row["visual_changes"] += [math.ceil(w["start"] * FPS - 1e-9) for w in row["spoken_spans"]]
        if role not in ("intro", "teach", "think"):
            row["visual_changes"] += list(range(cursor+6*FPS, cursor+length, 6*FPS))
        rows.append(row)
        cursor += length
        if (glide_frames and role == "teach" and index+1 < len(beats)
                and beats[index+1]["item"] not in (None, beat["item"])
                and beats[index+1]["role"] != "bridge"):
            rows.append({"kind":"glide", "item":beat["item"], "start":cursor, "length":glide_frames,
                         "cue":{}, "spoken_spans":[], "visual_changes":[cursor]})
            track.extend(bytes(glide_frames * 2 * SAMPLES_PER_FRAME))
            cursor += glide_frames
    timeline = {"version": 3, "edition": edition, "fps": FPS, "frames": cursor,
                "scenes": rows, "items": items, "words": words}
    assert_motion(timeline)
    write_wav(directory / "voice.wav", bytes(track))
    dump(directory / "timeline.json", timeline)
    dump(directory / "words.json", words)
    (directory / "captions.vtt").write_text(make_captions(words), encoding="utf-8")
    return timeline


def write_forecast(directory, usage, status, report):
    summary = load(usage.path)["by_stage"]
    count = status["questions"]
    scale = Decimal(20) / count
    lines = ["# V3 pilot API cost and daily estimate", "",
             "Measured usage, estimated at published standard rates. These are not confirmed charges.", "",
             "| Stage | Pilot calls | Pilot estimated USD | Projected 20-question USD |",
             "| --- | ---: | ---: | ---: |"]
    for name in ("pdf_parse", "mcq", "mcq_qa", "teaching_bullets", "hydrogen", "tts",
                 "scene_deepseek", "scene_hydrogen", "scene_neon", "scene_glm"):
        data = summary.get(name, {})
        pilot = Decimal(data.get("known_estimate_usd", 0))
        if name == "tts":
            frame_seconds = sum(row["seconds"] for row in report.values() if row["role"] not in ("intro", "outro"))
            projected = f"${scale * Decimal(str(frame_seconds))*Decimal('0.000225'):.4f} audio, plus text"
        elif not data:
            projected = "Not measured (quiz reused)" if name in ("mcq", "mcq_qa", "pdf_parse") else "Not measured"
        elif name in ("pdf_parse", "mcq", "mcq_qa"):
            projected = "Do not scale fixed digest costs by question count"
        else:
            projected = f"${pilot*scale:.4f}"
        lines.append(f"| {name} | {data.get('calls', 0)} | ${pilot:.4f} | {projected} |")
    lines += ["", "The projection scales this two-topic pilot, not a completed 20-question run. "
              "A daily video needs only one scene provider. TTS uses measured per-question audio seconds at the "
              "through-December-2026 rate and assumes reusable welcome and sign-off. New digest parsing and "
              "question QA are separate and depend on the edition, retries and accepted count.", "",
              f"Local alignment: {status['local_alignment_seconds']:.2f} seconds. "
              f"New speech clips: {status['tts_clips_new']}; reused in the latest run: {status['tts_clips_reused']}.",
              "", "Rates: [Google Gemini](https://ai.google.dev/gemini-api/docs/pricing) and "
              "[DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/) and "
              "[Z.ai](https://docs.z.ai/guides/overview/pricing)."]
    for model, result in status["variants"].items():
        lines.append(f"- {model}: {result['elapsed_seconds']:.2f} seconds for scene generation and rendering.")
    (directory / "api_cost_forecast.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify_opening(out, timeline):
    duration = sum(s["length"] for s in timeline["scenes"] if s["kind"] == "intro") / FPS
    result = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(out), "-t", str(duration), "-an",
                             "-vf", "fps=4,scale=320:180,freezedetect=n=-60dB:d=4.5", "-f", "null", "-"],
                            capture_output=True, check=True, timeout=60)
    if b"freeze_start" in result.stderr:
        raise Blocked("Opening contains a visual hold longer than 4.5 seconds")


def timing_summary(timeline):
    checks = []
    for i, item in enumerate(timeline["items"]):
        rows = {r["kind"]: r for r in timeline["scenes"] if r["item"] == i}
        checks.append({"question_id": item["question_id"], "letter": item["correct_option"],
                       "measured_stem_spans": len(rows["question"]["spoken_spans"]),
                       "countdown_frames": rows["wait"]["length"],
                       "checkmark_frame": rows["reveal"].get("reveal_at"),
                       "bullet_count": sum(r["kind"] == "explanation" and r["item"] == i
                                           for r in timeline["scenes"])})
    return checks


def render_variant(variant, timeline):
    now = time.monotonic()
    result = {}
    try:
        out = render(variant)
        result["output"] = str(out)
        verify_opening(out, timeline)
        result["opening_motion_review"] = "pass"
    except (Blocked, OSError, ValueError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    result["render_seconds"] = round(time.monotonic() - now, 2)
    return result


def build(directory, store, google, usage, manifest, quiz, articles, *, prepare_only=False,
          old_audio=None, telegram=None, providers=DEFAULT_SCENE_MODELS, allow_paid_neon=False):
    items = teaching_inputs(balance_options(quiz, manifest["edition"]), articles)
    approved = bullets_for(directory, store, google, items)
    scripts = scripts_for(directory, store, google, items, approved)
    beats = story(items, scripts, approved, telegram)
    write_review(directory, store, beats, items, telegram)
    if prepare_only:
        return
    report, performance = audio_for(directory, store, google, beats, old_audio=old_audio)
    timeline = build_timeline(directory, manifest["edition"], items, beats, report)
    warnings = [k for k, v in report.items() if not v["pass_for_release"]]
    counts = Counter(q["correct_option"] for q in items)
    status = {"edition": manifest["edition"], "questions": len(items), "option_counts": dict(counts),
              "public_release": False, "unverified_beats": warnings, "variants": {},
              "timing_checks": timing_summary(timeline), **performance}
    prior_path = directory / "comparison.json"
    prior = load(prior_path).get("variants", {}) if prior_path.is_file() else {}
    for provider in MODELS:
        if provider not in providers and provider in prior:
            status["variants"][provider] = prior[provider]
    pending = {}
    for provider in dict.fromkeys(providers):
        now = time.monotonic()
        result = {"model": MODELS[provider]}
        try:
            scenes = model_scenes(directory, store, google, usage, items, approved, provider,
                                  allow_paid_neon=allow_paid_neon)
            variant = directory / provider
            variant.mkdir(exist_ok=True)
            dump(variant / "timeline.json", timeline | {"backgrounds": scenes, "background_model": MODELS[provider]})
            for name in ("voice.wav", "captions.vtt", "answer_key.md"):
                shutil.copyfile(directory / name, variant / name)
            pending[provider] = variant
        except (Blocked, OSError, ValueError, subprocess.SubprocessError) as exc:
            result["error"] = str(exc)
            log("v3_variant_blocked", model=MODELS[provider], reason=str(exc))
        result["elapsed_seconds"] = round(time.monotonic() - now, 2)
        status["variants"][provider] = result
        store.save_json(directory / "comparison.json", status)
    if pending:
        with ThreadPoolExecutor(max_workers=min(2, len(pending))) as pool:
            renders = {pool.submit(render_variant, variant, timeline): provider for provider, variant in pending.items()}
            for job in as_completed(renders):
                provider = renders[job]
                result = job.result()
                row = status["variants"][provider]
                row.update(result)
                row["elapsed_seconds"] = round(row["elapsed_seconds"] + row["render_seconds"], 2)
                log("v3_variant_rendered", **row)
                store.save_json(directory / "comparison.json", status)
    for provider in MODELS:
        separate_usage = directory / provider / "api_usage.json"
        if separate_usage.is_file():
            for call in load(separate_usage)["calls"]:
                if call["stage"] == f"scene_{provider}" and call not in usage.rows:
                    usage.rows.append(call)
    usage.write_summary()
    write_forecast(directory, usage, status, report)
    return status
