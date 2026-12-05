from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

from .content import Blocked, sha
from .providers import credentials, http, log, required

YOUTUBE = "https://www.googleapis.com/youtube/v3"
INSERT = "https://www.googleapis.com/upload/youtube/v3/videos"
IST = ZoneInfo("Asia/Kolkata")
MAX_TAG_CHARS = 480


def _format_day_label(raw: str) -> str:
    try:
        parsed = date.fromisoformat(str(raw))
        return f"{parsed.day} {parsed:%B %Y}"
    except ValueError:
        return str(raw)


def _episode_tags(day: date, edition_label: str, covered_label: str, timeline: dict) -> list[str]:
    candidates = [
        "Current Affairs Today IN ODIA",
        "Daily Current Affairs in Odia",
        "currentaffairs in odia",
        f"{edition_label} Current Affairs",
        f"{covered_label} Current Affairs",
        f"{day:%B %Y} Current Affairs",
        f"Current Affairs {day.year}",
        "SwayamPrep",
        "SwayamPrep Current Affairs",
        "Odia Current Affairs",
        "Odisha Current Affairs",
        "OPSC ASO Current Affairs",
        "OPSC OAS Current Affairs",
        "OSSC Current Affairs",
        "OSSSC Current Affairs",
        "Daily Current Affairs MCQ",
        "GK GS Current Affairs",
        "UPSC Current Affairs",
        "SSC Banking Current Affairs",
    ]
    for item in timeline.get("items", []):
        category = str(item.get("category") or "").strip()
        if category and not category.lower().startswith("chapter "):
            candidates.append(f"{category} Current Affairs")

    tags: list[str] = []
    seen: set[str] = set()
    used = 0
    for raw in candidates:
        clean = " ".join(re.sub(r"[<>]", "", raw).split())
        if not clean:
            continue
        key = clean.casefold()
        if key in seen:
            continue
        quoted_len = len(clean) + (2 if " " in clean else 0)
        extra = quoted_len + (1 if tags else 0)
        if used + extra > MAX_TAG_CHARS:
            continue
        seen.add(key)
        tags.append(clean)
        used += extra
    return tags


def episode_metadata(timeline, manifest):
    edition = manifest["edition"]
    day = date.fromisoformat(edition)
    edition_label = f"{day.day} {day:%B %Y}"
    covered_label = _format_day_label(manifest.get("covered") or edition)
    count = len(timeline["items"])
    marker = f"SwayamPrep edition ID: {edition}"
    title = f"Current Affairs Today IN ODIA | {edition_label} | Daily Current Affairs in odia"
    url = manifest.get("published_url") or "https://swayamprep.in"
    month_tag = f"#{day:%B}CurrentAffairs"

    description = [
        f"{edition_label} Current Affairs | currentaffairs in odia | {covered_label} Current Affairs | Daily Current Affairs {day.year} | OPSC ASO, OAS, OSSC & OSSSC | SwayamPrep",
        "",
        f"In this currentaffairs in odia session on SwayamPrep, revise the most important National, International, and Odisha news from {covered_label} through {count} exam-focused MCQs in English with timed quiz pauses and clear Odia explanations.",
        "Designed specifically for aspirants preparing for OPSC ASO, OAS (OPSC OCS), OSSC CGL & Combined Exams, OSSSC (RI, ARI, Amin, Forest Guard, Livestock Inspector), Odisha Police SI, UPSC, SSC, Banking, Railway, Defence, and other competitive exams.",
        "",
        "Session Highlights:",
        f"- {count} High-Yield Current Affairs MCQs (English Questions + Timed Countdown)",
        "- Detailed Exam-Point Odia Explanations & Answer Key",
        "- Covers Economy, Polity, Science & Tech, Defence, Environment, Awards, Sports & Odisha Affairs",
        "",
        f"Read the verified digest: {url}",
        "Join Telegram for Daily Digest PDF: https://t.me/swayamprep",
        "",
        marker,
        "",
        "Chapters:",
        "00:00 Welcome",
    ]
    last = 0
    chapters = []
    for event in timeline["scenes"]:
        start = event["start"] // timeline["fps"]
        if event["kind"] == "question" and start - last >= 10:
            chapters.append(f"{start//60:02d}:{start%60:02d} Question {event['item'] + 1}")
            last = start
    if len(chapters) >= 2:
        description.extend(chapters)

    description += [
        "",
        "Related Queries:",
        (
            f"{edition_label} current affairs, {covered_label} current affairs, currentaffairs in odia, "
            f"current affairs today in odia, daily current affairs in odia, daily current affairs {day.year}, "
            f"swayamprep current affairs, odia current affairs today, odisha current affairs {day.year}, "
            "opsc aso current affairs, opsc oas current affairs, ossc current affairs, osssc current affairs, "
            f"daily gk gs mcq questions, upsc ssc banking current affairs, {day:%B} current affairs {day.year}"
        ),
        "",
        (
            f"#SwayamPrep #CurrentAffairsInOdia #CurrentAffairsToday #DailyCurrentAffairs "
            f"#CurrentAffairs{day.year} {month_tag} #OdiaCurrentAffairs #OdishaCurrentAffairs "
            "#OPSC #OPSCASO #OAS #OSSC #OSSSC #CompetitiveExams"
        ),
    ]
    tags = _episode_tags(day, edition_label, covered_label, timeline)
    return marker, {
        "title": title,
        "description": "\n".join(description),
        "tags": tags,
        "categoryId": "27",
        "defaultLanguage": "en-IN",
        "defaultAudioLanguage": "or-IN",
    }


