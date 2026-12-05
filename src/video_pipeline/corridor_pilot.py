"""Audio-driven, canvas-only export of the supplied intro and quiz studio."""
from __future__ import annotations

import argparse
from base64 import b64decode
from bisect import bisect_right
from decimal import Decimal
import io
import os
from pathlib import Path
import re
import subprocess
import threading
from time import monotonic
import wave

import requests
from dotenv import load_dotenv

from .__main__ import Store, load_workbook_keys, stdout_utf8
from .audio import RATE, write_wav
from .content import Blocked, dates, dump, load, normalize, read_articles, sha
from .categories import chapter_category
from .gmail_access import ROOT
from .lesson import check_media
from .preparation import Ledger, cache_at
from .providers import DeepSeek, GoogleModels, log
from .teaching import teaching_inputs
from .v3 import audio_for, build_timeline, story, write_review
from .v3_content import SCENE_PROMPT, parse_scene, validate_bullets, validate_script

HERE = Path(__file__).resolve().parent
INTRO = ROOT / "intro code.html"
CORRIDOR = ROOT / "swayamprep_20_station_corridor_3d_mcq_studio.html"
THREE = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"
AMBIENT = ROOT / "swayamprep_kinetic_prism_3d_mcq_studio_obsidian_ambient_edition.html"
FPS = 30
MOTION_RATE = 15
TTS_GAP_SECONDS = float(os.getenv("VIDEO_TTS_GAP_SECONDS", "0"))
TTS_PARALLEL = int(os.getenv("VIDEO_TTS_PARALLEL", "5"))
TTS_RPM = int(os.getenv("VIDEO_TTS_RPM", "10"))
TTS_WAVE_GAP_SECONDS = float(os.getenv("VIDEO_TTS_WAVE_GAP_SECONDS", "8"))


