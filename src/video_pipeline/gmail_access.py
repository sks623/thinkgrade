"""Reconnect and preflight the read-only Gmail account used for e-paper delivery."""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit

import requests
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
IST = timezone(timedelta(hours=5, minutes=30))
TOKEN = Path(os.getenv("SWAYAMPREP_GMAIL_TOKEN_PATH") or (
    Path(os.getenv("LOCALAPPDATA") or (Path.home() / ".config")) / "SwayamPrep" / "gmail" / "token.json"
))
ROOT = Path(__file__).resolve().parents[2]
MAX_PDF_BYTES = 120 * 1024 * 1024
PUBLISHER = "accounts.indianexpress.com"
PDF_HOST = "pdf.indianexpress.com"
VIEWER = "/medilogySDK/pdf-behind-sso/pdf.html"
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/pdf,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
    "Referer": f"https://{PUBLISHER}{VIEWER}",
}


class GmailAccessError(RuntimeError):
    pass


def save_grant(path: Path, credentials):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, encoding="utf-8", mode="w", delete=False) as stream:
        temp = Path(stream.name)
        stream.write(credentials.to_json())
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def personal_client(path: Path):
    installed = json.loads(path.read_text(encoding="utf-8-sig")).get("installed")
    if not isinstance(installed, dict):
        raise GmailAccessError("Use the downloaded Google Desktop app OAuth client JSON.")
    for key, host in (("auth_uri", "accounts.google.com"), ("token_uri", "oauth2.googleapis.com")):
        uri = urlsplit(installed.get(key, ""))
        if uri.scheme != "https" or uri.netloc != host:
            raise GmailAccessError("The Desktop app file does not point to Google's OAuth endpoints.")
    return {"installed": installed}


def refresh(credentials):
    if not credentials.refresh_token:
        raise GmailAccessError("No offline Gmail grant. Reconnect Gmail.")
    try:
        credentials.refresh(Request())
    except RefreshError as exc:
        if "invalid_grant" in str(exc):
            raise GmailAccessError("Google rejected the Gmail refresh token. Reconnect Gmail or supply the edition PDF.") from None
        raise GmailAccessError("Could not refresh Gmail authorization. Check Google access and try again.") from None
    return credentials


def service(credentials):
    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


def connect(client_file, storage, *, open_browser=True, expected_account=None):
    from google_auth_oauthlib.flow import InstalledAppFlow

    # The library checks the OAuth state and binds the callback to this machine.
    flow = InstalledAppFlow.from_client_config(personal_client(client_file), [SCOPE],
                                               autogenerate_code_verifier=True)
    credentials = flow.run_local_server(host="127.0.0.1", port=0, open_browser=open_browser,
                                        timeout_seconds=300, access_type="offline", prompt="consent",
                                        success_message="Gmail authorization received. You can close this tab.")
    granted = credentials.granted_scopes or credentials.scopes or ()
    if set(granted) != {SCOPE}:
        raise GmailAccessError("Google did not grant exactly read-only Gmail access; no token saved.")
    refresh(credentials)
    with service(credentials) as gmail:
        profile = gmail.users().getProfile(userId="me").execute()
    if expected_account and profile.get("emailAddress", "").casefold() != expected_account.casefold():
        raise GmailAccessError("The signed-in mailbox did not match the expected account; no token saved.")
    save_grant(storage, credentials)


def load_grant(path: Path):
    grant_json = os.getenv("VIDEO_GMAIL_OAUTH_JSON")
    if grant_json:
        try:
            raw = json.loads(grant_json)
        except json.JSONDecodeError as exc:
            raise GmailAccessError("The configured read-only Gmail grant is not valid JSON.") from exc
    elif path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
    else:
        raise GmailAccessError("No saved read-only Gmail authorization. Run the connect command first.")
    if set(raw.get("scopes") or ()) != {SCOPE}:
        raise GmailAccessError("The saved authorization is not the read-only Gmail grant.")
    return Credentials.from_authorized_user_info(raw, [SCOPE])


def issue_query(edition: date):
    stamp = f"{edition:%B} {edition.day:02}, {edition.year}"
    plain_stamp = f"{edition:%B} {edition.day}, {edition.year}"
    return (f'from:subscribe@indianexpressonline.in subject:"The Indian Express E-paper Kolkata edition" '
            f'{{subject:"{stamp}" subject:"{plain_stamp}"}} '
            f'after:{edition-timedelta(days=1):%Y/%m/%d} before:{edition+timedelta(days=2):%Y/%m/%d}')


