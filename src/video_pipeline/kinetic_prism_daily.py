"""Render an existing daily edition in the Kinetic Prism template, offline."""

from __future__ import annotations

import argparse
from base64 import b64decode
from collections import Counter
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import wave

from .content import Blocked, dump, load, sha
from .categories import VIDEO_ACCENTS, VIDEO_THEMES, chapter_category
from .kinetic_prism_pilot import PAGE, FPS, TEMPLATE, intro_engine, kinetic_engine, title_intro_frame
from .providers import log

ROOT = Path(__file__).resolve().parents[2]
THUMBNAIL_TEMPLATE = ROOT / "SCREENSHOT.html"
_HOOK_BOILERPLATE = (
    re.compile(r"^consider the following statements (?:regarding|about|with reference to)\s+", re.I),
    re.compile(r"^with reference to\s+", re.I),
    re.compile(r"^in the context of\s+", re.I),
    re.compile(r"^under (?:the )?(?:constitution of india,?\s*)?", re.I),
    re.compile(r"^recently(?: seen in the news,?)?\s+", re.I),
    re.compile(
        r"^which of the following statements?(?: is| are)?(?: correct| true| not correct)?(?: regarding| about| with respect to)?\s+",
        re.I,
    ),
)
_DANGLING_WORDS = {
    "a", "an", "and", "are", "at", "by", "did", "do", "does", "for", "from",
    "in", "is", "of", "on", "or", "that", "the", "to", "was", "were", "which", "with",
}


def display_category(item: dict) -> str:
    """Use the canonical category saved with the digest/MCQ, never a renderer guess."""
    return chapter_category(str(item.get("category") or ""), str(item.get("headline") or ""))


def condense_thumbnail_hook(question: str, category: str = "", *, max_chars: int = 86) -> str:
    """Shorten an MCQ stem into a spoiler-free thumbnail curiosity hook."""
    text = " ".join(str(question or "").split())
    for pattern in _HOOK_BOILERPLATE:
        text = pattern.sub("", text)
    text = re.sub(r"\s*1[\.\)]\s+.*$", "", text).strip().rstrip(":;,- ")
    if len(text) > max_chars:
        no_parens = " ".join(re.sub(r"\([^)]*\)", "", text).split()).rstrip(":;,- ")
        if no_parens:
            text = no_parens
    base = text.rstrip("? ").strip()
    if len(base) + 1 > max_chars:
        kept: list[str] = []
        used = 0
        limit = max_chars - 1
        for word in base.split():
            extra = len(word) + (1 if kept else 0)
            if used + extra > limit:
                break
            kept.append(word)
            used += extra
        while len(kept) > 4:
            if kept[-1].casefold().rstrip(",;:") in _DANGLING_WORDS:
                kept.pop()
            elif len(kept) > 5 and kept[-2].casefold() in {"in", "at", "on", "of", "from", "to", "for", "by"}:
                kept.pop()
            else:
                break
        base = " ".join(kept).rstrip(",;:- ")
    if not base:
        base = f"{category or 'Daily'} Key Exam Question"
    base = base[0].upper() + base[1:]
    return f"{base}?"


def select_thumbnail_questions(mcqs: list[dict], *, count: int = 3) -> list[dict]:
    """Select up to `count` questions deterministically, favoring distinct categories."""
    if not mcqs:
        return []
    normalized = []
    for idx, item in enumerate(mcqs):
        question_text = str(item.get("question") or item.get("question_en") or "")
        category = display_category(item)
        raw_options = item.get("options")
        if isinstance(raw_options, dict):
            options = [raw_options.get(letter, "") for letter in "ABCD"]
        elif isinstance(raw_options, list):
            options = list(raw_options)
        else:
            options = ["A", "B", "C", "D"]
        if "correctIndex" in item:
            correct_index = int(item.get("correctIndex") or 0)
        elif str(item.get("correct_option") or "") in "ABCD":
            correct_index = "ABCD".index(item["correct_option"])
        else:
            correct_index = 0
        normalized.append({
            "id": idx + 1,
            "category": category,
            "question": question_text,
            "options": options,
            "correctIndex": correct_index,
            "hook": condense_thumbnail_hook(question_text, category),
        })

    chosen: list[dict] = []
    seen_indices: set[int] = set()
    seen_categories: set[str] = set()
    for idx, row in enumerate(normalized):
        if len(chosen) >= count:
            break
        if row["category"] not in seen_categories:
            chosen.append(row)
            seen_indices.add(idx)
            seen_categories.add(row["category"])
    for idx, row in enumerate(normalized):
        if len(chosen) >= count:
            break
        if idx not in seen_indices:
            chosen.append(row)
            seen_indices.add(idx)
    return chosen


