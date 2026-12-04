"""Canvas-only Kinetic Prism review export using the pinned Nov 25 five MCQs."""

from __future__ import annotations

import argparse
from base64 import b64decode
from bisect import bisect_right
from collections import Counter
from pathlib import Path
import re
import shutil
import subprocess
import time
import wave

from dotenv import load_dotenv

from .__main__ import Store, load_workbook_keys, stdout_utf8
from .content import Blocked, dump, load
from .categories import VIDEO_ACCENTS, VIDEO_THEMES, chapter_category
from .corridor_pilot import AMBIENT, INTRO, ambient_bed, engine, get_three, validate_pilot_content
from .providers import GoogleModels, log
from .usage import Usage
from .v3 import audio_for, build_timeline, story, write_review

ROOT = Path(__file__).resolve().parents[2]
EDITION = "2026-11-25"
OLD = ROOT / "outputs" / EDITION / "corridor-pilot"
SOURCE = ROOT / "outputs" / EDITION / "editorial-preparation"
OUTPUT = ROOT / "outputs" / EDITION / "kinetic-prism-pilot"
TEMPLATE = ROOT / "swayamprep_kimi_k3_1_pro_16cat_3d_mcq_studio.html"
FPS = 30

SUMMARIES = {
    "q-eb8e969132ead1d3": "Jeddah-ର ସେହି panel-ର ମୁଖ୍ୟ ବିଷୟଟି ମନେ ପକାନ୍ତୁ।",
    "q-62718af564a90825": "204 ରନ୍‌ର ଏହି ଇନିଂସ୍‌ରେ କେଉଁ ଦଳ ସାମ୍ନାରେ ଥିଲା, ମନେ ପକାନ୍ତୁ।",
    "q-71efe9f30fc7b4c2": "New Delhi-ର Space Conclave ଆୟୋଜକ ସଂସ୍ଥାଟି ମନେ ପକାନ୍ତୁ।",
    "q-849587ea5d5984da": "Bangomunda Dhanu Yatra ବାତିଲ କରିଥିବା district administration-କୁ ମନେ ପକାନ୍ତୁ।",
    "q-eed3f7aa215b2df5": "Struvite recovery ପାଇଁ ନୂଆ ପ୍ରକ୍ରିୟାଟି କେଉଁ ସଂସ୍ଥା କଲା, ମନେ ପକାନ୍ତୁ।",
}

PAGE = """<!doctype html><meta charset="utf-8"><style>
html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#07090f}
canvas{width:100vw;height:100vh;display:block}
</style><canvas id="masterCanvas" width="1920" height="1080"></canvas>"""


def kinetic_engine(path: Path) -> str:
    html = path.read_text(encoding="utf-8-sig")
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.I | re.S)
    matches = [
        script for script in scripts
        if 'window.addEventListener("load",' in script and "masterCanvas" in script and "renderFrame" in script
    ]
    if len(matches) != 1:
        raise Blocked("Could not identify the supplied SwayamPrep 3D studio renderer")
    source = matches[0].rsplit('window.addEventListener("load",', 1)[0]
    replacements = {
        "function getSlice(time) {":
            "function getSlice(time) { if (window.__videoSlice) return window.__videoSlice(time);",
        "function totalDuration() {":
            "function totalDuration() { if (window.__outputDuration) return window.__outputDuration;",
        "function renderFrame(time) {":
            "function renderFrame(time) { if (typeof ctx.reset === 'function') ctx.reset(); else { master.width = master.width; ctx = master.getContext('2d', {alpha:false}); }",
        "processCues(slice);":
            "/* Audio is mixed from the approved soundtrack and narration timeline. */",
        "const pts=m.explanationPoints,active=Math.min(2,Math.floor(clamp((et-.5)/Math.max(1,state.explain-.8),0,.999)*3));":
            "const allPts=m.explanationPoints||['Detailed analysis loaded from JSON.'];\n"
            "          const activeAbs=slice.syncedNoteIndex!==undefined?clamp(slice.syncedNoteIndex,0,allPts.length-1):Math.min(allPts.length-1,Math.floor(clamp((et-.5)/Math.max(1,state.explain-.8),0,.999)*allPts.length));\n"
            "          const ptStart=Math.max(0,Math.min(Math.max(0,allPts.length-3),activeAbs-1));\n"
            "          const pts=allPts.slice(ptStart,ptStart+3),active=activeAbs-ptStart;",
        "c.fillText(`0${i+1}`,x+67,sy+slot/2+1);":
            "c.fillText(String(ptStart+i+1).padStart(2,'0'),x+67,sy+slot/2+1);",
        "c.fillText(ellipsize(c,m.examKey,w-245),x+184,ky+27);":
            "c.fillText(ellipsize(c,m.examKey||m.examKeyStat||m.examKeyDetail||'High-yield exam fact',w-245),x+184,ky+27);",
    }
    for before, after in replacements.items():
        if before not in source:
            raise Blocked(f"Studio template changed; could not adapt: {before[:70]}")
        source = source.replace(before, after, 1)
    bridge = (Path(__file__).parent / "renderer" / "kinetic_prism_bridge.js").read_text(encoding="utf-8")
    return source + bridge + "\n})();"