def engine(path, *, corridor):
    html = path.read_text(encoding="utf-8-sig")
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.I | re.S)
    matching = [s for s in scripts if "window.onload = function () {" in s and "masterCanvas" in s]
    if len(matching) != 1:
        raise Blocked(f"Cannot identify animation engine in {path.name}")
    source = matching[0].rsplit("window.onload = function () {", 1)[0]
    if not corridor:
        return source + """
window.videoInit = () => {
  masterCanvas = document.getElementById('masterCanvas');
  masterCtx = masterCanvas.getContext('2d');
  initThreeScene();
};
window.videoDraw = (t) => renderCompositeFrame(clamp(t,0,1));
})();"""
    replacements = {
        "function getTimelineSlice(globalTime) {": "function getTimelineSlice(globalTime) { if (timelineSlice) return timelineSlice;",
        "function getActiveBriefingBullet(slice) {": "function getActiveBriefingBullet(slice) { if ('syncedBullet' in slice) return slice.syncedBullet;",
        "globalTimeSec / getTotalDuration()": "globalTimeSec * 30 / outputFrames",
        "const pEnter = easeOutCubic(invLerp(0.42 + pi * 0.16, 0.92 + pi * 0.16, bTime));":
            "const pEnter = slice.bulletEntries?.[pi] ?? 0;",
        "`0${pi + 1}`": "String(pi + 1 + (slice.numberOffset || 0)).padStart(2, '0')",
        "(timerActive ? 1 : slice.phase === 'reveal' ? 1 - smoothstep(0, 0.25, revealP) : 0)": "(timerActive ? 1 : 0)",
        "arrive: 'DOCKING'": "arrive: 'QUESTION'",
        "const embX = rx - 196": "const embX = rx - 224",
        "ctx.fillText(statStr, sx + 32, sy + 148);": "ctx.fillText(statStr, sx + 32, sy + 148, sideW - 64);",
        "const stageW = 1480;": "const stageW = 1600;",
        "morph = easeInOutQuart(invLerp(0.0, 0.82, slice.phaseTime));": "morph = 1;",
        "const qAlpha = clamp(arriveP * 3.2, 0, 1) * exitAlpha;":
            "const qAlpha = clamp(arriveP * 3.2, 0, 1) * (1 - morph) * exitAlpha;",
        "const compAlpha = smoothstep(0.42, 0.84, morph);": "const compAlpha = 0;",
        "let alpha = clamp(cT * 2.5, 0, 1) * exitAlpha;":
            "let alpha = clamp(cT * 2.5, 0, 1) * exitAlpha * (isBriefOrGlide ? 0 : 1);",
        "const mainW = 918;": "const mainW = stageW * 0.72;",
        "const sAlpha = clamp(invLerp(0.28, 0.58, bTime), 0, 1) * exitAlpha;": "const sAlpha = 0;",
    }
    for before, after in replacements.items():
        if before not in source:
            raise Blocked(f"Corridor template has changed: {before}")
        source = source.replace(before, after, 1)
    presentation = {
        "fillTop: 'rgba(13, 21, 46, 0.84)'": "fillTop: 'rgba(13, 21, 46, 0.78)'",
        "fillBot: 'rgba(6, 10, 24, 0.92)'": "fillBot: 'rgba(6, 10, 24, 0.88)'",
        ": 'rgba(13, 21, 46, 0.82)'": ": 'rgba(13, 21, 46, 0.76)'",
        ": 'rgba(6, 10, 24, 0.91)'": ": 'rgba(6, 10, 24, 0.86)'",
        "fillTop: 'rgba(13, 21, 46, 0.86)'": "fillTop: 'rgba(13, 21, 46, 0.78)'",
        "fillBot: 'rgba(6, 10, 24, 0.94)'": "fillBot: 'rgba(6, 10, 24, 0.88)'",
        "fillBot: 'rgba(5, 8, 22, 0.92)'": "fillBot: 'rgba(5, 8, 22, 0.88)'",
        "fillStyle = 'rgba(15, 23, 42, 0.48)'": "fillStyle = 'rgba(15, 23, 42, 0.72)'",
        "const slide = (1 - pEnter) * 18;": "const slide = (1 - pEnter) * 18;\n              const pulse = 0.5 + 0.5 * Math.sin(bTime * 5.8);\n              if (isFocus) { ctx.translate(mx + mainW / 2, sy + slide + slotH / 2); ctx.scale(1 + pulse * 0.018, 1 + pulse * 0.018); ctx.translate(-(mx + mainW / 2), -(sy + slide + slotH / 2)); }",
        "ag.addColorStop(0, 'rgba(245, 185, 66, 0.14)');": "ag.addColorStop(0, 'rgba(244, 63, 94, 0.34)');",
        "ag.addColorStop(1, 'rgba(16, 185, 129, 0.08)');": "ag.addColorStop(1, 'rgba(190, 24, 49, 0.22)');",
        "ctx.strokeStyle = 'rgba(245, 185, 66, 0.46)';\n                ctx.lineWidth = 1.4;": "ctx.strokeStyle = 'rgba(255, 66, 92, 0.92)';\n                ctx.lineWidth = 2.2;",
        "ctx.shadowColor = 'rgba(245, 185, 66, 0.85)';\n                ctx.shadowBlur = 10;": "ctx.shadowColor = 'rgba(255, 55, 78, 0.96)';\n                ctx.shadowBlur = 14 + pulse * 18;",
        "ctx.fillStyle = '#f5b942';\n                ctx.fill();\n                ctx.shadowBlur = 0;": "ctx.fillStyle = '#ff4057';\n                ctx.fill();\n                ctx.shadowBlur = 0;",
        "ctx.fillStyle = isFocus ? '#f5b942' : isPast ? 'rgba(16, 185, 129, 0.24)' : 'rgba(30, 41, 59, 0.88)';": "ctx.fillStyle = isFocus ? '#ff4057' : isPast ? 'rgba(16, 185, 129, 0.24)' : 'rgba(30, 41, 59, 0.94)';",
        "ctx.fillStyle = isFocus ? '#050816' : isPast ? '#34d399' : '#64748b';": "ctx.fillStyle = isFocus ? '#ffffff' : isPast ? '#34d399' : '#64748b';",
    }
    for before, after in presentation.items():
        if before not in source:
            raise Blocked(f"Corridor presentation rule changed: {before[:72]}")
        source = source.replace(before, after)
    return source + (HERE / "renderer" / "corridor_bridge.js").read_text(encoding="utf-8") + "\n})();"