def _chrome_executable() -> str | None:
    return os.getenv("VIDEO_CHROME") or shutil.which("google-chrome") or next((str(candidate) for candidate in (
        Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
        Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
    ) if candidate.is_file()), None)


def _chromium_args() -> list[str]:
    if os.environ.get("VIDEO_SOFTWARE_RENDER") == "1":
        args = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
    else:
        args = ["--enable-unsafe-swiftshader"]
    if sys.platform.startswith("linux"):
        args.append("--no-sandbox")
    return args


def stage_items(items: list[dict], bullets: dict[str, dict]) -> list[dict]:
    staged = []
    for item in items:
        question_id = item["question_id"]
        answer = item["answer_en"]
        point_rows = bullets[question_id]["bullets"]
        points = [row["text"] for row in point_rows]
        category = display_category(item)
        staged.append({
            "questionId": question_id,
            "category": category,
            "visualTheme": VIDEO_THEMES[category],
            "visualAccent": VIDEO_ACCENTS[category],
            "headline": item["headline"],
            "question": item["question_en"],
            "options": [item["options"][letter] for letter in "ABCD"],
            "correctIndex": "ABCD".index(item["correct_option"]),
            "explanationPoints": points,
            "examKey": answer if len(answer) <= 72 else item["headline"],
            "examKeyStat": answer if len(answer) <= 26 else "VERIFIED ANSWER",
            "examKeyDetail": answer if len(answer) > 26 else item["headline"],
            "memoryAnchor": points[-1] if points else item["headline"],
            "tags": [category, *[row["group"] for row in point_rows[:2]]],
        })
    return staged


def major_music_events(timeline: dict) -> list[dict]:
    scenes = timeline["scenes"]
    events = []
    seen = set()
    for row in scenes:
        kind = row.get("kind")
        item = row.get("item")
        include = kind in {"question", "wait", "reveal", "glide"}
        if kind == "explanation":
            include = not any(
                old.get("kind") == "explanation" and old.get("item") == item
                and old["start"] < row["start"] for old in scenes
            )
        if include:
            key = row["start"]
            if key not in seen:
                seen.add(key)
                events.append({"frame": key, "seconds": round(key / timeline["fps"], 3),
                               "kind": kind, "item": item})
    return events


def music_gain_expression(timeline: dict, *, background: float = 0.40,
                          intro: float = 0.48, logo_peak: float = 0.68,
                          transition_pulse: float = 0.045) -> tuple[str, dict]:
    fps = timeline["fps"]
    intro_end_frame = max(row["start"] + row["length"] for row in timeline["scenes"]
                          if row["kind"] == "intro")
    intro_end = intro_end_frame / fps
    logo_start = max(0.0, intro_end - 3.0)
    ramp = max(0.1, intro_end - logo_start)
    tail = 0.45
    base = (
        f"if(lt(t,{logo_start:.3f}),{intro:.4f},"
        f"if(lt(t,{intro_end:.3f}),{intro:.4f}+({logo_peak - intro:.4f})*"
        f"(t-{logo_start:.3f})/{ramp:.3f},"
        f"if(lt(t,{intro_end + tail:.3f}),{logo_peak:.4f}-"
        f"({logo_peak - background:.4f})*(t-{intro_end:.3f})/{tail:.3f},{background:.4f})))"
    )
    pulses = [
        f"{transition_pulse:.4f}*max(0,1-abs(t-{event['seconds']:.3f})/0.220)"
        for event in major_music_events(timeline)
    ]
    expression = f"min(0.78,{base}{''.join('+' + pulse for pulse in pulses)})"
    return expression, {"intro_start_gain": intro, "logo_crescendo_peak": logo_peak,
                        "background_gain": background, "transition_pulse": transition_pulse,
                        "intro_logo_crescendo_start_seconds": round(logo_start, 3),
                        "intro_cut_seconds": round(intro_end, 3),
                        "transition_events": major_music_events(timeline)}