def intro_engine() -> str:
    adapter = engine(INTRO, corridor=False)
    marker = "window.videoInit = () => {"
    if marker not in adapter:
        raise Blocked("Could not configure the supplied intro renderer")
    adapter = adapter.replace(marker, marker + " state.renderWidth=1920; state.renderHeight=1080;", 1)
    draw = "window.videoDraw = (t) => renderCompositeFrame(clamp(t,0,1));"
    if draw not in adapter:
        raise Blocked("Could not reset the supplied intro canvas between frames")
    return adapter.replace(draw,
        "window.videoDraw = (t) => { if (typeof masterCtx.reset === 'function') masterCtx.reset(); renderCompositeFrame(clamp(t,0,1)); };", 1)


def load_pilot():
    previous = load(OLD / "timeline.json")
    items = previous["items"]
    scripts = load(SOURCE / "teaching_scripts.json")
    bullets = load(SOURCE / "teaching_bullets.json")
    if len(items) != 5 or set(SUMMARIES) != {row["question_id"] for row in items}:
        raise Blocked("Pinned five-question selection does not match the review summaries")
    validate_pilot_content(load(SOURCE / "quiz.json"), items, scripts, bullets)
    return items, scripts, bullets


def stage_items(items, bullets):
    questions = []
    for item in items:
        key = item["question_id"]
        category = chapter_category(item.get("category", ""), item.get("headline", ""))
        lighting = category.upper()
        answer = item["answer_en"]
        points = [row["text"] for row in bullets[key]["bullets"]]
        questions.append({"category": category, "visualTheme": VIDEO_THEMES[category],
                          "visualAccent": VIDEO_ACCENTS[category], "question": item["question_en"],
                          "options": [item["options"][letter] for letter in "ABCD"],
                          "correctIndex": "ABCD".index(item["correct_option"]),
                          "explanationPoints": points,
                          "examKey": answer if len(answer) <= 72 else item["headline"],
                          "examKeyStat": answer if len(answer) <= 26 else "VERIFIED ANSWER",
                          "examKeyDetail": answer if len(answer) > 26 else item["headline"],
                          "memoryAnchor": points[-1] if points else item["headline"],
                          "tags": [lighting, *[row["group"] for row in bullets[key]["bullets"][:2]]]})
    return questions


def title_intro_frame(intro_rows, frame, page):
    if not intro_rows:
        return "kinetic", frame / FPS
    first, last = intro_rows[0], intro_rows[-1]
    total = max(1, last["start"] + last["length"] - first["start"])
    row_index = bisect_right([r["start"] for r in intro_rows], frame) - 1
    row = intro_rows[max(0, row_index)]
    progress = (frame - row["start"]) / max(1, row["length"] - 1)
    keyframes = (0, .12, .38, .60, .74, .80, .91, 1)
    idx = min(row.get("intro_index", row_index), 6)
    value = keyframes[idx] + progress * (keyframes[idx + 1] - keyframes[idx])
    return "intro", value


def stage_row(timeline, frame):
    rows = timeline["scenes"]
    starts = [row["start"] for row in rows]
    index = max(0, bisect_right(starts, frame) - 1)
    return rows[index]