def category(title, headline):
    return chapter_category(title, headline)


def station_items(items, bullets):
    stations = []
    for row in items:
        key = row["question_id"]
        answer = row["answer_en"]
        label = category(row["category"],row["headline"])
        points = [b["text"] for b in bullets[key]["bullets"]]
        tags = ["Important Days" if chapter_category(row["category"], row["headline"]) == "Important Days" else label]
        tags.extend(list(dict.fromkeys(re.findall(r"\b[A-Z]{2,7}\b", " ".join(points))))[:2])
        stations.append({"category":label,
                         "question":row["question_en"], "options":[row["options"][key] for key in "ABCD"],
                         "correctIndex":"ABCD".index(row["correct_option"]),
                         "explanationPoints":points,
                         "examKeyStat":answer if len(answer) <= 26 else "Correct answer",
                         "examKeyDetail":answer if len(answer) > 26 else row["headline"], "tags":tags})
    return stations


def choose_items(quiz, limit):
    if len(quiz) < limit:
        raise Blocked(f"The verified quiz has {len(quiz)} questions; the pilot requested {limit}")
    picked, topics, letters = [], set(), set()
    pending = list(quiz)
    while len(picked) < limit:
        def priority(row):
            return (not picked and chapter_category(row["category"], row["headline"]) == "Important Days",
                    row["correct_option"] not in letters,
                    category(row["category"],row["headline"]) not in topics)
        row = max(pending, key=priority)
        picked.append(row)
        pending.remove(row)
        letters.add(row["correct_option"])
        topics.add(category(row["category"],row["headline"]))
    return picked


def selected_items(quiz, limit, previous_ids=()):
    previous_ids = list(previous_ids)
    if not previous_ids:
        return choose_items(quiz, limit)
    if len(previous_ids) != limit or len(set(previous_ids)) != limit:
        raise Blocked("The saved five-question selection is incomplete or duplicated")
    by_id = {row.get("question_id"): row for row in quiz}
    missing = [key for key in previous_ids if key not in by_id]
    if missing:
        raise Blocked("The saved pilot selection no longer matches the approved quiz")
    return [by_id[key] for key in previous_ids]


def answer_supported_by_news(answer, headline, facts):
    answer = normalize(answer)
    current_news = [headline, *(text for fact_id, text in facts.items() if fact_id.startswith("p"))]
    return bool(answer) and any(answer in normalize(text) for text in current_news)


def validate_pilot_content(quiz, items, scripts, bullets):
    from collections import Counter

    selected_ids = [row.get("question_id") for row in items]
    if not items or len(items) > 20 or len(set(selected_ids)) != len(items):
        raise Blocked("The episode must contain up to twenty distinct approved MCQs")
    important = {row["question_id"] for row in quiz
                 if chapter_category(row.get("category", ""), row.get("headline", "")) == "Important Days"}
    if important and not important.intersection(selected_ids):
        raise Blocked("The digest has an Important Days MCQ, but it is missing from the saved pilot")
    letters = Counter(row.get("correct_option") for row in items)
    if set(letters) - set("ABCD") or max(letters.values()) - min(letters.get(k, 0) for k in "ABCD") > 1:
        raise Blocked("The selected MCQ answers are not balanced across A-D")
    for item in items:
        key = item["question_id"]
        options = item.get("options")
        if (not isinstance(options, dict) or set(options) != set("ABCD") or
                len({normalize(v) for v in options.values() if isinstance(v, str)}) != 4 or
                item.get("correct_option") not in options or options[item["correct_option"]] != item.get("answer_en") or
                not item.get("explanation_en") or not item.get("evidence")):
            raise Blocked(f"MCQ validation failed for {key}")
        if not answer_supported_by_news(item["answer_en"], item["headline"], item.get("facts", {})):
            raise Blocked(f"The answer for {key} is not supported by its current-news pointers")
        try:
            approved = validate_bullets(bullets[key], item["facts"])
            validate_script(scripts[key], item, approved["bullets"])
        except (KeyError, TypeError, ValueError) as exc:
            raise Blocked(f"Odia script/bullet validation failed for {key}: {exc}") from None