class YouTube:
    def __init__(self, drive, parent):
        from cryptography.fernet import Fernet
        from google.auth.transport.requests import AuthorizedSession

        self.cipher = Fernet(required("VIDEO_UPLOAD_STATE_KEY").encode())
        self.session = AuthorizedSession(credentials("VIDEO_YOUTUBE_OAUTH_JSON",
                                      ["https://www.googleapis.com/auth/youtube.force-ssl"]))
        self.channel = required("VIDEO_YOUTUBE_CHANNEL")
        self.drive, self.parent = drive, parent
        self.playlist = ""

    def get(self, resource, **params):
        return http(self.session, f"youtube_{resource}", "GET", f"{YOUTUBE}/{resource}", params=params).json()

    def authorize(self):
        accounts = self.get("channels", mine="true", part="contentDetails")
        if len(accounts["items"]) != 1 or accounts["items"][0]["id"] != self.channel:
            raise Blocked("YouTube OAuth is not connected to the configured channel")
        self.playlist = accounts["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

    def status(self, video_id):
        result = self.get("videos", id=video_id, part="snippet,status,processingDetails")
        if not result.get("items") or result["items"][0]["snippet"]["channelId"] != self.channel:
            raise Blocked("YouTube video could not be verified for this channel")
        return result["items"][0]

    def lookup(self, marker: str) -> str | None:
        result = self.get("playlistItems", playlistId=self.playlist, part="snippet,contentDetails", maxResults=50)
        video_ids = [item["contentDetails"]["videoId"] for item in result["items"]]
        if not video_ids:
            return None
        found = self.get("videos", id=",".join(video_ids), part="snippet")
        matches = [item["id"] for item in found["items"]
                   if marker in item["snippet"].get("description", "").splitlines()]
        if len(matches) > 1:
            raise Blocked("Multiple YouTube uploads already match this edition")
        return matches[0] if matches else None

    def saved(self):
        row = self.drive.find(self.parent, f"upload-{self.channel}.json")
        return self.drive.json(row["id"]) if row else {}

    def persist(self, state):
        self.drive.put_json(self.parent, f"upload-{self.channel}.json", state)

    def private_upload(self, video: Path, manifest, timeline) -> dict:
        marker, snippet = episode_metadata(timeline, manifest)
        state = self.saved()
        if state.get("video_id"):
            return state
        digest = sha(video)
        if state and state.get("media_sha256") != digest:
            raise Blocked("Upload already started for a different render; reconcile the previous attempt")
        if existing := self.lookup(marker):
            if not state:
                raise Blocked("An untracked YouTube upload already matches this edition; do not re-upload")
            state = {"video_id": existing, "state": "uploaded", "media_sha256": digest}
            self.persist(state)
            return state
        if not state:
            response = http(self.session, "youtube_start_upload", "POST", INSERT, retry=False,
                            params={"uploadType": "resumable", "part": "snippet,status",
                                    "notifySubscribers": "false"},
                            headers={"X-Upload-Content-Length": str(video.stat().st_size),
                                     "X-Upload-Content-Type": "video/mp4"},
                            json={"snippet": snippet, "status": {"privacyStatus": "private",
                                                                "containsSyntheticMedia": True}})
            state = {"state": "uploading", "media_sha256": digest,
                     "session": self.cipher.encrypt(response.headers["Location"].encode()).decode()}
            self.persist(state)
        uri = self.cipher.decrypt(state["session"].encode()).decode()
        if urlsplit(uri).scheme != "https" or urlsplit(uri).hostname not in (
                "www.googleapis.com", "youtube.googleapis.com"):
            raise Blocked("Invalid saved YouTube upload session")
        length = video.stat().st_size

        def _query_offset() -> requests.Response:
            for attempt in range(4):
                try:
                    return self.session.put(
                        uri, data=b"", timeout=45,
                        headers={"Content-Length": "0", "Content-Range": f"bytes */{length}"},
                        allow_redirects=False,
                    )
                except requests.RequestException as exc:
                    if attempt == 3:
                        raise Blocked(f"YouTube upload resume check failed ({type(exc).__name__})") from None
                    time.sleep(5 * (attempt + 1))
            raise AssertionError("unreachable")

        response = _query_offset()
        retries = 0
        while response.status_code == 308:
            match = re.fullmatch(r"bytes=0-(\d+)", response.headers.get("Range", ""))
            start = int(match[1]) + 1 if match else 0
            with video.open("rb") as stream:
                stream.seek(start)
                data = stream.read(8 * 1024 * 1024)
            if not data:
                raise Blocked("YouTube upload acknowledgement is incomplete")
            try:
                response = self.session.put(
                    uri, data=data, timeout=(20, 180), allow_redirects=False,
                    headers={"Content-Type": "video/mp4",
                             "Content-Range": f"bytes {start}-{start+len(data)-1}/{length}"},
                )
            except requests.RequestException as exc:
                if retries >= 5:
                    raise Blocked(f"YouTube upload timed out at byte {start}: {type(exc).__name__}") from None
                retries += 1
                log("youtube_upload_retry", error=type(exc).__name__, offset=start, attempt=retries)
                time.sleep(min(30, 5 * retries))
                response = _query_offset()
                continue
            if response.status_code in (500, 502, 503, 504):
                if retries >= 5:
                    break
                retries += 1
                log("youtube_upload_retry", status=response.status_code, offset=start, attempt=retries)
                time.sleep(min(30, 5 * retries))
                response = _query_offset()
                continue
            log("youtube_upload_progress", uploaded_mb=round((start + len(data)) / (1024 * 1024), 1),
                total_mb=round(length / (1024 * 1024), 1),
                percent=round(min(100.0, ((start + len(data)) / max(1, length)) * 100), 1))
            if response.status_code == 308 and response.headers.get("Range", "") == (
                    f"bytes=0-{start-1}" if start else ""):
                raise Blocked("YouTube upload made no progress; resume next run")
            retries = 0
        if response.status_code not in (200, 201):
            raise Blocked(f"YouTube upload HTTP {response.status_code}; resume or reconcile before another insert")
        state = {"state": "uploaded", "video_id": response.json()["id"], "media_sha256": digest}
        self.persist(state)
        log("youtube_private_uploaded", video_id=state["video_id"])
        return state

    def finalize(self, state, directory: Path, schedule: bool):
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload

        identifier = state["video_id"]
        api = build("youtube", "v3", cache_discovery=False, credentials=self.session.credentials)
        progress = None
        status = {}
        for attempt in range(12):
            video = self.status(identifier)
            status = video["status"]
            if status["privacyStatus"] == "public" or status.get("publishAt"):
                log("youtube_already_released_or_scheduled", video_id=identifier)
                return
            if status.get("privacyStatus") != "private" and not schedule:
                api.videos().update(part="status", body={"id": identifier, "status": {
                    "privacyStatus": "private", "containsSyntheticMedia": True}}).execute()
                status["privacyStatus"] = "private"
            upload_status = status.get("uploadStatus")
            progress = video.get("processingDetails", {}).get("processingStatus")
            if progress in ("failed", "terminated") or upload_status in ("rejected", "failed", "deleted"):
                raise Blocked(f"YouTube processing: {progress or upload_status or 'failed'}")
            if progress == "succeeded" or upload_status in ("uploaded", "processed"):
                break
            log("youtube_processing_wait", video_id=identifier, status=progress or upload_status or "pending", attempt=attempt + 1)
            time.sleep(5)
        else:
            raise Blocked(f"YouTube upload incomplete: {progress or status.get('uploadStatus') or 'pending'}")
        if not state.get("thumbnail"):
            api.thumbnails().set(videoId=identifier, media_body=MediaFileUpload(
                str(directory / "thumbnail.jpg"), mimetype="image/jpeg")).execute(num_retries=2)
            state["thumbnail"] = True
            self.persist(state)
        if not state.get("captions"):
            tracks = api.captions().list(part="snippet", videoId=identifier).execute()["items"]
            name = "SwayamPrep Odia + English"
            existing = next((row for row in tracks if row["snippet"].get("name") == name), None)
            caption = existing or api.captions().insert(part="snippet", body={"snippet": {
                "name": name, "language": "or", "videoId": identifier, "isDraft": False}},
                media_body=MediaFileUpload(str(directory / "captions.vtt"),
                                           mimetype="text/vtt")).execute()
            for _ in range(4):
                if caption["snippet"].get("status") == "serving":
                    break
                time.sleep(5)
                tracks = api.captions().list(part="snippet", videoId=identifier).execute()["items"]
                caption = next((row for row in tracks if row["snippet"].get("name") == name), caption)
            if caption["snippet"].get("status") != "serving":
                raise Blocked("YouTube captions are not serving yet")
            state["captions"] = True
            self.persist(state)
        if schedule:
            when = datetime.now(IST).replace(hour=19, minute=30, second=0, microsecond=0)
            if (when - datetime.now(IST)).total_seconds() < 300:
                when += timedelta(days=1)
            api.videos().update(part="status", body={"id": identifier, "status": {
                "privacyStatus": "private", "publishAt": when.isoformat(),
                "containsSyntheticMedia": True}}).execute()
            state["state"] = "scheduled"
            state["publish_at"] = when.isoformat()
        else:
            if status.get("privacyStatus") != "private":
                api.videos().update(part="status", body={"id": identifier, "status": {
                    "privacyStatus": "private", "containsSyntheticMedia": True}}).execute()
            state["state"] = "private_review"
        self.persist(state)
        log("youtube_ready", video_id=identifier, state=state["state"])
