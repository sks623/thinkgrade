from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from . import prompts
from .audio import Synchronizer
from .content import (Blocked, candidates, dates, dump, load, normalize, read_articles, sha,
                      validate_candidates, validate_edition, validate_scripts)
from .lesson import ROOT, check_media, make_timeline, render, speech_stage, write_notes
from .providers import DEFAULT_VOICE, DeepSeek, Drive, GoogleModels, MCQ_MODEL, SCRIPT_MODEL, TTS_MODEL, log, required
from .usage import Usage
from . import teaching, v3
from .v3_content import DEFAULT_SCENE_MODELS, MODELS as V3_MODELS
from .v3_content import balance_options
from .youtube import IST, YouTube
from .telegram import TelegramPublisher

FINAL_MD = "grand_master_final_verified.md"


def stdout_utf8():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


class Store:
    def __init__(self, drive=None, parent=None, archive_parent=None, archive_media_name=None):
        self.drive, self.parent = drive, parent
        self.archive_parent, self.archive_media_name = archive_parent, archive_media_name

    def restore(self, path, media=False):
        if path.exists():
            return True
        if self.drive:
            name = ("video-media-" if media else "") + path.name
            if row := self.drive.find(self.parent, name):
                self.drive.fetch(row["id"], path)
                return True
            if media and self.archive_parent and self.archive_media_name:
                if row := self.drive.find(self.archive_parent, self.archive_media_name):
                    self.drive.fetch(row["id"], path)
                    return True
        return False

    def save(self, path, media=False):
        if self.drive:
            self.drive.put(self.parent, path, ("video-media-" if media else "") + path.name)

    def save_json(self, path, value):
        dump(path, value)
        self.save(path)


def root_folder(drive, name):
    return drive.folder(required("VIDEO_DRIVE_FOLDER"), name)


def published_url(url):
    if not url:
        return None
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in {"swayamprep.in", "www.swayamprep.in"}:
        raise Blocked("The optional public digest link must be on https://swayamprep.in")
    return url


def send_finished(drive, edition, pdf, markdown, url=None):
    _, covered = dates(edition)
    url = published_url(url)
    validate_edition(pdf, markdown, edition)
    parent = drive.folder(root_folder(drive, "finished-digests"), edition)
    files = {key: {"sha256": sha(path)} for key, path in (("pdf", pdf), ("markdown", markdown))}
    if current := drive.find(parent, "ready.json"):
        existing = drive.json(current["id"])
        if any(existing["files"][k]["sha256"] != v["sha256"] for k, v in files.items()):
            raise Blocked("A different finished edition is already pinned for this date")
        if url and existing.get("published_url") != url:
            drive.put_json(parent, "ready.json", existing | {"published_url": url})
        log("already_ready", edition=edition)
        return
    for key, path in (("pdf", pdf), ("markdown", markdown)):
        files[key]["id"] = drive.put(parent, path, f"digest-{files[key]['sha256']}{path.suffix}")
    drive.put_json(parent, "ready.json", {"version": 1, "edition": edition,
                   "covered": covered.isoformat(), "files": files, "published_url": url})
    log("digest_ready", edition=edition, covered=covered.isoformat())


def get_finished(drive, edition, directory):
    _, covered = dates(edition)
    day = drive.find(root_folder(drive, "finished-digests"), edition)
    ready = drive.find(day["id"], "ready.json") if day else None
    if not ready:
        log("not_ready", edition=edition)
        return None
    manifest = drive.json(ready["id"])
    if (manifest["version"], manifest["edition"], manifest["covered"]) != (1, edition, covered.isoformat()):
        raise Blocked("Drive manifest edition/covered dates do not match")
    published_url(manifest.get("published_url"))
    for key, name in (("pdf", "digest.pdf"), ("markdown", FINAL_MD)):
        record = manifest["files"][key]
        path = directory / name
        drive.fetch(record["id"], path)
        if sha(path) != record["sha256"]:
            raise Blocked(f"Mismatched checksum for finished {key}")
    return manifest