class PictureTiming:
    def __init__(self, timeline, question_count):
        self.duration = timeline["frames"]
        self.scenes = timeline["scenes"]
        self.starts = [s["start"] for s in self.scenes]
        self.intro = [s for s in self.scenes if s["kind"] == "intro"]
        self.intro_length = sum(s["length"] for s in self.intro)
        self.starts_by_item = [next(s["start"] for s in self.scenes if s["item"] == i) for i in range(question_count)]
        self.waits = [next(s for s in self.scenes if s["kind"] == "wait" and s["item"] == i)
                      for i in range(question_count)]
        self.briefings = [[s["bullet_at"] for s in self.scenes if s["kind"] == "explanation" and s["item"] == i]
                          for i in range(question_count)]
        self.teach_starts = [next(s["start"] for s in self.scenes if s["kind"] == "explanation" and s["item"] == i)
                             for i in range(question_count)]
        self.ends = [max(s["start"] + s["length"] for s in self.scenes if s["item"] == i)
                     for i in range(question_count)]
        self.unverified_reveal_ids = [s.get("beat_id", f"reveal-{s.get('item')}") for s in self.scenes
                                      if s["kind"] == "reveal" and
                                      ("reveal_at" not in s or not s.get("reveal_verified", False))]
        self.boundaries = set(self.starts) | {i for row in self.briefings for i in row} | {
            s["reveal_at"] for s in self.scenes if "reveal_at" in s}

    def stride(self, frame):
        scene = self.scenes[bisect_right(self.starts,frame)-1]
        kind, item = scene["kind"],scene["item"]
        if kind == "explanation":
            return 3  # Sustained prop motion behind the teaching board.
        if kind in ("question","paraphrase") and frame >= self.starts_by_item[item]+FPS:
            return 5  # Mostly stationary while the text is being read.
        return FPS // MOTION_RATE

    def at(self, frame):
        if frame < self.intro_length:
            if len(self.intro) == 7:
                chapter = bisect_right(self.starts,frame)-1
                span = self.intro[chapter]
                keyframes = (0,.12,.38,.60,.74,.80,.91,1)
                progress = (frame-span["start"]) / max(1,span["length"]-1)
                return "intro", keyframes[chapter]+progress*(keyframes[chapter+1]-keyframes[chapter])
            return "intro", frame / max(1,self.intro_length-1)
        scene = self.scenes[bisect_right(self.starts, frame)-1]
        station = scene["item"]
        kind = scene["kind"]
        active = -1
        if station is None:
            station = len(self.waits) - 1
            phase, start, length = "end", scene["start"], scene["length"]
        elif kind == "wait":
            phase, start, length = "timer", scene["start"], scene["length"]
        elif kind == "reveal" and frame >= scene.get("reveal_at", scene["start"]):
            phase, start = "reveal", scene.get("reveal_at", scene["start"])
            length = scene["start"] + scene["length"] - start
        elif kind == "explanation":
            phase, start = "briefing", self.teach_starts[station]
            length = self.ends[station] - start
            active = bisect_right(self.briefings[station],frame)-1
        elif kind == "glide":
            phase, start, length = "glide", scene["start"], scene["length"]
        else:
            phase, start = "arrive", self.starts_by_item[station]
            length = min(FPS, max(1,self.waits[station]["start"]-start))
        return "corridor", {"frame":frame,"station":station,"phase":phase,"offset":frame-start,
                            "phaseStart":start,"length":length,"active":active,"fps":FPS}