def audio_mix_filter(timeline: dict) -> tuple[str, dict]:
    gain_expr, metadata = music_gain_expression(timeline)
    duration = timeline["frames"] / timeline["fps"]
    fade_out_start = max(0.0, duration - 2.5)
    graph = (
        "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[voice][voice_sc];"
        f"[2:a]volume='{gain_expr}':eval=frame,afade=t=in:st=0:d=1.1,"
        f"afade=t=out:st={fade_out_start:.3f}:d=2.5[bed];"
        "[bed][voice_sc]sidechaincompress=threshold=0.055:ratio=3.4:attack=28:release=360[ducked];"
        "[voice][ducked]amix=inputs=2:duration=first:dropout_transition=0:weights='1 1':normalize=0,"
        "alimiter=limit=0.94[aout]"
    )
    metadata["fade_out_start_seconds"] = round(fade_out_start, 3)
    metadata["output_audio"] = "48 kHz stereo AAC"
    return graph, metadata


def remix_existing_audio(video: Path, timeline: dict, voice: Path, music: Path) -> None:
    graph, _ = audio_mix_filter(timeline)
    duration = timeline["frames"] / timeline["fps"]
    temporary = video.with_name(f".{video.stem}-stereo-audio.mp4")
    command = [
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(voice),
        "-stream_loop", "-1", "-i", str(music), "-filter_complex", graph,
        "-map", "0:v:0", "-map", "[aout]", "-map_metadata", "0", "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-t", f"{duration:.3f}",
        "-metadata:s:a:0", "title=Voice and stereo music", "-movflags", "+faststart", str(temporary),
    ]
    subprocess.run(command, check=True)
    temporary.replace(video)


def _local_three(input_dir: Path, output_dir: Path) -> str:
    candidates = [
        input_dir / "three-r128.min.js",
        ROOT / "src" / "video_pipeline" / "renderer" / "three-r128.min.js",
        ROOT / "outputs" / "2026-11-25" / "kinetic-prism-pilot" / "three-r128.min.js",
        ROOT / "src" / "video_pipeline" / "renderer" / "node_modules" / "three" / "build" / "three.min.js",
    ]
    source = next((path for path in candidates if path.is_file()), None)
    if source is None:
        raise Blocked("A local Three.js runtime is missing; offline rendering will not download one")
    target = output_dir / "three-r128.min.js"
    if source.resolve() != target.resolve():
        shutil.copyfile(source, target)
    return target.read_text(encoding="utf-8")


def _validate_inputs(timeline: dict, items: list[dict], voice: Path, music: Path):
    if (timeline.get("fps") != FPS or not 1 <= len(items) <= 20
            or len(timeline.get("items", [])) != len(items)):
        raise Blocked("The saved daily timeline must contain 1 to 20 questions at 30 fps")
    if not voice.is_file() or not music.is_file():
        raise Blocked("Saved narration or music is missing; this render-only path will not regenerate it")
    with wave.open(str(voice), "rb") as wav:
        voice_seconds = wav.getnframes() / wav.getframerate()
        target_seconds = timeline["frames"] / FPS
        if abs(voice_seconds - target_seconds) > 0.05:
            raise Blocked("Saved voice duration does not match the approved frame timeline")
    with wave.open(str(music), "rb") as wav:
        rate = wav.getframerate()
        if (wav.getnchannels(), wav.getsampwidth()) != (2, 2) or rate not in (44100, 48000) or wav.getnframes() != rate * 30:
            raise Blocked("The saved ambient music bed must be 30 seconds, stereo PCM16 at 44.1 or 48 kHz")


def _thumbnail_payload(edition: str, chosen: list[dict], total_questions: int | None) -> dict:
    count = total_questions if total_questions is not None else len(chosen)
    return {
        "date": edition,
        "mode": "cascade",
        "seriesPill": f"DAILY CURRENT AFFAIRS • {count} MCQ{'s' if count != 1 else ''}",
        "exams": "OPSC ASO, OAS, OSSC, OSSSC & OTHER COMPETITIVE EXAMS",
        "mcqs": chosen,
    }


def _prepare_mix_metadata(output_dir: Path, timeline: dict, voice: Path, music: Path) -> str:
    audio_filter, mix_metadata = audio_mix_filter(timeline)
    intro_rows = [row for row in timeline["scenes"] if row["kind"] == "intro"]
    intro_length = max(row["start"] + row["length"] for row in intro_rows)
    mix_metadata.update({"voice_ducking": "sidechaincompress; voice remains foreground",
                         "music_starts_on_frame": 0, "cut_to_quiz_frame": intro_length,
                         "video_frames": timeline["frames"], "video_fps": timeline["fps"],
                         "reused_music_file": str(music), "reused_voice_file": str(voice)})
    dump(output_dir / "music_mix.json", mix_metadata)
    return audio_filter