def publish_ready_pdf_to_telegram(drive, edition):
    if os.getenv("VIDEO_TELEGRAM_ENABLED", "false").casefold() != "true":
        return
    day = drive.find(root_folder(drive, "finished-digests"), edition)
    ready = drive.find(day["id"], "ready.json") if day else None
    if not ready:
        raise Blocked(f"No verified digest is ready for Telegram: {edition}")
    manifest = drive.json(ready["id"])
    pdf_record = manifest["files"]["pdf"]
    with TemporaryDirectory(prefix="swayamprep-telegram-") as scratch:
        pdf = Path(scratch) / f"digest-{edition}.pdf"
        drive.fetch(pdf_record["id"], pdf)
        if sha(pdf) != pdf_record["sha256"]:
            raise Blocked("Digest PDF checksum does not match the ready manifest")
        _, covered = dates(edition)
        return TelegramPublisher(drive, day["id"]).publish_pdf(pdf, edition, covered.isoformat())


def archive_final_video(drive, edition, render_key, video, timeline):
    parent = drive.folder(root_folder(drive, "published-videos"), edition)
    filename = f"swayamprep-video-{edition}-{render_key[:20]}.mp4"
    digest = sha(video)
    existing = drive.find(parent, filename)
    if existing:
        with TemporaryDirectory(prefix="swayamprep-archive-check-") as scratch:
            saved = Path(scratch) / filename
            drive.fetch(existing["id"], saved)
            if sha(saved) != digest:
                raise Blocked("Permanent Drive archive contains different bytes for this render version")
    else:
        if not drive.permits_archive(video.stat().st_size):
            raise Blocked("Insufficient Drive storage for the permanent video archive")
        drive.put(parent, video, filename)
    index_row = drive.find(parent, "archive.json")
    index = drive.json(index_row["id"]) if index_row else {"version": 1, "edition": edition, "videos": []}
    previous = next((row for row in index["videos"] if row.get("render_key") == render_key), None)
    record = {"render_key": render_key, "name": filename, "sha256": digest,
              "questions": len(timeline["items"]),
              "duration_seconds": round(timeline["frames"] / timeline["fps"], 3)}
    if previous and previous.get("sha256") != digest:
        raise Blocked("Permanent Drive archive already contains different media for this render version")
    if not previous:
        index["videos"].append(record)
        drive.put_json(parent, "archive.json", index)
    log("permanent_video_archived", edition=edition, name=filename, sha256=digest)
    return record


def source_name(edition):
    return f"ie-{edition}.pdf"


def stage_source_pdf(drive, edition, pdf):
    from .gmail_access import validate_ie_pdf

    data = pdf.read_bytes()
    if not validate_ie_pdf(data, date.fromisoformat(edition)):
        raise Blocked("Indian Express PDF does not match the requested date and Kolkata edition")
    parent = root_folder(drive, "authorized-inputs")
    name = source_name(edition)
    existing = drive.find(parent, name)
    if existing:
        with TemporaryDirectory(prefix="swayamprep-stage-check-") as scratch:
            saved = Path(scratch) / name
            drive.fetch(existing["id"], saved)
            if sha(saved) != sha(pdf):
                raise Blocked("A different Indian Express issue is already staged for this edition")
        file_id = existing["id"]
    else:
        file_id = drive.put(parent, pdf, name)
    drive.put_json(parent, f"ie-{edition}.json", {
        "edition": edition,
        "source": "Manually staged, validated Indian Express Kolkata issue",
        "file_id": file_id,
        "filename": name,
        "sha256": sha(pdf),
        "bytes": len(data),
        "date_and_masthead_validated": True,
    })
    log("indian_express_source_staged", edition=edition, sha256=sha(pdf), bytes=len(data))
    return file_id


