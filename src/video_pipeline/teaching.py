from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit
import wave

from .audio import FPS, RATE, SAMPLES_PER_FRAME, make_captions, read_wav
from .content import Blocked, contains, dump, load, normalize, sha
from .providers import log
from .teaching_prompt import END, OPENING, PROMPT, START, STYLES, TELEGRAM
from .word_timing import align_transcript, tokens

TEMPLATES = {"distance", "timeline", "process", "comparison", "location", "institution", "board"}
GROUPS = {"p": "Today's news", "b": "Background", "s": "Static GK"}
CONTROL = re.compile(r"[<>\[\]]|^[a-z _-]{2,25}:", re.I)
ODIA = re.compile(r"[\u0b05-\u0b39]")
DISTINCT = ("teaser", "paraphrase", "think")
THINK_CUES = ("ଆଚ୍ଛା, ଉତ୍ତରଟା ଥରେ ଭାବି ଦେଖନ୍ତୁ।", "ଏଇ options ଭିତରୁ କୋଉଟା ଠିକ୍ ଲାଗୁଛି?",
              "ନିଜ ମନରେ ଗୋଟେ option ବାଛନ୍ତୁ।", "ଦେଖିବା, ଆପଣ କୋଉଟା ବାଛୁଛନ୍ତି।",
              "ଉତ୍ତର ଦେଖିବା ଆଗରୁ ନିଜେ ଚେଷ୍ଟା କରନ୍ତୁ।")


def unique(lines):
    seen = set()
    for line in lines:
        key = normalize(line)
        if key and key not in seen:
            seen.add(key)
            yield line


def context_fragments(lines):
    for line in lines:
        yield from (p.strip() for p in re.split(r";\s+|(?<![A-Z])\.\s+(?=[A-Z])", line) if p.strip())


def teaching_inputs(quiz, articles):
    enriched = []
    for item in quiz:
        article = articles[item["article_id"]]
        facts = {f"p{i}": text for i, text in enumerate(unique(item["pointers"].values()), 1)}
        for prefix, lines in (("b", article.background), ("s", article.static)):
            for i, text in enumerate(unique(context_fragments(lines)), 1):
                if i > 16:
                    break
                facts[f"{prefix}{i}"] = text
        enriched.append(item | {"facts": facts})
    return enriched


def valid_speech(text, max_chars):
    return (isinstance(text, str) and 2 <= len(text.split()) and len(text) <= max_chars
            and ODIA.search(text) and not CONTROL.search(text))


def safe_label(label, facts):
    if (isinstance(label, str) and len(label) <= 85 and label.strip() and
            any(contains(normalize(fact), normalize(label)) for fact in facts)):
        return label.strip()
    words = facts[0].split()
    result = []
    for word in words:
        if len(" ".join([*result, word])) > 84:
            break
        result.append(word)
    return " ".join(result) + ("…" if len(result) < len(words) else "")