def render_thumbnail(output_dir: Path, edition: str, mcqs: list[dict], *,
                     browser=None, input_dir: Path | None = None,
                     total_questions: int | None = None) -> Path:
    """Render a 1280x720 3-question Cascade thumbnail offline via SCREENSHOT.html."""
    import io
    from PIL import Image, ImageStat
    from playwright.sync_api import sync_playwright

    if not THUMBNAIL_TEMPLATE.is_file():
        raise Blocked("The supplied SwayamPrep thumbnail template is missing")
    chosen = select_thumbnail_questions(mcqs, count=3)
    if not chosen:
        raise Blocked("Cannot generate a dynamic thumbnail without episode questions")
    output_dir.mkdir(parents=True, exist_ok=True)
    three_js = _local_three(input_dir or output_dir, output_dir)
    payload = _thumbnail_payload(edition, chosen, total_questions)

    def _capture_with_browser(active_browser) -> Path:
        page_errors: list[str] = []
        thumb_ctx = active_browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1)

        def handle_https(route):
            if "three.min.js" in route.request.url:
                route.fulfill(status=200, content_type="application/javascript", body=three_js)
            else:
                route.abort()

        thumb_ctx.route("https://**/*", handle_https)
        thumb_ctx.route("http://**/*", lambda route: route.abort())
        try:
            page = thumb_ctx.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.goto(THUMBNAIL_TEMPLATE.as_uri(), wait_until="load", timeout=30000)
            page.evaluate("() => window.__logoReady")
            meta = page.evaluate("payload => window.setThumbnailPayload(payload)", payload)
            page.wait_for_timeout(120)
            data_url = page.evaluate(
                "() => document.getElementById('masterCanvas').toDataURL('image/jpeg', 0.94)"
            )
            if page_errors:
                raise Blocked(f"Thumbnail renderer failed with JS errors: {'; '.join(page_errors)}")
            if not meta or meta.get("count", 0) < min(3, len(chosen)):
                raise Blocked("Dynamic thumbnail failed to embed episode questions")
            raw_bytes = b64decode(data_url.split(",", 1)[1])
            bitmap = Image.open(io.BytesIO(raw_bytes))
            if bitmap.size != (1280, 720) or max(ImageStat.Stat(bitmap).stddev) < 10:
                raise Blocked("Blank or malformed dynamic thumbnail frame")
            target = output_dir / "thumbnail.jpg"
            bitmap.save(target, quality=92)
            log("kinetic_prism_thumbnail_rendered", edition=edition, mode=meta.get("mode"),
                embedded_questions=meta.get("count"), hooks=meta.get("hooks"))
            return target
        finally:
            thumb_ctx.close()

    if browser is not None:
        return _capture_with_browser(browser)
    with sync_playwright() as playwright:
        owned_browser = playwright.chromium.launch(
            executable_path=_chrome_executable(), headless=True, args=_chromium_args(),
        )
        try:
            return _capture_with_browser(owned_browser)
        finally:
            owned_browser.close()