def moving_objects(directory, items, bullets, ledger):
    seek = DeepSeek(ledger)
    prompt = SCENE_PROMPT.replace("one original Three.js background animation", "one isolated moving 3D object")
    prompt += (" Never design a background, environment, text, floor, camera or complete scene. "
               "Use 4-12 parts around origin for a single coherent exhibit, like one satellite or one chart. "
               "Economics data plots must be abstract: no values, labels, or implied factual trend.")
    recipes = []
    for offset in range(0, len(items), 4):
        batch = items[offset:offset + 4]
        payload = [{"question_id":q["question_id"],"headline":q["headline"],
                    "theme":bullets[q["question_id"]]["theme"]} for q in batch]

        def ask():
            ledger.reserve("scene_deepseek", "0.03")
            seek.credit(Decimal("0.03"))
            return seek.json(prompt, {"items":payload}, stage="scene_deepseek", max_tokens=12000)

        batch_no = offset // 4 + 1
        log("scene_batch_start", batch=batch_no, count=len(batch))
        raw = cache_at(directory, f"station_objects_{batch_no:02d}", [prompt,payload], ask)
        by_id = {r.get("question_id"):r.get("code") for r in raw.get("scenes",[]) if isinstance(r,dict)}
        for item in batch:
            try:
                recipe = parse_object(by_id.get(item["question_id"]))
            except (ValueError, TypeError):
                raise Blocked(f"DeepSeek 3D object validation failed for {item['question_id']}") from None
            if len(recipe) < 4:
                raise Blocked(f"DeepSeek omitted the 3D object for {item['question_id']}; refusing a flat fallback")
            recipes.append(recipe)
    dump(directory / "station_objects.json", recipes)
    return recipes


def parse_object(code):
    # A missing final semicolon is harmless; every literal is still validated.
    if isinstance(code,str) and code.rstrip().endswith("})"):
        code = code.rstrip() + ";"
    return parse_scene(code)


def get_three(directory):
    file = directory / "three-r128.min.js"
    if not file.is_file():
        response = requests.get(THREE, timeout=40)
        response.raise_for_status()
        if len(response.content) > 2_000_000 or b"REVISION" not in response.content:
            raise Blocked("Unexpected Three.js runtime")
        file.write_bytes(response.content)
    return file.read_text(encoding="utf-8")


def ambient_bed(directory):
    """Render the exact 30-second music bed from the supplied studio HTML."""
    path = directory / "obsidian_ambient_bed_30s.wav"

    def valid(candidate):
        try:
            with wave.open(str(candidate), "rb") as sound:
                return (sound.getnchannels() == 2 and sound.getsampwidth() == 2 and
                        sound.getframerate() == 44100 and sound.getnframes() == 44100 * 30)
        except (OSError, wave.Error):
            return False

    if valid(path):
        return path
    if not AMBIENT.is_file():
        raise Blocked(f"Ambient music reference is missing: {AMBIENT.name}")

    from playwright.sync_api import sync_playwright

    temporary = path.with_name(f".{path.stem}-{os.getpid()}.wav")
    chrome = os.getenv("VIDEO_CHROME")
    if not chrome and (installed := Path("C:/Program Files/Google/Chrome/Application/chrome.exe")).is_file():
        chrome = str(installed)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome, headless=True,
                                     args=["--autoplay-policy=no-user-gesture-required"])
        context = browser.new_context(accept_downloads=True)
        context.route("https://**/*", lambda route: route.abort())
        context.route("http://**/*", lambda route: route.abort())
        page = context.new_page()
        try:
            page.goto(AMBIENT.as_uri(), wait_until="load", timeout=90000)
            with page.expect_download(timeout=120000) as pending:
                page.locator("#btnExportWav").click(timeout=30000)
            pending.value.save_as(str(temporary))
        except Exception as exc:
            raise Blocked(f"Could not export the reference studio's ambient music: {type(exc).__name__}") from None
        finally:
            context.close()
            browser.close()
    if not valid(temporary):
        temporary.unlink(missing_ok=True)
        raise Blocked("The reference studio did not produce a valid 30-second stereo WAV")
    temporary.replace(path)
    return path