def write_review_files(directory, items, scripts, beats, report, timeline):
    write_review(directory, Store(), beats, items, None)
    timeline["renderer"] = "Kinetic Prism template; canvas only"
    dump(directory / "timeline.json", timeline)
    status = {"edition": EDITION, "questions": len(items),
              "answer_distribution": dict(Counter(row["correct_option"] for row in items)),
              "question_reading": "one exact English stem, then one concise Odia topic summary",
              "countdown_seconds": 5,
              "template": TEMPLATE.name,
              "music_source": AMBIENT.name,
              "deepseek_background_calls": 0,
              "unverified_reveal": [key for key, row in report.items()
                                    if row["role"] == "reveal" and not row["pass_for_release"]],
              "public_release_approved": False}
    dump(directory / "render_status.json", status)
    return status


def render_video(directory, timeline, items, bullets):
    from PIL import Image, ImageStat
    from playwright.sync_api import sync_playwright

    directory.mkdir(parents=True, exist_ok=True)
    fps, frames = timeline["fps"], timeline["frames"]
    music = directory / "obsidian_ambient_bed_30s.wav"
    if not music.exists():
        shutil.copyfile(OLD / "obsidian_ambient_bed_30s.wav", music)
    with wave.open(str(music), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) != (2, 2, 44100, 1_323_000):
            raise Blocked("The copied reference music bed failed its audio-format check")
    three_file = directory / "three-r128.min.js"
    if not three_file.exists() and (OLD / three_file.name).is_file():
        shutil.copyfile(OLD / three_file.name, three_file)
    three = get_three(directory)
    chrome = None
    for candidate in (Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
                      Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe")):
        if candidate.is_file():
            chrome = str(candidate)
            break
    args = ["--enable-unsafe-swiftshader"]
    if __import__("os").environ.get("VIDEO_SOFTWARE_RENDER") == "1":
        args = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
    intro_page = None
    main_page = None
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
          try { window.videoInit(); }
          finally { Math.random = random; }
        }""")
        intro_page.evaluate("() => window.__logoReady")
        main_page = context.new_page()
        main_page.set_content(PAGE)
        main_page.add_script_tag(content=three)
        main_page.add_script_tag(content=kinetic_engine(TEMPLATE))
        payload = {"mcqs": stage_items(items, bullets), "rows": timeline["scenes"], "frames": frames}
        main_page.evaluate("""payload => {
          let n = 51731; const random = Math.random;
          Math.random = () => ((n = (Math.imul(n, 1664525) + 1013904223) >>> 0) / 4294967296);
          try { window.videoInit(payload); }
          finally { Math.random = random; }
        }""", payload)
        main_page.evaluate("() => window.__logoReady")

        def capture(page, moments):
            return [b64decode(value) for value in page.evaluate(
                "times => times.map(t => { window.videoDraw(t); return document.querySelector('canvas').toDataURL('image/jpeg', .94).split(',')[1]; })",
                moments)]

        intro_length = sum(row["length"] for row in timeline["scenes"] if row["kind"] == "intro")
        checks = {"intro": 5 * FPS, "question": next(row["start"] + 3 * FPS for row in timeline["scenes"] if row["kind"] == "question"),
                  "timer": next(row["start"] + FPS for row in timeline["scenes"] if row["kind"] == "wait"),
                  "reveal": next(row["start"] + FPS for row in timeline["scenes"] if row["kind"] == "reveal"),
                  "explanation": next(row["start"] + 2 * FPS for row in timeline["scenes"] if row["kind"] == "explanation")}
        for name, frame in checks.items():
            if frame < intro_length:
                page, t = intro_page, title_intro_frame([r for r in timeline["scenes"] if r["kind"] == "intro"], frame, intro_page)[1]
            else:
                page, t = main_page, frame / FPS
            bitmap = Image.open(__import__("io").BytesIO(capture(page, [t])[0]))
            if bitmap.size != (1920, 1080) or max(ImageStat.Stat(bitmap).stddev) < 10:
                raise Blocked(f"Blank or malformed {name} preview frame")
            bitmap.save(directory / f"preview_{name}.jpg", quality=90)

        result = directory / "swayamprep_5mcq_kinetic_prism_revised.mp4"
        temporary = result.with_name(f".{result.stem}-{__import__('os').getpid()}.mp4")
        duration = frames / fps
        bed_start = max(0, duration - 2.5)
        audio_filter = (
            "[2:a]equalizer=f=1200:t=q:w=0.9:g=-3,volume=0.18,"
            "afade=t=in:st=0:d=1.4,"
            f"afade=t=out:st={bed_start:.3f}:d=2.5[bed];"
            "[bed][1:a]sidechaincompress=threshold=0.025:ratio=8:attack=18:release=450[ducked];"
            "[1:a][ducked]amix=inputs=2:duration=first:dropout_transition=0:weights='1 0.9':normalize=0,"
            "alimiter=limit=0.96[aout]"
        )
        command = ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
                   "-vcodec", "mjpeg", "-i", "pipe:0", "-i", str(directory / "voice.wav"),
                   "-stream_loop", "-1", "-i", str(music), "-filter_complex", audio_filter,
                   "-map", "0:v", "-map", "[aout]", "-frames:v", str(frames), "-c:v", "libx264",
                   "-preset", "fast", "-pix_fmt", "yuv420p", "-crf", "19", "-c:a", "aac",
                   "-b:a", "192k", "-movflags", "+faststart", str(temporary)]
        started = time.monotonic()
        with subprocess.Popen(command, stdin=subprocess.PIPE) as ffmpeg:
            try:
                rows = timeline["scenes"]
                starts = [row["start"] for row in rows]
                intro_rows = [row for row in rows if row["kind"] == "intro"]
                chunk_size = 12
                for offset in range(0, frames, chunk_size):
                    batch = list(range(offset, min(offset + chunk_size, frames)))
                    scenes = {"intro": [], "kinetic": []}
                    for frame in batch:
                        if frame < intro_length:
                            scenes["intro"].append((frame, title_intro_frame(intro_rows, frame, intro_page)[1]))
                        else:
                            scenes["kinetic"].append((frame, frame / fps))
                    captured = {}
                    if scenes["intro"]:
                        captured.update(zip((frame for frame, _ in scenes["intro"]),
                                            capture(intro_page, [t for _, t in scenes["intro"]])))
                    if scenes["kinetic"]:
                        captured.update(zip((frame for frame, _ in scenes["kinetic"]),
                                            capture(main_page, [t for _, t in scenes["kinetic"]])))
                    for frame in batch:
                        ffmpeg.stdin.write(captured[frame])
                    if offset and offset % (fps * 20) < chunk_size:
                        log("kinetic_prism_render", frame=offset, total=frames,
                            seconds=round(time.monotonic() - started, 1))
            finally:
                if ffmpeg.stdin:
                    ffmpeg.stdin.close()
            if ffmpeg.wait() != 0:
                raise Blocked("FFmpeg could not assemble the Kinetic Prism review video")
        temporary.replace(result)
        context.close()
        browser.close()
    return result, time.monotonic() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, default=ROOT / "api keys.xlsx")
    args = parser.parse_args()
    stdout_utf8()
    load_dotenv(ROOT / ".env")
    if args.workbook.is_file():
        load_workbook_keys(args.workbook)
    if not TEMPLATE.is_file() or not OLD.is_dir():
        raise SystemExit("Missing Kinetic Prism template or the saved five-question pilot")
    items, original_scripts, bullets = load_pilot()
    scripts = {key: value.copy() for key, value in original_scripts.items()}
    for key, summary in SUMMARIES.items():
        scripts[key]["paraphrase"] = summary
    beats = story(items, scripts, bullets, silent_think=False)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for cached in OLD.glob("timing-v3-*.json"):
        target = OUTPUT / cached.name
        if not target.exists():
            shutil.copyfile(cached, target)
    store = Store()
    usage = Usage(OUTPUT, store.save)
    google = GoogleModels(usage)
    report, performance = audio_for(OUTPUT, store, google, beats,
                                    old_audio=OLD, tts_gap_seconds=20)
    timeline = build_timeline(OUTPUT, EDITION, items, beats, report, glide_frames=33)
    write_review_files(OUTPUT, items, scripts, beats, report, timeline)
    status = load(OUTPUT / "render_status.json") | performance
    dump(OUTPUT / "render_status.json", status)
    video, seconds = render_video(OUTPUT, timeline, items, bullets)
    status.update({"file": video.name, "frames": timeline["frames"],
                   "duration_seconds": round(timeline["frames"] / FPS, 2),
                   "render_seconds": round(seconds, 2),
                   "resolution": "1920x1080", "fps": FPS,
                   "reveal_alignment": "review_required", "public_release_approved": False})
    dump(OUTPUT / "render_status.json", status)
    usage.write_summary()
    log("kinetic_prism_pilot_complete", video=str(video), status=status)
    print(video)


if __name__ == "__main__":
    main()