def render_video(output_dir: Path, timeline: dict, mcqs: list[dict], voice: Path,
                 music: Path, input_dir: Path) -> tuple[Path, float]:
    from PIL import Image, ImageStat
    from playwright.sync_api import sync_playwright

    fps, frames = timeline["fps"], timeline["frames"]
    intro_rows = [row for row in timeline["scenes"] if row["kind"] == "intro"]
    intro_length = max(row["start"] + row["length"] for row in intro_rows)
    three = _local_three(input_dir, output_dir)
    chrome = _chrome_executable()
    args = _chromium_args()

    audio_filter = _prepare_mix_metadata(output_dir, timeline, voice, music)

    result = output_dir / f"swayamprep_{len(timeline['items'])}mcq_kinetic_prism_{timeline['edition']}.mp4"
    temporary = result.with_name(f".{result.stem}-{__import__('os').getpid()}.mp4")
    command = ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
               "-vcodec", "mjpeg", "-i", "pipe:0", "-i", str(voice), "-stream_loop", "-1", "-i", str(music),
               "-filter_complex", audio_filter, "-map", "0:v", "-map", "[aout]", "-frames:v", str(frames),
               "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-crf", "19",
               "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
               "-movflags", "+faststart", str(temporary)]

    started = time.monotonic()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, headless=True, args=args)
        context = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        context.route("https://**/*", lambda route: route.abort())
        context.route("http://**/*", lambda route: route.abort())
        intro_page = context.new_page()
        intro_page.set_content(PAGE)
        intro_page.add_script_tag(content=three)
        intro_page.add_script_tag(content=intro_engine())
        intro_page.evaluate("""() => {
          let n = 51731; const random = Math.random;
          Math.random = () => ((n = (Math.imul(n, 1664525) + 1013904223) >>> 0) / 4294967296);
          try { window.videoInit(); } finally { Math.random = random; }
        }""")
        intro_page.evaluate("() => window.__logoReady")

        video_page = context.new_page()
        video_page.set_content(PAGE)
        video_page.add_script_tag(content=three)
        video_page.add_script_tag(content=kinetic_engine(TEMPLATE))
        payload = {"mcqs": mcqs, "rows": timeline["scenes"], "frames": frames}
        video_page.evaluate("""payload => {
          let n = 51731; const random = Math.random;
          Math.random = () => ((n = (Math.imul(n, 1664525) + 1013904223) >>> 0) / 4294967296);
          try { window.videoInit(payload); } finally { Math.random = random; }
        }""", payload)
        video_page.evaluate("() => window.__logoReady")

        def capture(page, moments):
            return [b64decode(value) for value in page.evaluate(
                "times => times.map(t => { window.videoDraw(t); return document.querySelector('canvas').toDataURL('image/jpeg', .94).split(',')[1]; })",
                moments,
            )]

        question_rows = [row for row in timeline["scenes"] if row["kind"] == "question"]
        wait_row = next(row for row in timeline["scenes"] if row["kind"] == "wait")
        reveal_row = next(row for row in timeline["scenes"] if row["kind"] == "reveal")
        explanation_row = next(row for row in timeline["scenes"] if row["kind"] == "explanation")
        check_frames = {
            "intro_logo": max(0, intro_length - 10),
            "question_01": question_rows[0]["start"] + 3 * fps,
            "question_10": question_rows[min(9, len(question_rows) - 1)]["start"] + 3 * fps,
            "question_20": question_rows[-1]["start"] + 3 * fps,
            "timer": wait_row["start"] + fps,
            "reveal": reveal_row["start"] + fps,
            "explanation": explanation_row["start"] + 2 * fps,
        }
        for name, frame in check_frames.items():
            if frame < intro_length:
                page = intro_page
                moment = title_intro_frame(intro_rows, frame, intro_page)[1]
            else:
                page = video_page
                moment = frame / fps
            bitmap = Image.open(__import__("io").BytesIO(capture(page, [moment])[0]))
            if bitmap.size != (1920, 1080) or max(ImageStat.Stat(bitmap).stddev) < 10:
                raise Blocked(f"Blank or malformed {name} preview frame")
            bitmap.save(output_dir / f"preview_{name}.jpg", quality=92)

        render_thumbnail(output_dir, timeline["edition"], mcqs, browser=browser,
                         input_dir=input_dir, total_questions=len(mcqs))

        with subprocess.Popen(command, stdin=subprocess.PIPE) as ffmpeg:
            try:
                chunk_size = 12
                for offset in range(0, frames, chunk_size):
                    batch = list(range(offset, min(offset + chunk_size, frames)))
                    captures = {}
                    intro_frames = [frame for frame in batch if frame < intro_length]
                    quiz_frames = [frame for frame in batch if frame >= intro_length]
                    if intro_frames:
                        captures.update(zip(intro_frames, capture(
                            intro_page, [title_intro_frame(intro_rows, frame, intro_page)[1]
                                         for frame in intro_frames])))
                    if quiz_frames:
                        captures.update(zip(quiz_frames, capture(video_page, [frame / fps for frame in quiz_frames])))
                    for frame in batch:
                        ffmpeg.stdin.write(captures[frame])
                    if offset and offset % (fps * 20) < chunk_size:
                        log("kinetic_prism_daily_render", frame=offset, total=frames,
                            seconds=round(time.monotonic() - started, 1))
            finally:
                if ffmpeg.stdin:
                    ffmpeg.stdin.close()
            if ffmpeg.wait() != 0:
                raise Blocked("FFmpeg could not assemble the Kinetic Prism daily review")
        temporary.replace(result)
        context.close()
        browser.close()
    return result, time.monotonic() - started


