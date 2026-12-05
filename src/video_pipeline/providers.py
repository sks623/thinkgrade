from __future__ import annotations

import base64
import io
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests

from .content import Blocked
from .prompts import TTS_STYLE

DEEPSEEK = "https://api.deepseek.com"
GEMINI = "https://generativelanguage.googleapis.com/v1beta"
ZAI = "https://api.z.ai/api/paas/v4/chat/completions"
MCQ_MODEL = "deepseek-flash"
SCRIPT_MODEL = "gemini-4-hydrogen"
TTS_MODEL = "gemini-3.8-flash-tts"
DEFAULT_VOICE = "voice_wnvvhqox5fm1"


def log(event: str, **fields) -> None:
    print(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "event": event, **fields}, ensure_ascii=True), flush=True)


def required(name: str) -> str:
    if not (value := os.getenv(name)):
        raise Blocked(f"Missing setting: {name}")
    return value


def http(session, operation: str, method: str, url: str, *,
         retry: bool = True, timeout: int = 120, **kwargs):
    for attempt in range(1, 4 if retry else 2):
        try:
            response = session.request(method, url, timeout=timeout, **kwargs)
        except requests.RequestException:
            if not retry or attempt == 3:
                raise Blocked(f"{operation}: connection failed; outcome may be unknown") from None
            delay = 10 * attempt
        else:
            log("http", operation=operation, status=response.status_code, attempt=attempt)
            if response.status_code < 300:
                return response
            if response.status_code in (402, 429) or response.status_code not in (500, 502, 503, 504) or not retry or attempt == 3:
                try:
                    error = response.json().get("error", {})
                except (ValueError, AttributeError):
                    error = {}
                message = re.sub(r"(?:AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{16,})", "[REDACTED]",
                                 str(error.get("message", "")))[:320]
                retry_after = response.headers.get("Retry-After", "")[:48]
                event_name = "http_quota" if response.status_code in (402, 429) else "http_error"
                log(event_name, operation=operation, status=response.status_code,
                    retry_after=retry_after or None, error_status=error.get("status") or error.get("code"),
                    message=message or "Provider did not include an error description")
                detail = f"; retry after {retry_after}s" if retry_after.isdigit() else ""
                if message:
                    detail += f"; {message}"
                raise Blocked(f"{operation}: HTTP {response.status_code}{detail}")
            raw_delay = response.headers.get("Retry-After", "")
            delay = max(10 * attempt, int(raw_delay)) if raw_delay.isdigit() else 10 * attempt
            if delay > 60:
                raise Blocked(f"{operation}: provider requested a longer cooldown")
        log("retry_wait", operation=operation, seconds=delay)
        time.sleep(delay)
    raise AssertionError("unreachable")


