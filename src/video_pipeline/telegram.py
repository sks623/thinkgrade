from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import requests

from .content import Blocked, sha
from .providers import log, required

MAX_DOCUMENT_BYTES = 50 * 1024 * 1024


class TelegramPublisher:
    def __init__(self, drive, parent: str):
        self.drive = drive
        self.parent = parent
        self.token = required("TELEGRAM_BOT_TOKEN")
        self.channel = required("VIDEO_TELEGRAM_CHANNEL")
        self.session = requests.Session()

    def publish_pdf(self, pdf: Path, edition: str, covered: str) -> dict:
        if not pdf.is_file() or pdf.stat().st_size == 0:
            raise Blocked("Telegram PDF is missing or empty")
        if pdf.stat().st_size > MAX_DOCUMENT_BYTES:
            raise Blocked("Digest PDF exceeds Telegram Bot API's 50 MB document limit")

        digest = sha(pdf)
        state_row = self.drive.find(self.parent, "telegram-post.json")
        state = self.drive.json(state_row["id"]) if state_row else {}
        if state.get("status") == "sent":
            if state.get("sha256") != digest or state.get("edition") != edition:
                raise Blocked("A different Telegram PDF is already recorded for this edition")
            log("telegram_already_posted", edition=edition, message_id=state.get("message_id"))
            return state
        if state.get("status") in {"sending", "unknown"}:
            raise Blocked("Telegram send outcome is uncertain; check the channel before retrying")

        record = {"version": 1, "status": "sending", "edition": edition,
                  "sha256": digest, "started_at": datetime.now(timezone.utc).isoformat()}
        self.drive.put_json(self.parent, "telegram-post.json", record)
        caption = f"SwayamPrep Daily Current Affairs | {edition}\nCoverage date: {covered}"
        try:
            with pdf.open("rb") as stream:
                response = self.session.post(
                    f"https://api.telegram.org/bot{self.token}/sendDocument",
                    data={"chat_id": self.channel, "caption": caption},
                    files={"document": (pdf.name, stream, "application/pdf")}, timeout=120,
                )
        except requests.RequestException as exc:
            record.update(status="unknown", error=type(exc).__name__)
            self.drive.put_json(self.parent, "telegram-post.json", record)
            raise Blocked("Telegram connection ended before the send could be confirmed; check the channel") from None

        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 300 or body.get("ok") is not True:
            record.update(status="failed", http_status=response.status_code,
                          error_code=body.get("error_code"))
            self.drive.put_json(self.parent, "telegram-post.json", record)
            raise Blocked(f"Telegram rejected the digest PDF (HTTP {response.status_code})")

        message = body.get("result") or {}
        record.update(status="sent", message_id=message.get("message_id"),
                      sent_at=datetime.now(timezone.utc).isoformat())
        self.drive.put_json(self.parent, "telegram-post.json", record)
        log("telegram_pdf_posted", edition=edition, message_id=record["message_id"])
        return record