def cloud_digest(drive, edition):
    input_folder = root_folder(drive, "authorized-inputs")
    output = ROOT / "outputs" / edition
    if day := drive.find(root_folder(drive, "finished-digests"), edition):
        if drive.find(day["id"], "ready.json"):
            log("already_ready", edition=edition)
            publish_ready_pdf_to_telegram(drive, edition)
            return
    paper = drive.find(input_folder, source_name(edition))
    if not paper:
        if not os.getenv("VIDEO_GMAIL_OAUTH_JSON"):
            log("authorized_source_not_ready", edition=edition, reason="no_drive_file_or_gmail_grant")
            return
        from . import gmail_access

        with TemporaryDirectory(prefix="swayamprep-mail-issue-") as scratch:
            messages, attachments, downloaded = gmail_access.check(
                date.fromisoformat(edition), gmail_access.TOKEN, fetch=True, output_dir=Path(scratch))
            if not downloaded:
                log("authorized_source_not_ready", edition=edition, source="gmail",
                    matching_messages=messages, attachments=attachments)
                return
            drive.put(input_folder, downloaded, source_name(edition))
        paper = drive.find(input_folder, source_name(edition))
        log("authorized_source_staged_from_gmail", edition=edition)
    chrome = os.getenv("SWAYAMPREP_CHROME") or shutil.which("google-chrome")
    if not chrome:
        raise Blocked("Google Chrome is not installed on the cloud runner")
    for key in ("DEEPSEEK_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        required(key)
    local = ROOT / "downloads" / edition / "indian_express" / f"indian_express_{edition}.pdf"
    local.parent.mkdir(parents=True, exist_ok=True)
    drive.fetch(paper["id"], local)
    from .gmail_access import validate_ie_pdf

    if not validate_ie_pdf(local.read_bytes(), date.fromisoformat(edition)):
        raise Blocked("Authorized input is not the exact-date Kolkata Indian Express PDF")
    # A fresh working tree must contain no stale outputs for this edition.
    pdf = output / f"swayamprep_daily_digest_{edition}.pdf"
    if pdf.exists() or (output / FINAL_MD).exists():
        raise Blocked("Production output already exists; use handoff to publish the finished pair")
    log("cloud_digest_start", edition=edition)
    subprocess.run([sys.executable, "run_production_pipeline_v2.py"], cwd=ROOT, check=True,
                   timeout=2100, env=dict(os.environ, SWAYAMPREP_EDITION_DATE=edition, SWAYAMPREP_CHROME=chrome))
    send_finished(drive, edition, pdf, output / FINAL_MD)
    publish_ready_pdf_to_telegram(drive, edition)


def linked_stage(directory, store, manifest, pages, articles, limit, usage=None):
    path = directory / "quiz.json"
    if store.restore(path):
        return load(path)
    seek = DeepSeek(usage)
    file_key = directory / "deepseek-file.json"
    if store.restore(file_key):
        file_id = load(file_key)["id"]
    else:
        seek.credit(Decimal("0.01") + len(pages) * Decimal("0.000225"))
        file_id = seek.upload(directory / "digest.pdf", manifest["files"]["pdf"]["sha256"], len(pages))
        store.save_json(file_key, {"id": file_id})
    payload = {"edition": manifest["edition"], "covered": manifest["covered"], "limit": limit,
               "article_index": [{"id": key, "title": article.title, "category": article.category}
                                 for key, article in articles.items()]}
    gathered = []
    repair_feedback = []
    for iteration in range(2):
        draft_path = directory / f"deepseek-draft-{iteration}.json"
        if store.restore(draft_path):
            draft = load(draft_path)
        else:
            # Reserve up to the model's context ceiling at peak input rates.
            seek.credit(Decimal("0.32"))
            draft = seek.json(prompts.MCQ, payload | {"limit": limit - len(gathered),
                              "already_accepted": [{"article_id": item["article_id"],
                              "event_key": item["event_key"]} for item in gathered],
                              "repair_feedback": repair_feedback}, file_id=file_id)
            store.save_json(draft_path, draft)
        raw = draft.get("items", [])
        checked, rejected = validate_candidates(gathered + (raw if isinstance(raw, list) else []), articles, pages)
        new = checked[len(gathered):limit]
        repair_feedback = rejected[-20:]
        if new:
            qa_path = directory / f"deepseek-qa-{iteration}.json"
            if store.restore(qa_path):
                qa = load(qa_path)
            else:
                seek.credit(Decimal("0.03"))
                qa = seek.json(prompts.QA, {"edition": manifest["edition"], "covered": manifest["covered"],
                              "already_accepted_events": [item["event_key"] for item in gathered],
                              "candidates": [item | {"lead": articles[item["article_id"]].lead}
                                             for item in new]}, max_tokens=1800)
                store.save_json(qa_path, qa)
            accepted = qa.get("accepted_ids")
            if not isinstance(accepted, list) or not all(isinstance(key, str) for key in accepted):
                raise Blocked("DeepSeek editorial check returned invalid question IDs")
            accepted_set = set(accepted)
            gathered.extend(item for item in new if item["question_id"] in accepted_set)
            repair_feedback.extend({"article_id": item["article_id"], "reason": "editorial QA rejected this candidate"}
                                   for item in new if item["question_id"] not in accepted_set)
        log("question_validation", attempt=iteration + 1, checked=len(new), kept=len(gathered), limit=limit)
        if len(gathered) >= limit:
            break
    if not gathered:
        reasons = "; ".join(dict.fromkeys(row.get("reason", "invalid candidate") for row in repair_feedback))
        raise Blocked("No current-news questions passed evidence and editorial checks"
                      + (f": {reasons}" if reasons else ""))
    gathered = balance_options(gathered[:limit], manifest["edition"])
    from collections import Counter
    log("answer_options_balanced", counts=dict(Counter(row["correct_option"] for row in gathered)))
    store.save_json(path, gathered)
    return gathered


def script_stage(directory, store, google, quiz):
    path = directory / "scripts.json"
    scripts = load(path) if store.restore(path) else {}
    for offset in range(0, len(quiz), 5):
        batch = quiz[offset:offset + 5]
        for attempt in range(2):
            pending = [item for item in batch if item["question_id"] not in scripts]
            if not pending:
                break
            log("hydrogen_batch", batch=offset // 5 + 1, items=len(pending), attempt=attempt + 1)
            output = google.narrate(prompts.ODIA, {"items": pending})
            scripts.update(validate_scripts(output.get("items"), pending))
            store.save_json(path, scripts)
        if any(item["question_id"] not in scripts for item in batch):
            raise Blocked(f"Hydrogen batch {offset // 5 + 1} did not cover all exam pointers")
    return scripts


def build_lesson(directory, store, manifest, pages, articles, limit, prepare_only=False, allow_unaligned=False):
    store.restore(directory / "api_usage.json")
    usage = Usage(directory, store.save)
    google = GoogleModels(usage)
    google.check_voice()
    quiz = linked_stage(directory, store, manifest, pages, articles, limit, usage)
    scripts = script_stage(directory, store, google, quiz)
    write_notes(directory, quiz, scripts)
    for name in ("answer_key.md", "odia_script.md"):
        store.save(directory / name)
    if prepare_only:
        return None
    speech_stage(directory, store, google, Synchronizer(), quiz, scripts, allow_unaligned)
    make_timeline(directory, manifest["edition"], quiz)
    return render(directory)


def build_teaching_lesson(directory, store, manifest, pages, articles, limit, *,
                          prepare_only=False, allow_unaligned=False, telegram_pdf=None, assets=None):
    store.restore(directory / "api_usage.json")
    usage = Usage(directory, store.save)
    google = GoogleModels(usage)
    if not prepare_only:
        google.check_voice()
    quiz = linked_stage(directory, store, manifest, pages, articles, limit, usage)
    items = teaching.teaching_inputs(quiz, articles)
    approved = teaching.scripts(directory, store, google, items)
    images = teaching.approved_images(assets, directory, items) if assets else None
    beats = teaching.build_story(items, approved, telegram_pdf, images)
    teaching.write_story(directory, store, beats, telegram_pdf)
    if prepare_only:
        return None
    report = teaching.pcm_stage(directory, store, google, Synchronizer(), beats,
                               allow_unaligned=allow_unaligned)
    teaching.timeline_for(directory, manifest["edition"], items, beats, report)
    out = render(directory)
    teaching.verify_picture_motion(out)
    return out


def load_workbook_keys(workbook):
    from openpyxl import load_workbook

    book = load_workbook(workbook, read_only=True, data_only=True)
    try:
        wanted = {"gemini": "VIDEO_GEMINI_API_KEY", "deepseek": "VIDEO_DEEPSEEK_API_KEY"}
        for row in book.active.iter_rows(min_row=2, max_col=2, values_only=True):
            label, value = (str(cell or "").strip() for cell in row)
            label = label.casefold()
            setting = wanted.get(label)
            if any(name in label for name in ("z.ai", "zhipu", "glm", "zai")):
                setting = "VIDEO_ZAI_API_KEY"
            if setting and value:
                os.environ[setting] = value
    finally:
        book.close()


def local_lesson(edition, pdf, md, requested, limit, workbook, prepare_only, allow_unaligned,
                 teaching_v2=False, reuse_quiz=None, telegram_pdf=None, assets=None, *,
                 teaching_v3=False, reuse_audio=None, scene_models=DEFAULT_SCENE_MODELS, allow_paid_neon=False):
    if not pdf.is_file() or not md.is_file():
        raise Blocked(f"No finished PDF and verified Markdown for {edition}")
    if workbook:
        load_workbook_keys(workbook)
    pages = validate_edition(pdf, md, edition)
    articles = read_articles(md.read_text(encoding="utf-8"))
    files = {"pdf": {"sha256": sha(pdf)}, "markdown": {"sha256": sha(md)}}
    identity = {"edition": edition, "covered": dates(edition)[1].isoformat(), "files": files,
                "voice": os.getenv("VIDEO_VOICE") or DEFAULT_VOICE, "limit": limit}
    suffix = f"video-v3-{limit}" if teaching_v3 else f"video-v2-{limit}" if teaching_v2 else f"video-local-{limit}"
    directory = (requested or ROOT / "outputs" / edition / suffix).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = directory / "local_manifest.json"
    if teaching_v2 or teaching_v3:
        identity.update(version=3 if teaching_v3 else 2, quiz_sha=sha(reuse_quiz) if reuse_quiz else None)
    if stamp.exists() and load(stamp) != identity:
        raise Blocked("Local work folder belongs to a different digest, voice, or question limit")
    if not stamp.exists():
        shutil.copyfile(pdf, directory / "digest.pdf")
        if reuse_quiz:
            prior = load(reuse_quiz)
            article_evidence = [normalize(" ".join(article.answerable))
                                for article in articles.values()]
            checked = candidates(prior, articles, article_evidence)
            if not checked or len(checked) != len(prior) or len(checked) > limit:
                raise Blocked("The saved quiz does not match this digest or exceeds the selected limit")
            dump(directory / "quiz.json", checked)
        dump(stamp, identity)
    log("local_start", edition=edition, pages=len(pages), limit=limit, directory=str(directory))
    if teaching_v3:
        store = Store()
        usage = Usage(directory, store.save)
        google = GoogleModels(usage)
        quiz = linked_stage(directory, store, identity, pages, articles, limit, usage)
        status = v3.build(directory, store, google, usage, identity, quiz, articles,
                          prepare_only=prepare_only, old_audio=reuse_audio, telegram=telegram_pdf,
                          providers=scene_models, allow_paid_neon=allow_paid_neon)
        log("v3_local_complete", directory=str(directory), variants=(status or {}).get("variants", {}))
        if status and not any(status["variants"].get(provider, {}).get("output") for provider in scene_models):
            raise Blocked("None of the requested comparison videos rendered; see comparison.json")
        return
    if teaching_v2:
        out = build_teaching_lesson(directory, Store(), identity, pages, articles, limit,
                   prepare_only=prepare_only, allow_unaligned=allow_unaligned, telegram_pdf=telegram_pdf, assets=assets)
    else:
        out = build_lesson(directory, Store(), identity, pages, articles, limit, prepare_only=prepare_only,
                           allow_unaligned=allow_unaligned)
    log("local_lesson_ready" if out else "local_script_ready", edition=edition,
        output=str(out or directory / "odia_script.md"))


def process(drive, edition, directory, limit, upload, schedule, teaching_v2=False):
    if teaching_v2 and schedule:
        raise Blocked("Public scheduling remains disabled for teaching v2")
    manifest = get_finished(drive, edition, directory)
    if manifest is None:
        return
    pages = validate_edition(directory / "digest.pdf", directory / FINAL_MD, edition)
    articles = read_articles((directory / FINAL_MD).read_text(encoding="utf-8"))
    if not articles:
        raise Blocked("No current-news sections matched the verified digest format")
    root = root_folder(drive, "video-editions")
    edition_root = drive.folder(root, edition)
    voice = os.getenv("VIDEO_VOICE") or DEFAULT_VOICE
    profile = f"{MCQ_MODEL}|{SCRIPT_MODEL}|{TTS_MODEL}|{voice}|{limit}"
    version = hashlib.sha256(profile.encode())
    for part in ("prompts.py", "content.py", "lesson.py", "audio.py", "providers.py", "usage.py", "__main__.py", "renderer/index.jsx",
                 "renderer/theme.css", "renderer/render.mjs", "renderer/package-lock.json"):
        version.update((Path(__file__).parent / part).read_bytes())
    if teaching_v2:
        for part in ("teaching.py", "word_timing.py", "teaching_prompt.py", "renderer/teaching.jsx", "renderer/teaching.css"):
            version.update((Path(__file__).parent / part).read_bytes())
    for key in ("pdf", "markdown"):
        version.update(manifest["files"][key]["sha256"].encode())
    parent = drive.folder(edition_root, version.hexdigest()[:20])
    archive_parent = drive.folder(root_folder(drive, "published-videos"), edition)
    archive_media_name = f"swayamprep-video-{edition}-{version.hexdigest()[:20]}.mp4"
    store = Store(drive, parent, archive_parent, archive_media_name)
    yt = YouTube(drive, edition_root) if upload else None
    if yt:
        yt.authorize()
        saved = yt.saved()
        if saved.get("state") == "scheduled" or saved.get("state") == "private_review" and not schedule:
            log("youtube_already_done", video_id=saved["video_id"], state=saved["state"])
            return
        if schedule and saved and saved.get("pilot"):
            raise Blocked("A pilot already owns this edition; automatic release is disabled for it")
    if schedule:
        approved = 0
        for row in drive.list(root):
            if row["mimeType"] != "application/vnd.google-apps.folder":
                continue
            if approval := drive.find(row["id"], "approved-full.json"):
                checked = drive.json(approval["id"])
                approved += checked.get("channel") == yt.channel and checked.get("edition") == row["name"]
        if approved < 3:
            raise Blocked("Public release requires approval of three private full episodes on this channel")
    log("edition_start", edition=edition, articles=len(articles), pdf_pages=len(pages), limit=limit)
    if not all(store.restore(directory / name, media=name == "lesson.mp4") for name in
               ("lesson.mp4", "timeline.json", "captions.vtt", "thumbnail.jpg")):
        if os.getenv("VIDEO_FREE_GEMINI_CONFIRMED") != "true":
            raise Blocked("Confirm a free-tier Gemini API project before starting video model calls")
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        for row in drive.list(root):
            if row["mimeType"] != "application/vnd.google-apps.folder":
                continue
            for job in drive.list(row["id"]):
                if job["mimeType"] == "application/vnd.google-apps.folder":
                    drive.expire_media(job["id"], cutoff)
        if not drive.permits_archive(450 * 1024**2):
            raise Blocked("Insufficient private Drive capacity for safe video checkpoints")
        build = build_teaching_lesson if teaching_v2 else build_lesson
        out = build(directory, store, manifest, pages, articles, limit)
        for name in ("timeline.json", "words.json", "captions.vtt", "thumbnail.jpg"):
            store.save(directory / name)
        if not drive.permits_archive(out.stat().st_size):
            raise Blocked("Rendered video would exceed the Drive storage reserve")
        store.save(out, media=True)
    timeline = load(directory / "timeline.json")
    out = directory / "lesson.mp4"
    check_media(out, timeline["frames"])
    archive_final_video(drive, edition, version.hexdigest(), out, timeline)
    if yt:
        state = yt.saved()
        if (state.get("video_id") and state.get("render_key") != version.hexdigest()
                and (state.get("render_key") or state.get("media_sha256") != sha(out))):
            raise Blocked("The current render differs from the video already uploaded for this edition")
        state = yt.private_upload(out, manifest, timeline)
        if "render_key" not in state:
            state.update(render_key=version.hexdigest(), pilot=limit < 20)
            yt.persist(state)
        yt.finalize(state, directory, schedule=schedule)
    log("edition_complete", edition=edition, questions=len(timeline["items"]), upload=upload)


def main():
    stdout_utf8()
    cli = argparse.ArgumentParser(description="SwayamPrep cloud digest handoff and YouTube lessons")
    cli.add_argument("action", choices=("inspect", "stage-source", "handoff", "cloud-digest", "lesson",
                                        "local-lesson", "recognize", "approve", "setup-drive-root"))
    cli.add_argument("--date", default=datetime.now(IST).date().isoformat())
    cli.add_argument("--pdf", type=Path)
    cli.add_argument("--markdown", type=Path)
    cli.add_argument("--url")
    cli.add_argument("--limit", type=int, choices=range(1, 21), default=20, metavar="1..20")
    cli.add_argument("--upload", action="store_true")
    cli.add_argument("--schedule", action="store_true")
    cli.add_argument("--workdir", type=Path)
    cli.add_argument("--keys-xlsx", type=Path)
    teaching_modes = cli.add_mutually_exclusive_group()
    teaching_modes.add_argument("--teaching-v2", action="store_true", help="Use the beat-based lesson")
    teaching_modes.add_argument("--teaching-v3", action="store_true", help="Private local live-teaching comparison")
    cli.add_argument("--reuse-quiz", type=Path, help="Revalidate an existing accepted local teaching quiz")
    cli.add_argument("--reuse-audio", type=Path, help="V3 only: reuse exact matching speech from the old V2 folder")
    cli.add_argument("--scene-models", nargs="+", choices=tuple(V3_MODELS), default=list(DEFAULT_SCENE_MODELS))
    cli.add_argument("--allow-paid-neon", action="store_true", help="Opt into paid Gemini 4 Neon scene calls")
    cli.add_argument("--telegram-pdf-url", help="An operator-confirmed post containing this PDF")
    cli.add_argument("--assets", type=Path, help="Local v2 only: approved JPEG/PNG visual manifest")
    cli.add_argument("--audio", type=Path, help="Input audio for local recognition")
    cli.add_argument("--language", choices=("en", "or"), default="or")
    cli.add_argument("--transcript", type=Path, help="Optional UTF-8 locked transcript to verify timings against")
    cli.add_argument("--prepare-only", action="store_true", help="Local quiz and script; skip audio and render")
    cli.add_argument("--allow-unaligned-preview", action="store_true",
                     help="Local review only: keep real speech, omit captions for unverifiable clips")
    args = cli.parse_args()
    dates(args.date)
    if args.action == "recognize":
        from .audio import RATE
        from .word_timing import align_transcript

        if not args.audio or not args.audio.is_file():
            cli.error("Supply a readable --audio file")
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(args.audio), "-f", "s16le",
                                       "-ar", str(RATE), "-ac", "1", "pipe:1"], timeout=120)
        heard = Synchronizer().transcribe(pcm, args.language)
        seconds = len(pcm) / (2 * RATE)
        output = {"duration": seconds, "recognized": heard}
        if args.transcript:
            output["verification"] = align_transcript(args.transcript.read_text(encoding="utf-8-sig"), heard, seconds)
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return
    if (args.reuse_quiz or args.telegram_pdf_url) and not (args.action == "local-lesson" and
                                                         (args.teaching_v2 or args.teaching_v3)):
        cli.error("Quiz reuse and confirmed Telegram links require a local teaching lesson")
    if args.assets and not (args.action == "local-lesson" and args.teaching_v2):
        cli.error("Manually supplied images are V2 only")
    if (args.teaching_v3 or args.reuse_audio or args.allow_paid_neon) and args.action != "local-lesson":
        cli.error("V3 comparisons are local only; uploading and scheduling are disabled")
    if args.schedule and (not args.upload or args.limit != 20 or os.getenv("VIDEO_PUBLIC_APPROVED") != "true"):
        cli.error("Scheduling needs a full upload and VIDEO_PUBLIC_APPROVED=true")
    output = ROOT / "outputs" / args.date
    pdf = args.pdf or output / f"swayamprep_daily_digest_{args.date}.pdf"
    md = args.markdown or output / FINAL_MD
    if args.action == "inspect":
        pages = validate_edition(pdf, md, args.date)
        articles = read_articles(md.read_text(encoding="utf-8"))
        log("verified_digest_inspected", edition=args.date, pdf_pages=len(pages), articles=len(articles))
        return
    if args.action == "local-lesson":
        if args.upload or args.schedule:
            cli.error("local-lesson does not upload or schedule")
        local_lesson(args.date, pdf, md, args.workdir, args.limit, args.keys_xlsx, args.prepare_only,
                     args.allow_unaligned_preview, args.teaching_v2, args.reuse_quiz, args.telegram_pdf_url, args.assets,
                     teaching_v3=args.teaching_v3, reuse_audio=args.reuse_audio, scene_models=args.scene_models,
                     allow_paid_neon=args.allow_paid_neon)
        return
    drive = Drive()
    if args.action == "setup-drive-root":
        log("private_drive_root", folder=drive.folder("root", "SwayamPrep Video Automation"))
    elif args.action == "stage-source":
        if not args.pdf or not args.pdf.is_file():
            cli.error("Supply the authorized edition with --pdf")
        stage_source_pdf(drive, args.date, args.pdf)
    elif args.action == "handoff":
        send_finished(drive, args.date, pdf, md, args.url)
        publish_ready_pdf_to_telegram(drive, args.date)
    elif args.action == "cloud-digest":
        cloud_digest(drive, args.date)
    elif args.action == "approve":
        parent = drive.folder(root_folder(drive, "video-editions"), args.date)
        yt = YouTube(drive, parent)
        yt.authorize()
        state = yt.saved()
        if state.get("state") != "private_review" or state.get("pilot") is not False:
            raise Blocked("Only a completed full private run can be approved")
        drive.put_json(parent, "approved-full.json", {"edition": args.date, "video_id": state["video_id"],
                       "channel": yt.channel, "approved_at": datetime.now(timezone.utc).isoformat()})
        log("private_review_approved", edition=args.date, video_id=state["video_id"])
    elif args.workdir:
        args.workdir.mkdir(parents=True, exist_ok=False)
        process(drive, args.date, args.workdir.resolve(), args.limit, args.upload, args.schedule, args.teaching_v2)
    else:
        with TemporaryDirectory(prefix="swayamprep-lesson-") as scratch:
            process(drive, args.date, Path(scratch), args.limit, args.upload, args.schedule, args.teaching_v2)


if __name__ == "__main__":
    try:
        main()
    except (Blocked, OSError, ValueError, subprocess.SubprocessError) as exc:
        log("blocked", reason=str(exc))
        raise SystemExit(1)
    except Exception as exc:
        # Google client/network errors can include signed upload URLs.
        log("failed", error_type=type(exc).__name__, status=getattr(getattr(exc, "resp", None), "status", None))
        raise SystemExit(1)