def issue_path(edition, root=ROOT):
    return root / "downloads" / str(edition) / "indian_express" / f"indian_express_{edition}.pdf"


def pdf_parts(part):
    body = part.get("body") or {}
    filename = part.get("filename") or ""
    if filename.lower().endswith(".pdf") and (body.get("attachmentId") or body.get("data")):
        yield body
    for child in part.get("parts") or ():
        yield from pdf_parts(child)


class MailLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "a" and (url := dict(attrs).get("href")):
            self.urls.append(url)


def edition_download_link(part, edition):
    body = (part.get("body") or {}).get("data")
    if part.get("mimeType") == "text/html" and body:
        links = MailLinks()
        try:
            links.feed(base64.urlsafe_b64decode(body + "==").decode("utf-8", errors="replace"))
        except binascii.Error:
            return None
        expected = f"https://{PDF_HOST}/pdfupload/subepaper/ie-kolkata-{edition:%d-%m-%Y}.pdf"
        for href in links.urls:
            try:
                viewer = urlsplit(href)
                if (viewer.scheme == "https"
                        and re.fullmatch(r"[a-z0-9]+\.r\.[a-z0-9-]+\.awstrack\.me", viewer.netloc)
                        and viewer.path.startswith("/L0/")):
                    viewer = urlsplit(unquote(viewer.path.split("/", 3)[2]))
                if (viewer.scheme, viewer.netloc, viewer.path) != ("https", PUBLISHER, VIEWER):
                    continue
                encoded = parse_qs(viewer.query).get("filepath", [])
                if len(encoded) != 1:
                    continue
                asset = base64.b64decode(encoded[0] + "=" * (-len(encoded[0]) % 4),
                                        altchars=b"-_", validate=True).decode("ascii")
            except (ValueError, binascii.Error):
                continue
            if asset == expected:
                # Use the publisher viewer's Download PDF route, not its internal asset URL.
                return f"https://{PUBLISHER}/cron/check/pdf/redirect?" + urlencode({"f": asset})
    for child in part.get("parts") or ():
        if url := edition_download_link(child, edition):
            return url
    return None


def download_issued_pdf(url):
    last_error = "The publisher's PDF download redirected too many times."
    try:
        with requests.Session() as session:
            session.headers.update(BROWSER_HEADERS)
            for attempt in range(3):
                current = url
                for _ in range(4):
                    target = urlsplit(current)
                    if target.scheme != "https" or target.netloc not in {PUBLISHER, PDF_HOST}:
                        raise GmailAccessError("The e-paper link redirected outside the publisher's download hosts.")
                    with session.get(current, stream=True, allow_redirects=False, timeout=(15, 35)) as response:
                        if response.is_redirect:
                            current = urljoin(current, response.headers["Location"])
                            continue
                        if response.status_code != 200:
                            server = response.headers.get("Server", "unknown")
                            cache = response.headers.get("X-Cache", "unknown")
                            last_error = (
                                f"The publisher's PDF download returned HTTP {response.status_code} "
                                f"(Server={server}, X-Cache={cache})."
                            )
                            if response.status_code in {403, 429, 500, 502, 503, 504} and attempt < 2:
                                time.sleep(2 * (attempt + 1))
                                break
                            raise GmailAccessError(last_error)
                        data = bytearray()
                        for chunk in response.iter_content(128 * 1024):
                            data.extend(chunk)
                            if len(data) > MAX_PDF_BYTES:
                                raise GmailAccessError("The publisher's PDF exceeded the configured download limit.")
                        return bytes(data)
                else:
                    last_error = "The publisher's PDF download redirected too many times."
                    break
    except requests.RequestException as exc:
        raise GmailAccessError(f"The Gmail link was found, but the publisher download failed ({type(exc).__name__}).") from None
    raise GmailAccessError(last_error)


def validate_ie_pdf(data, edition, *, structure_only=False):
    import fitz

    if not data.startswith(b"%PDF-") or len(data) > MAX_PDF_BYTES:
        return False
    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.is_encrypted or doc.is_repaired or not doc.page_count:
                return False
            if structure_only:
                return doc.is_pdf
            first = doc[0].get_text().casefold()
    except (ValueError, RuntimeError):
        return False
    month, number = edition.strftime("%B").casefold(), str(edition.day)
    stamp = rf"(?<!\w)(?:{month}\s*0?{number}|0?{number}\s*{month})\s*[,\-]?\s*{edition.year}(?!\d)"
    return bool(re.search(stamp, first) and "kolkata" in first and re.search(r"indian\s*express", first))


