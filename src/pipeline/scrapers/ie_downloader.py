from __future__ import annotations

import base64
import os
import re
import sys
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from ..config import TOKEN_FILE, ROOT_DIR


def ensure_token_file() -> Path | None:
    """Ensure token.json exists, decoding from GMAIL_TOKEN_BASE64 if provided."""
    if TOKEN_FILE.exists():
        return TOKEN_FILE

    b64_val = os.getenv("GMAIL_TOKEN_BASE64")
    if b64_val:
        try:
            TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_FILE.write_bytes(base64.b64decode(b64_val))
            print(f"[INFO] Restored token.json from GMAIL_TOKEN_BASE64.")
            return TOKEN_FILE
        except Exception as exc:
            print(f"[ERROR] Failed to decode GMAIL_TOKEN_BASE64: {exc}")
    return None


def get_body_content(payload: dict[str, Any]) -> str:
    body = ""
    if "parts" in payload:
        for p in payload["parts"]:
            body += get_body_content(p)
    else:
        data = payload.get("body", {}).get("data", "")
        if data:
            try:
                body += base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="ignore")
            except Exception:
                pass
    return body


def download_file(url: str, out_path: Path) -> None:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": "https://accounts.indianexpress.com/medilogySDK/pdf-behind-sso/pdf.html",
    }
    with requests.get(url, headers=headers, stream=True) as r:
        r.raise_for_status()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        total = int(r.headers.get("Content-Length", 0))
        downloaded = 0
        with open(out_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 64):
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)


def download_ie_for_date(target_date: str, output_dir: Path | None = None) -> Path | None:
    """Download Indian Express e-paper PDF for target_date (YYYY-MM-DD).

    Checks local archives first. If missing, retrieves from Gmail API.
    """
    date_obj = datetime.strptime(target_date, "%Y-%m-%d").date()
    target_formatted = date_obj.strftime("%B %d, %Y")  # e.g. "October 30, 2026"
    short_date_str = date_obj.strftime("%d-%m-%Y")     # e.g. "30-10-2026"

    # 1. Check existing downloaded PDFs
    search_dirs = [
        ROOT_DIR / "indian express" / "downloaded_pdfs",
        ROOT_DIR / "data" / "raw" / target_date,
    ]
    if output_dir:
        search_dirs.insert(0, output_dir)

    for s_dir in search_dirs:
        if s_dir.exists():
            for f in s_dir.glob("*.pdf"):
                if short_date_str in f.name or target_date in f.name:
                    if f.stat().st_size > 1_000_000:
                        print(f"[INFO] Found existing Indian Express PDF: {f.name} ({f.stat().st_size / (1024*1024):.2f} MB)")
                        return f

    # 2. Query Gmail API
    token_path = ensure_token_file()
    if not token_path or not token_path.exists():
        print(f"[WARN] No valid Gmail token found. Checked {TOKEN_FILE}.")
        return None

    try:
        creds = Credentials.from_authorized_user_file(str(token_path))
        service = build("gmail", "v1", credentials=creds)

        query = 'subject:"The Indian Express E-paper"'
        results = service.users().messages().list(userId="me", q=query, maxResults=10).execute()
        messages = results.get("messages", [])

        target_out_dir = output_dir or (ROOT_DIR / "data" / "raw" / target_date)
        target_out_dir.mkdir(parents=True, exist_ok=True)

        for m in messages:
            msg_id = m["id"]
            msg = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
            headers = msg.get("payload", {}).get("headers", [])
            subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")

            # Match either exact date string or day/month
            if target_formatted.lower() in subject.lower() or short_date_str in subject:
                print(f"[INFO] Found matching issue email: {subject}")
                body = get_body_content(msg.get("payload", {}))
                filepath_match = re.search(r"filepath=([A-Za-z0-9+/=]+)", body)
                if filepath_match:
                    filepath_b64 = urllib.parse.unquote(filepath_match.group(1))
                    decoded_path = base64.b64decode(filepath_b64).decode("utf-8")
                    pdf_filename = decoded_path.split("/")[-1]
                    if not pdf_filename.endswith(".pdf"):
                        pdf_filename = f"ie_{target_date}.pdf"
                    out_file = target_out_dir / pdf_filename

                    redirect_url = "https://accounts.indianexpress.com/cron/check/pdf/redirect?f=" + urllib.parse.quote(decoded_path, safe="")
                    print(f"[INFO] Downloading Indian Express {pdf_filename}...")
                    download_file(redirect_url, out_file)
                    print(f"[SUCCESS] Downloaded: {out_file} ({out_file.stat().st_size / (1024*1024):.2f} MB)")
                    return out_file
    except Exception as exc:
        print(f"[ERROR] Failed to query Gmail API for Indian Express: {exc}")

    return None