def validate_item(raw, item, used):
    if not isinstance(raw, dict) or raw.get("question_id") != item["question_id"]:
        return None, "Missing or mismatched question"
    facts = item["facts"]
    cues = {}
    for role in (*DISTINCT, "bridge"):
        cue = raw.get(role)
        if not valid_speech(cue, 215 if role == "paraphrase" else 135):
            return None, f"Invalid {role} speech"
        key = normalize(cue)
        if role in DISTINCT and (key in used or key in {normalize(x) for x in cues.values()}):
            return None, f"Repeated {role} cue"
        if role in DISTINCT and any(contains(key, normalize(option)) for option in item["options"].values()
                                     if len(normalize(option)) >= 3):
            return None, f"An option leaked into {role}"
        if role == "think" and re.search(r"\d|\b(seconds?|minutes?)\b|ସେକେଣ୍ଡ|ମିନିଟ", key):
            options = [line for line in THINK_CUES if normalize(line) not in used]
            if not options:
                return None, "The thinking cue must not announce a duration"
            cue = options[0]
        cues[role] = cue.strip()
    supplied = raw.get("teaching")
    if not isinstance(supplied, list) or not 1 <= len(supplied) <= 24:
        return None, "No usable teaching beats"
    taught, context, groups, last_order = [], set(), set(), -1
    for block in supplied:
        if not isinstance(block, dict) or not valid_speech(block.get("speech"), 300):
            return None, "A teaching block is missing or too long"
        refs = block.get("facts")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r in facts for r in refs):
            return None, "Unknown digest fact"
        kinds = {r[0] for r in refs}
        if len(kinds) != 1:
            return None, "A block mixes news, background and static GK"
        kind = next(iter(kinds))
        order = list(GROUPS).index(kind)
        reminder = order < last_order and block is supplied[-1] and set(refs) <= groups
        if order < last_order and not reminder:
            return None, "Teaching goes back to an earlier section"
        last_order = max(order, last_order)
        context.update(r for r in refs if not r.startswith("p"))
        groups.update(refs)
        source = [facts[r] for r in refs]
        spoken = block["speech"].strip()
        def numbers(value):
            return {number.replace(",", "") for number in re.findall(r"\d+(?:[.,]\d+)*", value)}
        used_numbers = numbers(spoken)
        source_numbers = numbers(" ".join([*source, item["headline"], item["answer_en"]]))
        if not all(number in source_numbers for number in used_numbers):
            return None, "A teaching block changed or introduced a number"
        if any(normalize(other["speech"]) == normalize(spoken) for other in taught):
            return None, "Repeated teaching line"
        taught.append({"speech": spoken, "facts": refs, "label": safe_label(block.get("label"), source),
                       "group": "Remember" if reminder else GROUPS[kind]})
    if {f for f in facts if f.startswith("p")} - groups or len(context) > 3:
        return None, "Missing exam pointers or more than three optional facts"
    if any(not any(ref.startswith(prefix) for ref in context)
           for prefix in ("b", "s") if any(key.startswith(prefix) for key in facts)):
        return None, "Available background or static GK was skipped"
    template = raw.get("template")
    if not isinstance(template, str) or template not in TEMPLATES:
        template = "board"
    if "voyager" in normalize(item["headline"]):
        template = "distance"
    elif "vaccine" in normalize(item["headline"]):
        template = "institution"
    return cues | {"template": template, "teaching": taught}, ""


def scripts(directory, store, google, items):
    path = directory / "teaching_scripts.json"
    approved = load(path) if store.restore(path) else {}
    if not isinstance(approved, dict):
        raise Blocked("Invalid teaching script checkpoint")
    used = {normalize(cue[role]) for cue in approved.values() for role in DISTINCT}
    for index in range(0, len(items), 5):
        batch = items[index:index + 5]
        errors = {}
        for attempt in range(2):
            pending = [q for q in batch if q["question_id"] not in approved]
            if not pending:
                break
            log("teaching_script_batch", batch=index // 5 + 1, items=len(pending), attempt=attempt + 1)
            payload = [{k: q[k] for k in ("question_id", "question_en", "options", "correct_option", "answer_en",
                                         "headline", "facts")} for q in pending]
            prompt = PROMPT + "\nInclude at least one background fact and one static fact when those sections exist."
            response = google.narrate(prompt, {"items": payload, "repair_feedback": errors,
                                                "avoid_repeating_cues": list(sorted(used))[-18:]}, thinking="LOW")
            rows = response.get("items")
            by_id = {row["question_id"]: row for row in rows if isinstance(row, dict) and
                     isinstance(row.get("question_id"), str)} if isinstance(rows, list) else {}
            errors = {}
            for item in pending:
                key = item["question_id"]
                result, reason = validate_item(by_id.get(key), item, used)
                if result:
                    approved[key] = result
                    used.update(normalize(result[role]) for role in DISTINCT)
                else:
                    errors[key] = reason
                    log("teaching_script_rejected", question_id=key, reason=reason)
            store.save_json(path, approved)
        if errors:
            raise Blocked("Teaching script requires review: " + "; ".join(errors.values()))
    return approved


def approved_images(config: Path, directory: Path, items):
    import fitz

    entries = load(config)
    if not isinstance(entries, dict) or set(entries) - {q["question_id"] for q in items}:
        raise Blocked("Image manifest must be keyed by selected question ID")
    assets = {}
    for question_id, entry in entries.items():
        fields = ("path", "attribution", "license")
        if (not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k].strip()
                                                    for k in fields) or entry.get("approved") is not True):
            raise Blocked("Each image needs operator approval, a path, attribution and a license")
        source = (config.parent / entry["path"]).resolve()
        suffix = source.suffix.lower().replace(".jpeg", ".jpg")
        if suffix not in {".jpg", ".png"} or not source.is_file() or source.stat().st_size > 8 * 1024**2:
            raise Blocked("Approved visuals must be local JPEG/PNG files no larger than 8 MiB")
        try:
            pixmap = fitz.Pixmap(str(source))
            if pixmap.width * pixmap.height > 16_000_000:
                raise ValueError("Oversized image")
        except (ValueError, RuntimeError):
            raise Blocked(f"Invalid visual for {question_id}") from None
        name = f"approved-{sha(source)[:24]}{suffix}"
        dest = directory / name
        if source != dest and not dest.exists():
            shutil.copyfile(source, dest)
        if len(entry["attribution"].strip()) > 155:
            raise Blocked("Use a short on-screen image attribution (no more than 155 characters)")
        assets[question_id] = {"file": name, "license": entry["license"].strip(),
                               "attribution": entry["attribution"].strip()}
    return assets