def save_issue(path, data, edition, *, structure_only=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        # Readers only see the finished file and a simultaneous download cannot replace it.
        os.link(temp, path)
    except FileExistsError:
        existing = path.read_bytes()
        if not (validate_ie_pdf(existing, edition, structure_only=True) if structure_only
                else validate_ie_pdf(existing, edition)):
            raise GmailAccessError("A file already exists at the output path and failed edition validation.")
    finally:
        temp.unlink(missing_ok=True)


def check(edition, storage, *, fetch=False, root=ROOT, output_dir=None, structure_only=False):
    path = issue_path(edition, root)
    if output_dir is not None:
        path = output_dir / path.name
    if fetch and path.is_file():
        if not validate_ie_pdf(path.read_bytes(), edition, structure_only=structure_only):
            raise GmailAccessError("A file already exists at the output path and failed edition validation.")
        return 0, 0, path
    credentials = refresh(load_grant(storage))
    with service(credentials) as gmail:
        api = gmail.users().messages()
        result = api.list(userId="me", q=issue_query(edition), maxResults=20).execute()
        messages = result.get("messages") or ()
        count, links = 0, []
        for item in messages:
            message = api.get(userId="me", id=item["id"], format="full").execute()
            payload = message.get("payload") or {}
            if fetch and (url := edition_download_link(payload, edition)) and url not in links:
                links.append(url)
            for body in pdf_parts(payload):
                count += 1
                if not fetch or body.get("size", 0) > MAX_PDF_BYTES:
                    continue
                content = body.get("data")
                if body.get("attachmentId"):
                    content = api.attachments().get(userId="me", messageId=item["id"],
                                                    id=body["attachmentId"]).execute().get("data")
                if not content:
                    continue
                data = base64.urlsafe_b64decode(content + "==")
                if not validate_ie_pdf(data, edition, structure_only=structure_only):
                    continue
                save_issue(path, data, edition, structure_only=structure_only)
                save_grant(storage, credentials)
                return len(messages), count, path
    save_grant(storage, credentials)
    for url in links:
        data = download_issued_pdf(url)
        if validate_ie_pdf(data, edition, structure_only=structure_only):
            save_issue(path, data, edition, structure_only=structure_only)
            return len(messages), count, path
    if links:
        raise GmailAccessError("The publisher link did not return a PDF that verifies as the requested Kolkata edition.")
    return len(messages), count, None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    auth = modes.add_parser("connect", help="Run a one-time Google consent flow and save a private grant.")
    auth.add_argument("--client", type=Path, required=True)
    auth.add_argument("--no-browser", action="store_true")
    auth.add_argument("--account", help="Reject a sign-in to a different Google account.")
    for mode, description in (("check", "Check read-only Gmail and count exact-edition PDF attachments."),
                              ("fetch", "Save the exact edition from its Gmail attachment or issued download link.")):
        probe = modes.add_parser(mode, help=description)
        probe.add_argument("--date", type=date.fromisoformat, default=datetime.now(IST).date())
        if mode == "fetch":
            probe.add_argument("--output-dir", type=Path, help="Save to an isolated directory instead of the pipeline input.")
    args = cli.parse_args()
    try:
        if args.mode == "connect":
            connect(args.client, TOKEN, open_browser=not args.no_browser, expected_account=args.account)
            print("Read-only Gmail connected. Google accepted the refresh token.")
        else:
            output_dir = getattr(args, "output_dir", None)
            messages, attachments, saved = check(args.date, TOKEN, fetch=args.mode == "fetch", output_dir=output_dir)
            if saved:
                print(f"Verified Indian Express PDF: {saved}")
                return 0
            print(f"Read-only Gmail refresh passed. Kolkata edition {args.date}: "
                  f"{messages} matching email(s), {attachments} PDF attachment(s).")
            if args.mode == "fetch":
                path = issue_path(args.date)
                print(f"No verified attachment or edition link. Supply the authorized PDF at: "
                      f"{output_dir / path.name if output_dir else path}")
                return 2
            return 0 if messages else 2
    except GmailAccessError as exc:
        print(str(exc))
        return 1
    except HttpError as exc:
        print(f"Google Gmail API returned HTTP {exc.status_code}. Verify the Gmail API is enabled for this project.")
        return 1
    except (ValueError, OSError, ImportError) as exc:
        print(f"Gmail setup did not complete ({type(exc).__name__}). No new authorization was saved.")
        return 1
    except Exception as exc:
        print(f"Gmail setup did not complete ({type(exc).__name__}). Restart the local consent flow.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