class DeepSeek:
    def __init__(self, usage=None):
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {required('VIDEO_DEEPSEEK_API_KEY')}"
        self.usage = usage

    def credit(self, reserve: Decimal) -> None:
        response = http(self.session, "deepseek_balance", "GET", f"{DEEPSEEK}/user/balance").json()
        available = next((Decimal(row["total_balance"]) for row in response.get("balance_infos", [])
                          if row.get("currency") == "USD"), Decimal(0))
        if not response.get("is_available") or available < reserve:
            raise Blocked("DeepSeek existing credit is insufficient; no top-up or fallback")

    def upload(self, pdf: Path, edition_hash: str, pages: int) -> str:
        filename = f"swayamprep-{edition_hash}.pdf"
        files = http(self.session, "deepseek_find_pdf", "GET", f"{DEEPSEEK}/files").json()
        for row in files.get("data", []):
            if row.get("filename") == filename and row.get("purpose") == "text_recognition":
                return row["id"]
        with pdf.open("rb") as stream:
            result = http(self.session, "deepseek_pdf", "POST", f"{DEEPSEEK}/files", retry=False,
                          timeout=260, data={"purpose": "text_recognition"},
                          files={"file": (filename, stream, "application/pdf")}).json()
        if self.usage:
            self.usage.record("pdf_parse", pages=pages)
        return result["id"]

    def json(self, prompt: str, payload, *, file_id: str = "", max_tokens: int = 14000, stage=None, stream=False):
        content = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]
        if file_id:
            content.insert(0, {"type": "file", "file_id": file_id})
        body = {"model": MCQ_MODEL, "max_tokens": max_tokens, "thinking": {"type": "disabled"},
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": content}]}
        if stream:
            body.update(stream=True, stream_options={"include_usage": True})
        for attempt in range(2):
            response = http(self.session, stage or "deepseek_questions", "POST", f"{DEEPSEEK}/chat/completions",
                            timeout=240, json=body, stream=stream)
            if stream:
                usage, finish, text = {}, None, []
                with response:
                    for line in response.iter_lines():
                        if not line.startswith(b"data:"):
                            continue
                        data = line[5:].strip()
                        if data == b"[DONE]":
                            break
                        event = json.loads(data)
                        usage = event.get("usage") or usage
                        for choice in event.get("choices") or []:
                            text.append(choice.get("delta", {}).get("content") or "")
                            finish = choice.get("finish_reason") or finish
                if self.usage:
                    self.usage.record(stage, usage)
                if finish != "stop":
                    if attempt == 0:
                        log("json_retry", operation=stage or "deepseek_questions", reason=f"incomplete:{finish}")
                        continue
                    raise Blocked(f"DeepSeek returned incomplete streamed JSON ({finish})")
                try:
                    return decode_object("".join(text), "DeepSeek")
                except Blocked as exc:
                    if attempt == 0:
                        log("json_retry", operation=stage or "deepseek_questions", reason=str(exc))
                        continue
                    raise
            result = response.json()
            if self.usage:
                self.usage.record(stage or ("mcq" if file_id else "mcq_qa"), result.get("usage"))
            choice = (result.get("choices") or [{}])[0]
            if choice.get("finish_reason") != "stop":
                if attempt == 0:
                    log("json_retry", operation=stage or "deepseek_questions",
                        reason=f"incomplete:{choice.get('finish_reason')}")
                    continue
                raise Blocked("DeepSeek did not return a complete JSON response")
            try:
                return decode_object(choice["message"]["content"], "DeepSeek")
            except Blocked as exc:
                if attempt == 0:
                    log("json_retry", operation=stage or "deepseek_questions", reason=str(exc))
                    continue
                raise
        raise AssertionError("unreachable")


def decode_object(data: str, provider: str) -> dict:
    if not isinstance(data, str):
        raise Blocked(f"{provider} returned invalid JSON")
    cleaned = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", data.strip(), flags=re.I)
    decoder = json.JSONDecoder(strict=False)
    value = None
    for candidate in (cleaned,):
        try:
            value = decoder.decode(candidate)
            break
        except ValueError:
            start = candidate.find("{")
            if start != -1:
                try:
                    value, _ = decoder.raw_decode(candidate, start)
                    break
                except ValueError:
                    pass
    if value is None:
        log("json_decode_error", provider=provider, chars=len(cleaned),
            head=cleaned[:80], tail=cleaned[-80:])
        raise Blocked(f"{provider} returned invalid JSON") from None
    if not isinstance(value, dict):
        raise Blocked(f"{provider} returned an unexpected JSON shape")
    return value


def zai_scene(prompt, payload, *, model, usage=None, max_tokens=6500):
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {required('VIDEO_ZAI_API_KEY')}"
        response = http(session, "scene_glm", "POST", ZAI, retry=False, timeout=120, json={
            "model": model,
            "messages": [{"role": "system", "content": prompt},
                         {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
            "response_format": {"type": "json_object"},
            "thinking": {"type": "enabled"},
            "reasoning_effort": "low",
            "max_tokens": max_tokens,
        })
        result = decode_object(response.text, "Z.ai")
    if usage:
        usage.record("scene_glm", result.get("usage"))
    choice = next(iter(result.get("choices") or []), {})
    if result.get("model") != model or choice.get("finish_reason") != "stop":
        raise Blocked("Z.ai did not return a complete GLM-5.3 scene response")
    return decode_object(choice.get("message", {}).get("content"), "Z.ai")


class GoogleModels:
    def __init__(self, usage=None):
        self.session = requests.Session()
        self.session.headers["x-goog-api-key"] = required("VIDEO_GEMINI_API_KEY")
        self.voice = os.getenv("VIDEO_VOICE") or DEFAULT_VOICE
        self.usage = usage
        self._lock = threading.Lock()
        self._local = threading.local()

    def _speech_session(self):
        if threading.current_thread() is threading.main_thread():
            return self.session
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(self.session.headers)
            self._local.session = session
        return session

    def check_voice(self):
        if self.voice.startswith("voice_"):
            http(self.session, "voice_access", "GET", f"{GEMINI}/voices/{self.voice}")

    def narrate(self, prompt: str, payload, *, thinking: str | None = None, model=SCRIPT_MODEL,
                stage="hydrogen", max_tokens=10000):
        config = {"responseMimeType": "application/json", "maxOutputTokens": max_tokens}
        if thinking:
            config["thinkingConfig"] = {"thinkingLevel": thinking}
        result = http(self.session, "hydrogen_script" if stage == "hydrogen" else stage, "POST",
                      f"{GEMINI}/models/{model}:generateContent",
                      json={"systemInstruction": {"parts": [{"text": prompt}]},
                            "contents": [{"parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}],
                            "generationConfig": config}).json()
        if self.usage:
            self.usage.record(stage, result.get("usageMetadata"))
        candidate = next(iter(result.get("candidates", [])), {})
        if candidate.get("finishReason") != "STOP":
            raise Blocked("Hydrogen did not return a complete script")
        parts = candidate.get("content", {}).get("parts", [])
        return decode_object("".join(p.get("text", "") for p in parts if not p.get("thought")), "Hydrogen")

    def speech(self, texts: list[str], role: str, *, delivery: str | None = None) -> bytes:
        style = delivery if delivery is not None else TTS_STYLE[role]
        body = {"model": TTS_MODEL, "store": False,
                "input": [{"type": "user_input", "content": [
                    {"type": "text", "text": " <long pause> ".join(texts),
                     "annotations": [{"type": "speech_metadata", "style": style}]}]}],
                "response_format": {"type": "audio"}, "generation_config": {"speech_config": [
                    {"voice": self.voice}]}}
        last_error: Exception | None = None
        for attempt in range(4):
            try:
                response = http(self._speech_session(), "flash_tts", "POST", f"{GEMINI}/interactions",
                                timeout=180, json=body).json()
                if self.usage:
                    with self._lock:
                        self.usage.record("tts", response.get("usage"))
                chunks = [part for step in response.get("steps", []) if step.get("type") == "model_output"
                          for part in step.get("content", []) if part.get("type") == "audio"]
                if len(chunks) != 1 or not chunks[0].get("data"):
                    raise Blocked("Google TTS did not supply a complete audio clip")
                return base64.b64decode(chunks[0]["data"], validate=True)
            except (Blocked, ValueError) as exc:
                last_error = exc
                if attempt == 3:
                    raise
                retry_match = re.search(r"retry after (\d+)s", str(exc), re.I)
                wait = max(15 * (attempt + 1), int(retry_match.group(1)) + 2 if retry_match else 0)
                wait = min(wait, 90)
                log("tts_retry", role=role, attempt=attempt + 1, wait_seconds=wait, reason=str(exc)[:180])
                time.sleep(wait)
        raise last_error or Blocked("Google TTS failed")


def credentials(setting: str, scopes: list[str]):
    from google.oauth2.credentials import Credentials

    return Credentials.from_authorized_user_info(json.loads(required(setting)), scopes=scopes)


class Drive:
    def __init__(self):
        from googleapiclient.discovery import build

        self.api = build("drive", "v3", cache_discovery=False, credentials=credentials(
            "VIDEO_DRIVE_OAUTH_JSON", ["https://www.googleapis.com/auth/drive.file"]))

    def list(self, parent: str, name: str | None = None) -> list[dict]:
        # Escape Drive's query literals, not just the HTTP transport.
        def quote(value):
            return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"

        query = f"{quote(parent)} in parents and trashed = false"
        if name is not None:
            query += f" and name = {quote(name)}"
        token = None
        result = []
        while True:
            page = self.api.files().list(q=query, pageSize=100, pageToken=token,
                                         fields="nextPageToken,files(id,name,mimeType,size,modifiedTime)").execute(num_retries=2)
            result.extend(page["files"])
            if not (token := page.get("nextPageToken")):
                return result

    def find(self, parent: str, name: str) -> dict | None:
        rows = self.list(parent, name)
        if len(rows) > 1:
            raise Blocked(f"Duplicate Drive records: {name}")
        return rows[0] if rows else None

    def folder(self, parent: str, name: str) -> str:
        row = self.find(parent, name)
        if row:
            if row["mimeType"] != "application/vnd.google-apps.folder":
                raise Blocked(f"Expected a Drive folder: {name}")
            return row["id"]
        return self.api.files().create(body={"parents": [parent], "name": name,
                                "mimeType": "application/vnd.google-apps.folder"}, fields="id").execute()["id"]

    def fetch(self, file_id: str, destination: Path) -> None:
        from googleapiclient.http import MediaIoBaseDownload

        temporary = destination.with_suffix(destination.suffix + ".transfer")
        with temporary.open("wb") as handle:
            request = MediaIoBaseDownload(
                handle, self.api.files().get_media(fileId=file_id), chunksize=16 * 1024 * 1024)
            complete = False
            while not complete:
                _, complete = request.next_chunk(num_retries=5)
        temporary.replace(destination)

    def json(self, file_id: str):
        return json.loads(self.api.files().get_media(fileId=file_id).execute(num_retries=2))

    def put(self, parent: str, local: Path, name: str | None = None) -> str:
        from googleapiclient.http import MediaFileUpload

        name = name or local.name
        existing = self.find(parent, name)
        media = MediaFileUpload(str(local), resumable=True, chunksize=8 * 1024 * 1024)
        files = self.api.files()
        request = (files.update(fileId=existing["id"], media_body=media, fields="id") if existing
                   else files.create(body={"parents": [parent], "name": name}, media_body=media, fields="id"))
        return request.execute(num_retries=2)["id"]

    def put_json(self, parent: str, name: str, value) -> str:
        from googleapiclient.http import MediaIoBaseUpload

        existing = self.find(parent, name)
        media = MediaIoBaseUpload(io.BytesIO(json.dumps(value, ensure_ascii=False).encode()),
                                  mimetype="application/json")
        files = self.api.files()
        if existing:
            return files.update(fileId=existing["id"], media_body=media, fields="id").execute()["id"]
        return files.create(body={"parents": [parent], "name": name},
                            media_body=media, fields="id").execute()["id"]

    def permits_archive(self, proposed_bytes: int) -> bool:
        quota = self.api.about().get(fields="storageQuota").execute(num_retries=2).get("storageQuota", {})
        limit = int(quota.get("limit", 0))
        return bool(limit and limit - int(quota.get("usage", 0)) - proposed_bytes >= 1024**3)

    def expire_media(self, parent: str, cutoff: datetime) -> None:
        for row in self.list(parent):
            if (row["name"].startswith("video-media-") and
                    datetime.fromisoformat(row["modifiedTime"]) < cutoff):
                self.api.files().delete(fileId=row["id"]).execute()