def build_story(items, approved, telegram_pdf, images=None):
    if telegram_pdf:
        link = urlsplit(telegram_pdf)
        if (link.scheme != "https" or link.netloc != "t.me"
                or not re.fullmatch(r"/(?:c/)?[A-Za-z0-9_]+/\d+/?", link.path)):
            raise Blocked("Supply the confirmed Telegram post URL for this edition's PDF, not a group homepage")
    beats = []

    def add(role, text, label="", index=None, template="board", group="", refs=(), lang="or", supplement=""):
        beats.append({"beat_id": f"b{len(beats) + 1:03d}", "role": role, "speech_text": text,
                      "style": STYLES[role], "language": lang, "item": index,
                      "fact_ids": list(refs), "visual_cue": {"template": template, "label": label,
                                                            "group": group, "supplement": supplement}})

    for label, text in (*OPENING, *(TELEGRAM if telegram_pdf else ()), START):
        add("intro", text, label)
    for i, item in enumerate(items):
        s = approved[item["question_id"]]
        add("teaser", s["teaser"], "Next question", i, s["template"])
        add("question", item["question_en"], index=i, lang="en")
        add("paraphrase", s["paraphrase"], index=i)
        add("think", s["think"], index=i)
        add("reveal", f"ଠିକ୍ ଉତ୍ତର ହେଲା option {item['correct_option']}, {item['answer_en']}.",
            item["answer_en"], i)
        for block in s["teaching"]:
            selected = [item["facts"][ref] for ref in block["facts"]]
            excerpt = " ".join(selected[0].split()[:23])
            if len(excerpt) < len(selected[0]):
                excerpt += "…"
            add("teach", block["speech"], block["label"], i, s["template"], block["group"], block["facts"],
                supplement=excerpt)
        if images and item["question_id"] in images:
            first_teaching = next(b for b in beats if b["item"] == i and b["role"] == "teach")
            first_teaching["visual_cue"]["image"] = images[item["question_id"]]
        if i + 1 < len(items):
            add("bridge", s["bridge"], "Next question", i)
    if len(items) >= 4:
        for i, item in enumerate(items):
            add("recall_prompt", approved[item["question_id"]]["paraphrase"] + " <short pause>",
                index=i)
            add("recall", f"{item['answer_en']}.", item["answer_en"], i, lang="en")
        add("homework", "ଆଜିର କେଉଁ ପ୍ରଶ୍ନଟା ସବୁଠାରୁ କଷ୍ଟ ଲାଗିଲା? ତାର ଉତ୍ତର comment ରେ ଲେଖିବେ।",
            "Homework · Pick the toughest question")
    add("outro", END[1], END[0])
    return beats


def write_story(directory, store, beats, telegram_pdf=None):
    store.save_json(directory / "storyboard.json", {"version": 2, "telegram_pdf": telegram_pdf, "beats": beats})
    lines = ["# SwayamPrep v2 narration"]
    for beat in beats:
        lines += ["", f"## {beat['beat_id']} · {beat['role']}",
                  f"Style: {beat['style']} | Visual: {beat['visual_cue']['label']}", "", beat["speech_text"]]
    path = directory / "odia_script.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    store.save(path)