def run(edition: str, *, input_dir: Path | None = None,
        output_dir: Path | None = None, music_path: Path | None = None,
        backend: str | None = None) -> Path:
    base = ROOT / "outputs" / edition
    source = base / "editorial-preparation"
    input_dir = input_dir or base / "corridor-pilot"
    output_dir = output_dir or base / "kinetic-prism-review"
    timeline = load(input_dir / "timeline.json")
    items = timeline.get("items", [])
    bullets = load(source / "teaching_bullets.json")
    voice = input_dir / "voice.wav"
    music = music_path or input_dir / "lyria_ambient_bed_30s.wav"
    _validate_inputs(timeline, items, voice, music)
    if not TEMPLATE.is_file():
        raise Blocked("The supplied Kinetic Prism template is missing")
    if not THUMBNAIL_TEMPLATE.is_file():
        raise Blocked("The supplied SwayamPrep thumbnail template is missing")

    mcqs = stage_items(items, bullets)
    output_dir.mkdir(parents=True, exist_ok=True)
    render_timeline = dict(timeline)
    render_timeline["renderer"] = "Kinetic Prism, daily 20-question render, canvas only"
    render_timeline["question_categories"] = [row["category"] for row in mcqs]
    dump(output_dir / "timeline.json", render_timeline)
    dump(output_dir / "question_categories.json", {
        "count": len(mcqs),
        "categories": dict(Counter(row["category"] for row in mcqs)),
        "items": [{"question_id": item["questionId"], "headline": item["headline"],
                   "category": item["category"]} for item in mcqs],
    })
    shutil.copyfile(input_dir / "captions.vtt", output_dir / "captions.vtt")
    shutil.copyfile(input_dir / "answer_key.md", output_dir / "answer_key.md")
    alignment_source = input_dir / "alignment_status.json"
    if alignment_source.is_file():
        shutil.copyfile(alignment_source, output_dir / "alignment_status.json")
    summary_source = input_dir / "alignment_summary.json"
    if summary_source.is_file():
        shutil.copyfile(summary_source, output_dir / "alignment_summary.json")
    dump(output_dir / "api_usage.json", {"calls": [], "known_estimate_usd": "0",
         "actual_charge": "No API calls made for this render"})
    (output_dir / "api_usage.md").write_text(
        "# API usage\n\nNo model, TTS, or music-generation API calls were made. "
        "The render reused the saved quiz, voice track, and music file.\n",
        encoding="utf-8",
    )

    selected_backend = (backend or os.getenv("VIDEO_RENDER_BACKEND") or "local").strip().lower()
    if selected_backend == "modal":
        from .modal_renderer import render_via_modal

        chosen_thumb = select_thumbnail_questions(mcqs, count=3)
        if not chosen_thumb:
            raise Blocked("Cannot generate a dynamic thumbnail without episode questions")
        audio_filter = _prepare_mix_metadata(output_dir, render_timeline, voice, music)
        result_mp4 = output_dir / f"swayamprep_{len(render_timeline['items'])}mcq_kinetic_prism_{render_timeline['edition']}.mp4"
        run_key = f"{edition}-{len(mcqs)}-{render_timeline['frames']}-{sha(voice)[:12]}"
        bundle = {
            "page": PAGE,
            "three_js": _local_three(input_dir, output_dir),
            "intro_js": intro_engine(),
            "kinetic_js": kinetic_engine(TEMPLATE),
            "thumbnail_html": THUMBNAIL_TEMPLATE.read_text(encoding="utf-8-sig"),
            "thumbnail_payload": _thumbnail_payload(render_timeline["edition"], chosen_thumb, len(mcqs)),
            "mcqs": mcqs,
            "timeline": render_timeline,
        }
        video, render_seconds = render_via_modal(
            output_dir=output_dir, run_key=run_key, bundle=bundle,
            voice=voice, music=music, audio_filter=audio_filter, result_mp4=result_mp4,
        )
    elif selected_backend == "local":
        video, render_seconds = render_video(output_dir, render_timeline, mcqs, voice, music, input_dir)
    else:
        raise Blocked(f"Unsupported render backend: {selected_backend}")
    source_status = load(input_dir / "render_status.json") if (input_dir / "render_status.json").is_file() else {}
    alignment = load(output_dir / "alignment_status.json") if (output_dir / "alignment_status.json").is_file() else {}
    passed = sum(1 for row in alignment.values() if isinstance(row, dict) and row.get("pass_for_release"))
    unverified_reveals = [key for key, row in alignment.items() if isinstance(row, dict)
                          and row.get("role") == "reveal" and not row.get("pass_for_release")]
    summary = load(output_dir / "alignment_summary.json") if (output_dir / "alignment_summary.json").is_file() else {}
    unverified = set(summary.get("unverified", [])) if isinstance(summary.get("unverified", []), list) else set()
    if unverified:
        unverified_reveals = [row["beat_id"] for row in timeline["scenes"]
                              if row.get("kind") == "reveal" and row.get("beat_id") in unverified]
    status = {
        "edition": edition,
        "file": video.name,
        "questions": len(mcqs),
        "category_counts": dict(Counter(row["category"] for row in mcqs)),
        "frames": timeline["frames"],
        "duration_seconds": round(timeline["frames"] / FPS, 2),
        "resolution": "1920x1080",
        "fps": FPS,
        "audio": "48 kHz stereo AAC",
        "intro_cut": "hard visual cut; music gain eases to quiz level across 0.45 seconds",
        "music_gain_events": len(major_music_events(timeline)),
        "music_file": str(music),
        "voice_file": str(voice),
        "api_calls": 0,
        "alignment_verified_beats": passed or max(0, len(timeline["scenes"]) - len(unverified)),
        "alignment_total_beats": len(alignment) or len(timeline["scenes"]),
        "unverified_reveal": unverified_reveals,
        "reveal_alignment": "review_required" if unverified_reveals else "verified",
        "public_release_approved": False,
        "render_seconds": round(render_seconds, 2),
        "previous_render_alignment_status": source_status.get("reveal_alignment"),
    }
    dump(output_dir / "render_status.json", status)
    log("kinetic_prism_daily_complete", video=str(video), status=status)
    return video


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True)
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--music", type=Path, help="Reuse an existing 30-second stereo WAV; no generation occurs")
    parser.add_argument("--remix-audio", action="store_true",
                        help="Replace audio on an existing render without rerendering video frames")
    parser.add_argument("--thumbnail-only", action="store_true",
                        help="Render only thumbnail.jpg from an existing timeline without rerendering video")
    parser.add_argument("--render-backend", choices=("local", "modal"), default=None,
                        help="Render locally or dispatch shards to Modal L4 GPUs")
    args = parser.parse_args()
    if args.thumbnail_only:
        base = ROOT / "outputs" / args.date
        input_dir = args.input_dir or base / "corridor-pilot"
        output_dir = args.output_dir or base / "kinetic-prism-review"
        timeline = load(input_dir / "timeline.json")
        thumb = render_thumbnail(output_dir, args.date, timeline.get("items", []),
                                 input_dir=input_dir, total_questions=len(timeline.get("items", [])))
        print(thumb)
        return
    if args.remix_audio:
        base = ROOT / "outputs" / args.date
        input_dir = args.input_dir or base / "corridor-pilot"
        output_dir = args.output_dir or base / "kinetic-prism-review"
        music = args.music or input_dir / "lyria_ambient_bed_30s.wav"
        timeline = load(input_dir / "timeline.json")
        voice = input_dir / "voice.wav"
        _validate_inputs(timeline, timeline.get("items", []), voice, music)
        video = output_dir / f"swayamprep_20mcq_kinetic_prism_{args.date}.mp4"
        if not video.is_file():
            raise Blocked(f"Cannot remix audio; existing video is missing: {video}")
        remix_existing_audio(video, timeline, voice, music)
        mix_metadata = load(output_dir / "music_mix.json")
        mix_metadata.update({"output_audio": "48 kHz stereo AAC", "audio_repaired_without_video_rerender": True})
        dump(output_dir / "music_mix.json", mix_metadata)
        status_path = output_dir / "render_status.json"
        if status_path.is_file():
            status = load(status_path)
            status["audio"] = "48 kHz stereo AAC"
            dump(status_path, status)
        print(video)
        return
    video = run(args.date, input_dir=args.input_dir, output_dir=args.output_dir,
                music_path=args.music, backend=args.render_backend)
    print(video)


if __name__ == "__main__":
    main()