PAGE = '<meta charset="utf-8"><style>body{margin:0;background:#050816;overflow:hidden}canvas{width:100vw;height:100vh;display:block}</style><canvas id="masterCanvas" width="1280" height="720"></canvas>'
DRAW = """frames => frames.map(t => { window.videoDraw(t); return document.querySelector('canvas').toDataURL('image/jpeg', .92).split(',')[1]; })"""


def render(directory, timeline, items, bullets, recipes, *, still_only=False, music_path=None):
    from playwright.sync_api import sync_playwright
    from PIL import Image, ImageChops, ImageStat

    timing = PictureTiming(timeline, len(items))
    three = get_three(directory)
    music = None if still_only else (Path(music_path).resolve() if music_path else ambient_bed(directory))
    if music is not None and not music.is_file():
        raise Blocked(f"Music track not found: {music}")
    chrome = os.getenv("VIDEO_CHROME")
    if not chrome and (installed := Path("C:/Program Files/Google/Chrome/Application/chrome.exe")).is_file():
        chrome = str(installed)
    gpu = (["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
           if os.getenv("VIDEO_SOFTWARE_RENDER") == "1" else ["--enable-unsafe-swiftshader"])
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome, headless=True,args=gpu)
        context = browser.new_context(viewport={"width":1280,"height":720})
        context.route("**/*", lambda route: route.abort())
        def setup(path, corridor):
            page = context.new_page()
            page.set_content(PAGE)
            page.add_script_tag(content=three)
            page.add_script_tag(content=engine(path,corridor=corridor))
            initializer = {"items":station_items(items,bullets),"recipes":recipes,
                           "briefings":timing.briefings,"frames":timing.duration} if corridor else None
            page.evaluate("""payload => {
               let n = 12345; const previous = Math.random;
               Math.random = () => ((n = (Math.imul(n,1664525)+1013904223)>>>0)/4294967296);
               try { window.videoInit(payload); } finally {Math.random=previous;}
            }""", initializer)
            return page
        scenes = {"intro":setup(INTRO,False),"corridor":setup(CORRIDOR,True)}
        def capture(name, moments):
            return [b64decode(x) for x in scenes[name].evaluate(DRAW,moments)]
        start0 = timing.starts_by_item[0]
        stills = {"intro":max(0,timing.intro_length//2),
                  "question":min(start0+76,timing.waits[0]["start"]-1),
                  "timer":timing.waits[0]["start"]+FPS,
                  "reveal":next(s.get("reveal_at",s["start"])+9 for s in timing.scenes if s["kind"] == "reveal"),
                  "explanation":timing.briefings[0][0]+15}
        for name,frame in stills.items():
            where, payload = timing.at(min(frame,timing.duration-1))
            picture = capture(where,[payload])[0]
            bitmap = Image.open(io.BytesIO(picture))
            if bitmap.size != (1280,720) or max(ImageStat.Stat(bitmap).stddev) < 10:
                raise Blocked(f"Blank or incorrectly sized {name} canvas")
            (directory / f"preview_{name}.jpg").write_bytes(picture)
        first,last = [Image.open(io.BytesIO(x)) for x in capture("intro",[.22,.72])]
        if max(ImageStat.Stat(ImageChops.difference(first,last)).mean) < 2:
            raise Blocked("Intro canvas did not animate")
        if still_only:
            return
        result = directory / "corridor_pilot_revised.mp4"
        video = directory / f".corridor_pilot_revised-{os.getpid()}.mp4"
        tick = FPS // MOTION_RATE
        duration = timing.duration / FPS
        audio_filter = (
            "[2:a]equalizer=f=1200:t=q:w=0.9:g=-3,volume=0.18,"
            "afade=t=in:st=0:d=1.5,"
            f"afade=t=out:st={max(0, duration - 3):.3f}:d=3[bed];"
            "[bed][1:a]sidechaincompress=threshold=0.025:ratio=8:attack=18:release=450[ducked];"
            "[1:a][ducked]amix=inputs=2:duration=first:dropout_transition=0:"
            "weights='1 0.9':normalize=0,alimiter=limit=0.96[aout]"
        )
        command = ["ffmpeg","-y","-loglevel","error","-f","image2pipe","-framerate",str(FPS),
                   "-vcodec","mjpeg","-i","pipe:0","-i",str(directory/"voice.wav"),
                   "-stream_loop","-1","-i",str(music),"-filter_complex",audio_filter,
                   "-map","0:v","-map","[aout]",
                   "-frames:v",str(timing.duration),"-c:v","libx264","-preset","veryfast",
                   "-pix_fmt","yuv420p","-crf","20","-c:a","aac","-b:a","160k","-movflags","+faststart",str(video)]
        start = monotonic()
        with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
            try:
                last_frame = None
                for offset in range(0,timing.duration,tick*12):
                    interval = range(offset,min(offset+tick*12,timing.duration))
                    pending = [(i,*timing.at(i)) for i in interval if i%timing.stride(i) == 0 or i in timing.boundaries]
                    images = {}
                    while pending:
                        where = pending[0][1]
                        end = next((i for i,r in enumerate(pending) if r[1]!=where),len(pending))
                        images.update(zip((r[0] for r in pending[:end]),capture(where,[r[2] for r in pending[:end]])))
                        pending = pending[end:]
                    for i in interval:
                        last_frame = images.get(i,last_frame)
                        encoder.stdin.write(last_frame)
                    if offset % (tick*12*12) == 0:
                        log("corridor_render", frame=offset, total=timing.duration, seconds=round(monotonic()-start,1))
            finally:
                encoder.stdin.close()
            if encoder.wait() != 0:
                raise Blocked("FFmpeg corridor render failed")
        video.replace(result)
        check_media(result,timing.duration)
        dump(directory/"render_status.json",{"file":result.name,"music":music.name,
             "music_source":str(music),
             "audio_mix":"voice-safe sidechain ducking","frames":timing.duration,"intro_frames":timing.intro_length,
             "intro_to_quiz":"hard cut","unverified_reveal":timing.unverified_reveal_ids,
             "reveal_alignment":"review_required" if timing.unverified_reveal_ids else "verified",
             "public_release_approved":False,"questions":len(items),"render_seconds":round(monotonic()-start,2)})


def run(edition, limit, cap, *, still_only=False, render_only=False, music_path=None,
        kinetic_only=False, checkpoint_store=None):
    prepared = ROOT / "outputs" / edition / "editorial-preparation"
    if not (prepared/"preparation_complete.json").is_file():
        raise Blocked("Run today's verified digest, quiz and script preparation first")
    directory = ROOT / "outputs" / edition / "corridor-pilot"
    directory.mkdir(parents=True,exist_ok=True)
    prior_timeline = directory / "timeline.json"
    if render_only and not prior_timeline.is_file():
        raise Blocked("Render-only needs an existing saved episode timeline")
    quiz = load(prepared / "quiz.json")
    prior_ids = ([row.get("question_id") for row in load(prior_timeline).get("items", [])]
                 if prior_timeline.is_file() else [])
    if prior_ids and len(prior_ids) != limit:
        if render_only:
            raise Blocked("Render-only limit does not match the saved episode timeline")
        log("episode_selection_rebuilt", previous_count=len(prior_ids), requested_count=limit)
        prior_ids = []
    picked = selected_items(quiz, limit, prior_ids)
    articles = read_articles((prepared/"grand_master_final_verified.md").read_text(encoding="utf-8"))
    items = teaching_inputs(picked,articles)
    bullets = load(prepared/"teaching_bullets.json")
    scripts = load(prepared/"teaching_scripts.json")
    validate_pilot_content(quiz, items, scripts, bullets)
    ledger = Ledger(directory,cap)
    if render_only:
        class CachedGoogle:
            voice = os.getenv("VIDEO_VOICE") or "voice_wnvvhqox5fm1"

            @staticmethod
            def speech(*args, **kwargs):
                raise Blocked("Render-only cannot find a saved narration clip; no model call was made")

        google = CachedGoogle()
    else:
        google = GoogleModels(ledger)
    intro_lines, outro_text = None, None
    intro_file = prepared / "daily_intro.json"
    if intro_file.is_file():
        intro_data = load(intro_file)
        intro_lines = [(row["label"], row["speech"]) for row in intro_data.get("intro", [])] or None
        outro_text = intro_data.get("outro") or None
    beats = story(items, scripts, bullets, silent_think=False,
                  intro_lines=intro_lines, outro_text=outro_text, include_bridge=True)
    for beat in beats:
        if beat["role"] == "reveal":
            item = items[beat["item"]]
            beat["speech_text"] = f"{item['correct_option']}. {item['answer_en']}."
            beat["answer_starts_clip"] = True
            beat["style"] += "; clearly pronounce the isolated opening option letter, then read the answer"
    store = checkpoint_store or Store()
    write_review(directory,store,beats,items,None)
    # Scope the reserve to the actual clip; cache hits incur no model call.
    if not render_only:
        original = google.speech
        reserve_lock = threading.Lock()
        def speech(texts,role,*,delivery=None):
            with reserve_lock:
                ledger.reserve("tts","0.025")
            return original(texts,role,delivery=delivery)
        google.speech = speech
    report, performance = audio_for(
        directory, store, google, beats,
        tts_gap_seconds=TTS_GAP_SECONDS,
        tts_parallel=TTS_PARALLEL,
        tts_rpm=TTS_RPM,
        tts_wave_gap_seconds=TTS_WAVE_GAP_SECONDS,
    )
    timeline = build_timeline(directory,edition,items,beats,report,glide_frames=36)
    dump(directory/"alignment_summary.json",performance | {"unverified":[k for k,row in report.items() if not row["pass_for_release"]]})
    dump(directory/"timeline.json", timeline)
    store.save(directory/"timeline.json")
    store.save(directory/"alignment_summary.json")
    if kinetic_only:
        music = Path(music_path).resolve() if music_path else directory/"obsidian_ambient_bed_30s.wav"
        if not store.restore(music, media=True):
            ambient_bed(directory)
            if music.name != "obsidian_ambient_bed_30s.wav":
                shutil.copyfile(directory/"obsidian_ambient_bed_30s.wav", music)
            store.save(music, media=True)
        log("kinetic_prism_inputs_ready", edition=edition, questions=len(items),
            timeline=str(directory/"timeline.json"), music=music.name)
        return
    if render_only:
        if not (directory / "station_objects.json").is_file():
            raise Blocked("Render-only needs the saved DeepSeek object recipes")
        recipes = load(directory / "station_objects.json")
    else:
        recipes = moving_objects(directory,items,bullets,ledger)
    render(directory,timeline,items,bullets,recipes,still_only=still_only,music_path=music_path)


def main():
    stdout_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date",required=True)
    parser.add_argument("--limit",type=int,choices=range(1,21),default=20)
    parser.add_argument("--music",help="Use a supplied instrumental WAV/MP3 instead of the reference HTML music bed")
    parser.add_argument("--max-estimated-usd",type=Decimal,help="Optional estimate limit; unset means report only")
    parser.add_argument("--still-only",action="store_true")
    parser.add_argument("--render-only",action="store_true",help="Reuse completed narration, timing and 3D objects")
    parser.add_argument("--kinetic-only",action="store_true",help="Prepare narration and timeline for the Kinetic Prism renderer")
    args = parser.parse_args()
    dates(args.date)
    load_dotenv(ROOT/".env")
    if (path := ROOT/"api keys.xlsx").is_file():
        load_workbook_keys(path)
    try:
        run(args.date,args.limit,args.max_estimated_usd,still_only=args.still_only,
            render_only=args.render_only,music_path=args.music,kinetic_only=args.kinetic_only)
    except Blocked as exc:
        log("corridor_blocked",reason=str(exc))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
