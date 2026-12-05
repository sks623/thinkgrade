"""Cloud entry point for the verified daily digest and Kinetic Prism video."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from . import corridor_pilot, kinetic_prism_daily, preparation
from .__main__ import (Store, archive_final_video, get_finished, publish_ready_pdf_to_telegram,
                       root_folder, send_finished, source_name)
from .content import Blocked, load, sha, validate_edition
from .gmail_access import ROOT, TOKEN, check, issue_path, validate_ie_pdf
from .providers import Drive, log
from .youtube import IST, YouTube

VIDEO_META = ("timeline.json", "captions.vtt", "thumbnail.jpg", "answer_key.md",
              "render_status.json", "question_categories.json", "alignment_status.json",
              "alignment_summary.json", "music_mix.json")


def _copy_verified(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        if sha(source) != sha(destination):
            raise Blocked(f"Refusing to replace a different saved output: {destination.name}")
        return
    shutil.copy2(source, destination)


def _stage_ie(drive: Drive, edition: str) -> Path | None:
    from . import gmail_access

    target = issue_path(date.fromisoformat(edition))
    input_root = root_folder(drive, "authorized-inputs")
    record_name = source_name(edition)
    remote = drive.find(input_root, record_name)
    if remote:
        target.parent.mkdir(parents=True, exist_ok=True)
        drive.fetch(remote["id"], target)
        if not validate_ie_pdf(target.read_bytes(), date.fromisoformat(edition)):
            raise Blocked("The Drive source is not the requested Kolkata Indian Express issue")
        return target

    if target.is_file() and not validate_ie_pdf(target.read_bytes(), date.fromisoformat(edition)):
        raise Blocked("The local Indian Express file does not match the requested issue date")
    message_count = attachment_count = 0
    if not target.is_file():
        if not os.getenv("VIDEO_GMAIL_OAUTH_JSON"):
            log("gmail_issue_waiting", edition=edition, reason="missing_drive_source_and_gmail_grant")
            return None
        with tempfile.TemporaryDirectory(prefix="swayamprep-ie-") as scratch:
            message_count, attachment_count, found = check(
                date.fromisoformat(edition), TOKEN, fetch=True, output_dir=Path(scratch))
            if not found:
                log("gmail_issue_waiting", edition=edition, matching_messages=message_count,
                    pdf_attachments=attachment_count)
                return None
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy_verified(found, target)

    if not validate_ie_pdf(target.read_bytes(), date.fromisoformat(edition)):
        raise Blocked("Downloaded Indian Express issue failed date/masthead validation")
    file_id = drive.put(input_root, target, record_name)
    drive.put_json(input_root, f"ie-{edition}.json", {
        "edition": edition, "source": "Gmail-issued Indian Express download",
        "file_id": file_id, "filename": record_name, "sha256": sha(target),
        "bytes": target.stat().st_size, "matching_messages": message_count,
        "pdf_attachments": attachment_count,
    })
    log("gmail_issue_staged", edition=edition, sha256=sha(target), bytes=target.stat().st_size)
    return target


def _sync_folder(drive: Drive, parent: str, name: str, local: Path) -> str:
    folder = drive.folder(parent, name)
    for item in sorted(local.iterdir()):
        if item.is_file() and not item.name.endswith(".transfer"):
            drive.put(folder, item, item.name)
    return folder


def _restore_folder(drive: Drive, folder: str, local: Path) -> None:
    local.mkdir(parents=True, exist_ok=True)
    for row in drive.list(folder):
        if row.get("mimeType") == "application/vnd.google-apps.folder":
            continue
        target = local / row["name"]
        if not target.is_file():
            drive.fetch(row["id"], target)


def digest(edition: str) -> bool:
    day = date.fromisoformat(edition)
    drive = Drive()
    finished = root_folder(drive, "finished-digests")
    day_folder = drive.folder(finished, edition)
    if drive.find(day_folder, "ready.json"):
        log("digest_already_ready", edition=edition)
        publish_ready_pdf_to_telegram(drive, edition)
        return True
    if os.getenv("VIDEO_FREE_GEMINI_CONFIRMED", "false").casefold() != "true":
        raise Blocked("Confirm the configured Gemini project/quota before digest model calls")

    if _stage_ie(drive, edition) is None:
        return False

    output = ROOT / "outputs" / edition
    prep = output / "editorial-preparation"
    _restore_folder(drive, drive.folder(day_folder, "editorial-preparation"), prep)
    complete = prep / "preparation_complete.json"
    if not complete.is_file():
        preparation.run(edition, prep, 20, None)
    result = load(complete)
    if result.get("edition") != edition:
        raise Blocked("Preparation checkpoint is for a different edition")

    markdown = prep / "grand_master_final_verified.md"
    pdf = prep / f"swayamprep_daily_digest_{edition}.pdf"
    if not markdown.is_file() or not pdf.is_file():
        raise Blocked("Preparation completed without its verified Markdown and digest PDF")
    validate_edition(pdf, markdown, edition)
    if not (prep / "quiz.json").is_file() or not (prep / "teaching_bullets.json").is_file():
        raise Blocked("The saved digest is missing its verified quiz or explanation bullets")

    _sync_folder(drive, day_folder, "editorial-preparation", prep)
    public_pdf = output / f"swayamprep_daily_digest_{edition}.pdf"
    public_md = output / "grand_master_final_verified.md"
    _copy_verified(pdf, public_pdf)
    _copy_verified(markdown, public_md)
    send_finished(drive, edition, public_pdf, public_md)
    publish_ready_pdf_to_telegram(drive, edition)
    log("cloud_digest_complete", edition=edition, questions=result.get("questions"),
        articles=result.get("articles"), pdf_sha256=sha(public_pdf))
    return True


def _restore_preparation(drive: Drive, edition: str, output: Path) -> Path:
    finished = drive.find(root_folder(drive, "finished-digests"), edition)
    if not finished:
        raise Blocked(f"No finished digest was published for {edition}")
    folder = drive.find(finished["id"], "editorial-preparation")
    if not folder:
        raise Blocked("The verified digest has no saved quiz/script inputs in Drive")
    prep = output / "editorial-preparation"
    _restore_folder(drive, folder["id"], prep)
    if not (prep / "preparation_complete.json").is_file():
        raise Blocked("The Drive preparation bundle is incomplete")
    if load(prep / "preparation_complete.json").get("edition") != edition:
        raise Blocked("The Drive preparation bundle is for a different edition")
    return prep


def _render_key(manifest: dict, prep: Path, audio: Path, music: Path) -> str:
    files = [
        prep / "quiz.json", prep / "teaching_bullets.json", prep / "teaching_scripts.json",
        audio / "timeline.json", audio / "voice.wav", music,
        corridor_pilot.INTRO, corridor_pilot.AMBIENT,
        kinetic_prism_daily.TEMPLATE,
        kinetic_prism_daily.THUMBNAIL_TEMPLATE,
        corridor_pilot.CORRIDOR,
        Path(kinetic_prism_daily.__file__), Path(corridor_pilot.__file__),
        Path(corridor_pilot.__file__).with_name("v3.py"),
        Path(corridor_pilot.__file__).with_name("kinetic_prism_pilot.py"),
        Path(corridor_pilot.__file__).parent / "renderer" / "kinetic_prism_bridge.js",
    ]
    values = {"digest": manifest["files"], "voice": os.getenv("VIDEO_VOICE") or "voice_wnvvhqox5fm1"}
    values["files"] = {str(path.name): sha(path) for path in files if path.is_file()}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _restore_video_artifacts(drive: Drive, folder: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    for row in drive.list(folder):
        if row.get("mimeType") != "application/vnd.google-apps.folder":
            drive.fetch(row["id"], output / row["name"])


def _archive_record(drive: Drive, edition: str, render_key: str) -> dict | None:
    folder = drive.find(root_folder(drive, "published-videos"), edition)
    index = drive.find(folder["id"], "archive.json") if folder else None
    if not index:
        return None
    rows = drive.json(index["id"]).get("videos", [])
    matches = [row for row in rows if row.get("render_key") == render_key]
    if len(matches) > 1:
        raise Blocked("The permanent Drive archive has duplicate records for this render")
    return matches[0] if matches else None


def _expire_temporary_audio(drive: Drive) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    root = root_folder(drive, "video-editions")
    for edition in drive.list(root):
        if edition.get("mimeType") != "application/vnd.google-apps.folder":
            continue
        checkpoint = drive.find(edition["id"], "audio-checkpoints")
        if checkpoint:
            drive.expire_media(checkpoint["id"], cutoff)


def video(edition: str, limit: int = 20, *, upload: bool = True, render_backend: str | None = None) -> Path | None:
    if os.getenv("VIDEO_FREE_GEMINI_CONFIRMED", "false").casefold() != "true":
        raise Blocked("Confirm the configured Gemini project/quota before starting cloud TTS")
    drive = Drive()
    output = ROOT / "outputs" / edition
    output.mkdir(parents=True, exist_ok=True)
    manifest = get_finished(drive, edition, output)
    if manifest is None:
        return None
    prep = _restore_preparation(drive, edition, output)
    quiz = load(prep / "quiz.json")
    if not isinstance(quiz, list) or not quiz:
        raise Blocked("The verified digest contains no accepted questions for a video")
    count = min(limit, len(quiz), 20)

    edition_root = drive.folder(root_folder(drive, "video-editions"), edition)
    youtube = None
    if upload:
        youtube = YouTube(drive, edition_root)
        youtube.authorize()
        existing = youtube.saved()
        if existing.get("state") == "private_review":
            log("youtube_private_episode_already_ready", edition=edition,
                video_id=existing.get("video_id"))
            return None
    checkpoint = drive.folder(edition_root, "audio-checkpoints")
    _expire_temporary_audio(drive)
    audio_dir = output / "corridor-pilot"
    audio_dir.mkdir(parents=True, exist_ok=True)
    store = Store(drive, checkpoint)
    corridor_pilot.run(edition, count, None, kinetic_only=True, checkpoint_store=store)
    for name in ("api_usage.json", "alignment_summary.json", "timeline.json", "answer_key.md",
                 "odia_script.md", "storyboard.json"):
        item = audio_dir / name
        if item.is_file():
            drive.put(checkpoint, item, name)
    music = audio_dir / "obsidian_ambient_bed_30s.wav"
    key = _render_key(manifest, prep, audio_dir, music)
    video_dir = output / "kinetic-prism-review"
    video_dir.mkdir(parents=True, exist_ok=True)
    render_folder = drive.folder(edition_root, f"kinetic-prism-{key[:20]}")

    archive = _archive_record(drive, edition, key)
    if archive:
        if archive.get("name") != f"swayamprep-video-{edition}-{key[:20]}.mp4":
            raise Blocked("Permanent video archive name does not match its render record")
        published_day = drive.find(root_folder(drive, "published-videos"), edition)
        archived_file = drive.find(published_day["id"], archive["name"])
        if not archived_file:
            raise Blocked("Video archive index points to a missing MP4")
        video_path = video_dir / archive["name"]
        expected_sha = archive.get("sha256")
        local_rendered = video_dir / f"swayamprep_{count}mcq_kinetic_prism_{edition}.mp4"
        if video_path.is_file() and sha(video_path) == expected_sha:
            pass
        elif local_rendered.is_file() and sha(local_rendered) == expected_sha:
            _copy_verified(local_rendered, video_path)
        else:
            drive.fetch(archived_file["id"], video_path)
            if sha(video_path) != expected_sha:
                raise Blocked("Permanent video archive checksum failed")
        _restore_video_artifacts(drive, render_folder, video_dir)
    else:
        video_path = kinetic_prism_daily.run(
            edition, input_dir=audio_dir, output_dir=video_dir, music_path=music, backend=render_backend)
        for name in VIDEO_META:
            item = video_dir / name
            if item.is_file():
                drive.put(render_folder, item, name)
        timeline = load(video_dir / "timeline.json")
        archive_final_video(drive, edition, key, video_path, timeline)
        archive = _archive_record(drive, edition, key)

    timeline = load(video_dir / "timeline.json")
    if len(timeline.get("items", [])) != count:
        raise Blocked("Rendered question count differs from the selected quiz count")
    if upload:
        if not (video_dir / "thumbnail.jpg").is_file() or not (video_dir / "captions.vtt").is_file():
            raise Blocked("Private YouTube upload requires a generated thumbnail and captions")
        saved = youtube.saved()
        if saved.get("render_key") and saved["render_key"] != key:
            raise Blocked("A different render is already associated with this edition's YouTube upload")
        state = youtube.private_upload(video_path, manifest, timeline)
        state.update(render_key=key, pilot=count < 20)
        youtube.persist(state)
        youtube.finalize(state, video_dir, schedule=False)
    log("cloud_video_complete", edition=edition, questions=count, render_key=key,
        drive_archive=archive.get("name") if archive else None,
        youtube_private=upload)
    return video_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    digest_cli = sub.add_parser("digest")
    digest_cli.add_argument("--date", default=datetime.now(IST).date().isoformat())
    video_cli = sub.add_parser("video")
    video_cli.add_argument("--date", default=datetime.now(IST).date().isoformat())
    video_cli.add_argument("--limit", type=int, choices=range(1, 21), default=20)
    video_cli.add_argument("--upload", action="store_true", help="Upload to YouTube as private")
    video_cli.add_argument("--render-backend", choices=("local", "modal"), default=None,
                           help="Override VIDEO_RENDER_BACKEND (local or modal)")
    args = parser.parse_args()
    date.fromisoformat(args.date)
    if args.action == "digest":
        digest(args.date)
    else:
        video(args.date, args.limit, upload=args.upload, render_backend=args.render_backend)


if __name__ == "__main__":
    main()