def pcm_stage(directory, store, google, aligner, beats, *, allow_unaligned):
    report = {}
    for b in beats:
        key = b["beat_id"]
        identity = json.dumps([google.voice, b["style"], b["speech_text"]], ensure_ascii=False)
        digest = hashlib.sha256(identity.encode()).hexdigest()[:24]
        path = directory / f"speech-v2-{digest}.wav"
        if not store.restore(path, media=True):
            data = google.speech([b["speech_text"]], b["role"], delivery=b["style"])
            read_wav(data)
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(data)
            temporary.replace(path)
            store.save(path, media=True)
        pcm = read_wav(path.read_bytes())
        seconds = len(pcm) / (2 * RATE)
        timing = directory / f"words-v2-{sha(path)[:24]}.json"
        if store.restore(timing):
            aligned = load(timing)
        else:
            try:
                aligned = align_transcript(b["speech_text"], aligner.transcribe(pcm, b["language"]), seconds)
            except (Blocked, RuntimeError, ModuleNotFoundError, OSError, subprocess.SubprocessError) as exc:
                aligned = {"spans": [], "coverage": 0, "heard_coverage": 0,
                           "critical_matched": False, "all_matched": False, "error": type(exc).__name__}
            if not aligned.get("error"):
                store.save_json(timing, aligned)
        clean = aligned["coverage"] >= 0.95 and aligned["heard_coverage"] >= 0.95
        if b["role"] in ("question", "reveal"):
            clean = clean and aligned["critical_matched"]
        if b["role"] == "reveal":
            clean = clean and aligned["all_matched"]
        report[key] = dict(aligned, seconds=seconds, role=b["role"], pass_for_release=clean, audio=path.name)
        store.save_json(directory / "alignment_status.json", report)
        log("teaching_audio_checked", beat=key, role=b["role"], seconds=round(seconds, 2),
            coverage=round(aligned["coverage"], 2), verified=clean)
        if not clean and not allow_unaligned:
            raise Blocked(f"{key} ({b['role']}) needs pronunciation/timing review")
    return report


def wait_length(edition, question_id):
    key = hashlib.sha256(f"{edition}:{question_id}".encode()).hexdigest()
    return 5 + int(key[:8], 16) % 6


def assert_motion(timeline):
    frames = {0, timeline["frames"]}
    for scene in timeline["scenes"]:
        frames.update(scene["visual_changes"])
    ordered = sorted(frames)
    if max((b - a for a, b in zip(ordered, ordered[1:])), default=0) > 8 * FPS:
        raise Blocked("Storyboard contains a visual hold longer than eight seconds")


def timeline_for(directory: Path, edition, items, beats, report):
    rows, words, cursor = [], [], 0
    with wave.open(str(directory / "voice.wav"), "wb") as track:
        track.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        for beat in beats:
            key = beat["beat_id"]
            kind = beat["role"]
            index = beat["item"]
            if kind == "reveal":
                seconds = wait_length(edition, items[index]["question_id"])
                length = seconds * FPS
                track.writeframesraw(bytes(length * 2 * SAMPLES_PER_FRAME))
                rows.append({"kind": "wait", "item": index, "start": cursor, "length": length, "seconds": seconds,
                             "visual_changes": list(range(cursor, cursor + length, FPS))})
                cursor += length
            data = report[key]
            pcm = read_wav((directory / data["audio"]).read_bytes())
            length = math.ceil(len(pcm) / (2 * SAMPLES_PER_FRAME))
            track.writeframesraw(pcm + bytes(length * SAMPLES_PER_FRAME * 2 - len(pcm)))
            spans = []
            for word in data["spans"] if min(data["coverage"], data["heard_coverage"]) >= 0.75 else ():
                span = word | {"segment": key, "start": round(cursor / FPS + word["start"], 4),
                               "end": round(cursor / FPS + word["end"], 4)}
                spans.append(span)
                words.append(span)
            phases = list(range(cursor, cursor + length, 6 * FPS))
            row = {"kind": "explanation" if kind == "teach" else kind, "beat_id": key, "item": index,
                   "start": cursor, "length": length, "cue": beat["visual_cue"], "spoken_spans": spans,
                   "visual_changes": phases}
            if kind == "reveal" and data.get("pass_for_release"):
                answer_first = len(tokens(beat["speech_text"])) - len(tokens(items[index]["answer_en"]))
                anchor = next((w for w in spans if w["first"] <= answer_first <= w["last"]), None)
                if anchor:
                    row["reveal_at"] = max(cursor, math.ceil(anchor["start"] * FPS - 1e-9))
            rows.append(row)
            cursor += length
    timeline = {"version": 2, "edition": edition, "fps": FPS, "frames": cursor, "scenes": rows,
                "words": words, "items": items}
    assert_motion(timeline)
    dump(directory / "timeline.json", timeline)
    dump(directory / "words.json", words)
    (directory / "captions.vtt").write_text(make_captions(words), encoding="utf-8")
    return timeline


def verify_picture_motion(video: Path):
    # Small title changes remain meaningful after downsampling the rendered frame.
    result = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-an",
                            "-vf", "fps=4,scale=320:180,freezedetect=n=-62dB:d=9.5",
                            "-f", "null", "-"], capture_output=True, check=True, timeout=130)
    stderr = result.stderr.decode(errors="replace")
    frozen = re.findall(r"freeze_start: ([\d.]+)", stderr)
    if frozen:
        raise Blocked("Rendered screen held nearly still near " + ", ".join(frozen[:5]) + " seconds")
