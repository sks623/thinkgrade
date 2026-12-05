"""Prepare a verified daily digest and print quiz without synthesizing audio."""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from datetime import timezone, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import fitz
import requests
from dotenv import load_dotenv

from . import prompts
from .categories import (CATEGORIES, CATEGORY_ORDER, PDF_TAG_COLORS, PDF_TAGS,
                         canonical_category, chapter_category, compose_article_prompt)
from .__main__ import Store, load_workbook_keys, stdout_utf8
from .content import (Blocked, candidates, contains, dates, dump, load, normalize, read_articles, sha,
                      validate_candidates)
from .gmail_access import ROOT, TOKEN, check, issue_path
from .providers import GEMINI, DeepSeek, GoogleModels, SCRIPT_MODEL, decode_object, http, log
from .teaching import GROUPS, teaching_inputs
from .usage import Usage
from .v3 import story, write_review
from .v3_content import (INTRO_PROMPT, SCRIPT_PROMPT, THEMES, balance_options,
                         validate_bullets, validate_daily_intro, validate_script)

FILTER_RULES = ROOT / "new filtering.md"
EDITORIAL_RULES = ROOT / "strict prompt rules .md"
OBSERVANCES = (
    ROOT / "notes" / "video_pipeline" / "observances.json"
    if (ROOT / "notes" / "video_pipeline" / "observances.json").is_file()
    else ROOT / "thinkgrade-pipeline" / "data" / "static" / "observances.json"
)
OBSERVANCE_EDITIONS = ROOT / "notes" / "video_pipeline" / "observance_editions.json"
HYDROGEN_MAX_OUTPUT = 65536
DEEPSEEK_MAX_OUTPUT = 384000
IST = ZoneInfo("Asia/Kolkata")
ODISHA_RSS = "https://www.newindianexpress.com/states/odisha/rssfeed/?id=171&getXmlFeed=true"
PUBLIC_FILTER = """Apply the supplied UPSC/OPSC relevance rubric to each source
record independently. Every input ID must appear once. Do not rewrite the
news. Use JSON {"items":[{"id":"input ID","allowed":true,"category":"one exact category from the list",
"reason":"brief reason"}]}. Choose only from these categories, using the story's primary exam subject:
""" + "; ".join(CATEGORIES) + """. Never invent, combine, or return any other category label.
Use Odisha Supplement only when the story is primarily Odisha-specific."""
ARTICLE = """Write the SwayamPrep daily digest from the approved input manifest.
Write exactly one article for each manifest item, using the listed ID, or give
that item a reasoned skip if a standalone factual story cannot be supported.
Only the attached newspaper's allowed articles and supplied source records are
eligible. Preserve exact dates, numbers, entities and qualifications. The
background and static points are proposed claims, not checked facts. Omit any
uncertain claims. No invented content, no external knowledge in the current
news, no source footers. Follow the supplied editorial format by category.
Return valid JSON only: {"items":[{"id":"input ID","headline":"any precise exam headline",
"bluf":"40 to 60 words","pointers":["self-contained exam point"],
"details":["paragraph"],"background":["atomic claim"],"static":["atomic claim"]}],
"skipped":[{"id":"input ID","reason":"why"}]}. Keep 4-7 distinct pointers,
1-3 detailed paragraphs and no more than three context claims altogether."""
CHECK = """Verify each Background and Static GK claim as of the covered date.
Search only for evidence from the responsible government, regulator, institution,
UN agency, law, or original report. Do not change current news or infer an answer
from a headline. For each ID return one decision. Write a brief corrected claim
only if directly supported; otherwise remove it. Use a direct authoritative URL
for each kept or corrected claim. Return only JSON:
{"items":[{"id":"claim ID","status":"keep|correct|remove","text":"verified claim",
"url":"https://authoritative-source","reason":"short reason"}]}.
If reliable evidence is not available, return remove. Use the search tool."""
IMPORTANT_DAYS_CHECK = """Search official UN, UNESCO, WHO, or government portals
for each listed observance on the covered date and year. Find only facts directly
verified for that year's observance: the official theme, special panel/event title,
organizing/proclaiming body, and key current-year announcement if any. Do not guess
or invent a theme from a previous year. Return only JSON:
{"items":[{"id":"DAY ID","verified":true,"bluf":"1-2 sentence exam summary",
"pointers":["verified fact 1","verified fact 2"],"url":"https://authoritative-source",
"sources":["https://authoritative-source"]}]}.
If no current-year theme or event organizer can be verified on official sources,
return verified:false with pointers only from official proclamation history if confirmed."""


class Ledger(Usage):
    def __init__(self, directory, cap):
        super().__init__(directory)
        self.cap = cap

    def reserve(self, stage, amount="0.04"):
        spent = sum(Decimal(r["standard_price_estimate_usd"] or 0) for r in self.rows)
        if self.cap is not None and spent + Decimal(amount) > self.cap:
            raise Blocked(f"Estimated cost limit ${self.cap}: stopped before {stage} (used ${spent:.4f})")
        log("preparation_stage", stage=stage, estimated_spend_usd=str(spent))

def groups(rows, size):
    return (rows[i:i + size] for i in range(0, len(rows), size))


def cache_at(directory, stage, identity, action):
    fingerprint = sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    path = directory / f"{stage}-{fingerprint}.json"
    if path.is_file():
        log("preparation_cache_hit", stage=stage)
        return load(path)
    value = action()
    dump(path, value)
    return value


def sse_json(lines):
    data = []
    for line in lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            message = "\n".join(data)
            data.clear()
            if message == "[DONE]":
                return
            yield json.loads(message)
    if data and data != ["[DONE]"]:
        yield json.loads("\n".join(data))


def newspaper(edition, *, fetch=True):
    path = issue_path(edition)
    if not path.is_file():
        if not fetch:
            raise Blocked("No local Kolkata edition for preflight; normal execution can check Gmail")
        _, _, saved = check(edition, TOKEN, fetch=True, structure_only=True)
        if not saved:
            raise Blocked("Waiting for the exact Kolkata edition in Gmail")
    with fitz.open(path) as paper:
        if not paper.is_pdf or paper.is_encrypted or paper.is_repaired or not paper.page_count:
            raise Blocked("The Indian Express PDF is invalid or cannot be read")
        return path, paper.page_count


class _TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        if data.strip():
            self.parts.append(data.strip())


def _plain_html(value):
    parser = _TextOnly()
    parser.feed(value or "")
    return " ".join(parser.parts)


def collect_public_sources(edition):
    _, source_day = dates(edition)
    covered = source_day.isoformat()
    target = ROOT / "downloads" / edition
    target.mkdir(parents=True, exist_ok=True)
    pib_path = target / f"pib_national_{covered}.json"
    pib_rows = []
    if pib_path.is_file():
        try:
            pib_rows = load(pib_path)
        except (OSError, json.JSONDecodeError):
            pib_rows = []
    pib_rows = [row for row in pib_rows if row.get("publication_date") == covered]
    if not pib_rows:
        legacy = ROOT / "downloads" / covered / f"pib_national_{covered}.json"
        if legacy.is_file():
            try:
                pib_rows = [row for row in load(legacy) if row.get("publication_date") == covered]
            except (OSError, json.JSONDecodeError):
                pib_rows = []
    if not pib_rows:
        log("source_collection_started", source="PIB", publication_date=covered)
        from src.pipeline.scrapers.pib_headless import scrape_national_pib
        pib_rows = [row for row in scrape_national_pib(covered)
                    if row.get("publication_date") == covered]
    if not pib_rows:
        raise Blocked(f"No exact-date PIB releases were collected for {covered}")
    dump(pib_path, pib_rows)
    log("source_collection_finished", source="PIB", publication_date=covered, items=len(pib_rows))

    odisha_path = target / f"odisha_feed_{edition}.json"
    odisha_rows = []
    if odisha_path.is_file():
        try:
            odisha_rows = [row for row in load(odisha_path) if row.get("publication_date") == covered]
        except (OSError, json.JSONDecodeError):
            odisha_rows = []
    if not odisha_rows:
        log("source_collection_started", source="Odisha RSS", publication_date=covered, url=ODISHA_RSS)
        try:
            response = requests.get(ODISHA_RSS, headers={
                "User-Agent": "Mozilla/5.0 SwayamPrep/1.0 (+https://swayamprep.in)",
                "Accept": "application/rss+xml, application/xml, text/xml;q=0.9,*/*;q=0.8",
            }, timeout=(15, 45))
            response.raise_for_status()
            feed = ET.fromstring(response.content)
            raw_count, rejected_dates = 0, 0
            for node in feed.findall(".//item"):
                raw_count += 1
                try:
                    published = parsedate_to_datetime(node.findtext("pubDate") or "")
                    if published.tzinfo is None or published.astimezone(IST).date().isoformat() != covered:
                        rejected_dates += 1
                        continue
                except (TypeError, ValueError, OverflowError):
                    rejected_dates += 1
                    continue
                title = _plain_html(node.findtext("title") or "")
                link = (node.findtext("link") or "").strip()
                body = ""
                for child in node:
                    if child.tag.lower().endswith("encoded") and child.text:
                        body = _plain_html(child.text)
                        break
                if not body:
                    body = _plain_html(node.findtext("description") or "")
                if title and link and body:
                    odisha_rows.append({"item_id": f"TNIE_ODI_{len(odisha_rows) + 1:03}",
                                        "source": "The New Indian Express (Odisha)",
                                        "publication_date": covered, "headline": title,
                                        "url": link, "full_text": body})
            log("source_collection_filtered", source="Odisha RSS", raw_items=raw_count,
                rejected_non_t1=rejected_dates, kept_exact_t1=len(odisha_rows), publication_date=covered)
        except (requests.RequestException, ET.ParseError) as exc:
            log("source_collection_warning", source="Odisha RSS", error=type(exc).__name__, publication_date=covered)
    if not odisha_rows:
        log("source_collection_started", source="PIB Odisha fallback", publication_date=covered)
        from src.pipeline.scrapers.pib_headless import scrape_odisha_pib
        odisha_rows = [row for row in scrape_odisha_pib(covered)
                       if row.get("publication_date") == covered]
    if not odisha_rows:
        raise Blocked(f"Odisha RSS and PIB Odisha returned no usable items published on {covered}")
    dump(odisha_path, odisha_rows)
    log("source_collection_finished", source="Odisha RSS", publication_date=covered, items=len(odisha_rows))


def source_rows(path, covered, prefix):
    if not path.is_file():
        raise Blocked(f"Missing collected source: {path.name}")
    result, seen = [], set()
    for row in load(path):
        if row.get("publication_date") != covered:
            continue
        title = row.get("headline") or row.get("title") or ""
        body = row.get("full_text") or ""
        identity = row.get("item_id") or row.get("url") or normalize(title)
        if not title or not body.strip() or identity in seen:
            continue
        seen.add(identity)
        result.append({"id": f"{prefix}-{len(result) + 1:03}", "headline": title,
                       "body": body, "url": row.get("url", ""), "group": prefix})
    if not result:
        raise Blocked(f"No usable, exact-date entries in {path.name}; cannot infer a clean empty scrape")
    log("preparation_source", source=prefix, covered=covered, articles=len(result))
    return result


class Prepare:
    def __init__(self, directory, cap):
        self.directory = directory
        self.ledger = Ledger(directory, cap)
        self.google = GoogleModels(self.ledger)
        self.seek = DeepSeek(self.ledger)

    def google_pdf(self, path):
        length = str(path.stat().st_size)
        media = "application/pdf"
        start = http(self.google.session, "google_pdf_start", "POST",
                     GEMINI.replace("/v1beta", "/upload/v1beta/files"), retry=False,
                     headers={"X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                              "X-Goog-Upload-Header-Content-Length": length,
                              "X-Goog-Upload-Header-Content-Type": media},
                     json={"file": {"display_name": path.name}})
        endpoint = start.headers["X-Goog-Upload-URL"]
        parsed = urlsplit(endpoint)
        if parsed.scheme != "https" or parsed.hostname != "generativelanguage.googleapis.com":
            raise Blocked("Unexpected Gemini file upload host")
        with path.open("rb") as raw:
            uploaded = http(self.google.session, "google_pdf_upload", "POST", endpoint, retry=False,
                            timeout=180, data=raw, headers={"Content-Length": length,
                            "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"})
        file = uploaded.json()["file"]
        return {"fileData": {"mimeType": media, "fileUri": file["uri"]}}

    def ask_google(self, stage, prompt, data, max_tokens=6500, *, pdf=None, grounding=False, reserve="0.07"):
        identity = [SCRIPT_MODEL, prompt, data, max_tokens, grounding, sha(pdf) if pdf else None]

        def request():
            self.ledger.reserve(stage, reserve)
            parts = [{"text": json.dumps(data, ensure_ascii=False)}]
            if pdf:
                parts.insert(0, self.google_pdf(pdf))
            config = {"maxOutputTokens": HYDROGEN_MAX_OUTPUT, "thinkingConfig": {"thinkingLevel": "LOW"}}
            body = {"systemInstruction": {"parts": [{"text": prompt}]},
                    "contents": [{"parts": parts}], "generationConfig": config}
            if grounding:
                body["tools"] = [{"google_search": {}}]
            else:
                config["responseMimeType"] = "application/json"
            endpoint = f"{GEMINI}/models/{SCRIPT_MODEL}"
            if grounding:
                response = http(self.google.session, stage, "POST", f"{endpoint}:generateContent",
                                timeout=240, json=body).json()
                events = (response,)
            else:
                response = http(self.google.session, stage, "POST", f"{endpoint}:streamGenerateContent?alt=sse",
                                timeout=240, json=body, stream=True)
                events = sse_json(response.iter_lines())
            meta, grounding_meta, finish, chunks = {}, {}, None, []
            try:
                for event in events:
                    meta = event.get("usageMetadata") or meta
                    candidate = next(iter(event.get("candidates", [])), {})
                    grounding_meta = candidate.get("groundingMetadata") or grounding_meta
                    finish = candidate.get("finishReason") or finish
                    chunks.extend(p.get("text", "") for p in candidate.get("content", {}).get("parts", [])
                                  if not p.get("thought"))
            finally:
                if not grounding:
                    response.close()
            self.ledger.record(stage, meta | {"grounding_queries": len(grounding_meta.get("webSearchQueries", []))})
            if finish != "STOP":
                reason = finish or "no candidate"
                raise Blocked(f"{stage}: incomplete Hydrogen response ({reason})")
            text = "".join(chunks).strip()
            text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text, flags=re.I)
            value = decode_object(text, "Hydrogen")
            if grounding:
                value["grounding"] = grounding_meta
            return value

        return cache_at(self.directory, stage, identity, request)

    def ask_seek(self, stage, prompt, data, max_tokens=5000, file_id=""):
        payload = [prompt, data, max_tokens, file_id]

        def request():
            self.ledger.reserve(stage, "0.10" if file_id else "0.05")
            self.seek.credit(Decimal("0.10") if file_id else Decimal("0.05"))
            if stage.startswith("prepare_digest_"):
                return self.seek.json(prompt, data, file_id=file_id, max_tokens=DEEPSEEK_MAX_OUTPUT, stage=stage,
                                      stream=True)
            return self.seek.json(prompt, data, file_id=file_id, max_tokens=max_tokens, stage=stage)

        return cache_at(self.directory, stage, payload, request)

    def seek_file(self, path, pages):
        def upload():
            self.ledger.reserve("pdf_parse", "0.03")
            self.seek.credit(Decimal("0.03"))
            return {"id": self.seek.upload(path, sha(path), pages)}

        return cache_at(self.directory, "newspaper_file", [sha(path), pages], upload)["id"]


def row_index(raw, expected, key="items"):
    rows = raw.get(key)
    if not isinstance(rows, list):
        raise Blocked(f"Missing {key} list")
    result = {}
    for row in rows:
        identifier = row.get("id") if isinstance(row, dict) else None
        if not isinstance(identifier, str) or identifier not in expected or identifier in result:
            raise Blocked(f"Unexpected or repeated ID in {key}")
        result[identifier] = row
    return result


def ie_filter(flow, paper, pages, edition, rule):
    rule = rule.replace("text of The Indian Express newspaper, page by page",
                        "original Indian Express PDF, attached to this request")
    rule += ("\nRead the attached raw PDF. Page numbers must be physical 1-based PDF pages. "
             "Include edition_date (YYYY-MM-DD), city as read in the PDF, and pages_reviewed (integer) "
             "at the outer JSON level. Do not quote or transcribe the newspaper. "
             "For each allowed headline, set category to exactly one of: "
             + "; ".join(CATEGORIES) + ". Do not return any other category label.")
    raw = flow.ask_google("prepare_ie_filter", rule, {"publication_date": edition, "pages": pages},
                          pdf=paper, max_tokens=24000, reserve="0.38")
    if (raw.get("edition_date") != edition or "kolkata" not in normalize(str(raw.get("city", "")))
            or raw.get("pages_reviewed") != pages):
        raise Blocked("Hydrogen did not confirm the expected Kolkata date and full page count")
    items = raw.get("articles")
    if not isinstance(items, list) or not items:
        raise Blocked("No Indian Express filtering decisions")
    allowed = []
    for index, row in enumerate(items, 1):
        numbers = re.findall(r"\d+", str(row.get("page_no", "")))
        score, decision = row.get("score"), row.get("decision")
        if (not numbers or any(not 1 <= int(p) <= pages for p in numbers)
                or not isinstance(row.get("headline"), str) or not row["headline"].strip()
                or type(score) is not int or not 0 <= score <= 10
                or decision != ("ALLOWED" if score >= 6 else "REJECTED")):
            raise Blocked(f"Malformed Indian Express filter decision #{index}")
        if decision == "ALLOWED":
            source_category = str(row.get("category", ""))
            allowed.append({"id": f"IE-{index:03}", "headline": row["headline"],
                            "pages": [int(x) for x in numbers],
                            "source_category": source_category,
                            "category": canonical_category(source_category, row["headline"], "IE"),
                            "group": "IE"})
    if not allowed:
        raise Blocked("No approved Indian Express headlines")
    return allowed


def _collect_rows(raw, expected, key="items"):
    rows = raw.get(key) if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return {}
    collected = {}
    for row in rows:
        identifier = row.get("id") if isinstance(row, dict) else None
        if isinstance(identifier, str) and identifier in expected and identifier not in collected:
            collected[identifier] = row
    return collected


def _validate_written_article(article):
    if any(not isinstance(article.get(key), str) or not article[key].strip() for key in ("headline", "bluf")):
        return "missing headline or BLUF"
    for key in ("pointers", "details", "background", "static"):
        if not isinstance(article.get(key), list) or any(not isinstance(s, str) or not s.strip() for s in article[key]):
            return f"bad {key}"
    if not article["pointers"]:
        return "no sourced exam pointers"
    return None


def filter_public(flow, rows, stage, rules):
    decisions = {}
    for batch in groups(rows, 14):
        remaining = list(batch)
        batch_decisions = {}
        for attempt in range(2):
            expected = {r["id"] for r in remaining}
            data = {"items": remaining} if attempt == 0 else {
                "items": remaining, "retry_attempt": attempt, "missing_ids": [r["id"] for r in remaining],
            }
            draft = flow.ask_seek(stage, rules + "\nFinal response instructions: " + PUBLIC_FILTER, data)
            for identifier, row in _collect_rows(draft, expected).items():
                if type(row.get("allowed")) is bool:
                    batch_decisions[identifier] = row
            remaining = [r for r in batch if r["id"] not in batch_decisions]
            if not remaining:
                break
            log("preparation_batch_retry", stage=stage, attempt=attempt + 1,
                remaining=[r["id"] for r in remaining])
        if remaining:
            raise Blocked(f"{stage} missed or invalidated source decisions")
        decisions.update(batch_decisions)
    dump(flow.directory / f"{stage}_decisions.json", decisions)
    selected = []
    for row in rows:
        decision = decisions[row["id"]]
        if not decision["allowed"]:
            continue
        source_category = str(decision.get("category", ""))
        selected.append(row | {"source_category": source_category,
                               "category": canonical_category(source_category, row.get("headline", ""),
                                                              row.get("group", ""))})
    return selected


def is_odisha(row):
    return canonical_category(row.get("category", ""), row.get("headline", ""),
                              row.get("group", "")) == "Odisha Supplement"


def write_articles(flow, stage, rows, rules, covered, file_id):
    written, skipped = [], []
    by_category = {category: [] for category in CATEGORIES}
    for row in rows:
        category = canonical_category(row.get("category", ""), row.get("headline", ""),
                                      row.get("group", ""))
        by_category[category].append(row | {"category": category})

    for category in CATEGORIES:
        category_rows = by_category[category]
        if not category_rows:
            continue
        try:
            prompt = compose_article_prompt(rules, category, ARTICLE)
        except ValueError as exc:
            raise Blocked(str(exc)) from exc
        category_slug = re.sub(r"[^a-z0-9]+", "_", category.casefold()).strip("_")
        for batch_number, batch in enumerate(groups(category_rows, 5), 1):
            expected = {row["id"]: row for row in batch}
            call_stage = f"{stage}_{category_slug}_batch_{batch_number:03}"
            resolved_items, resolved_skipped, issues = {}, {}, []
            remaining = list(batch)
            for attempt in range(3):
                data = {"covered": covered, "category": category,
                        "odisha_supplement": category == "Odisha Supplement", "manifest": remaining}
                if attempt > 0:
                    data["retry_attempt"] = attempt
                    data["missing_ids"] = [row["id"] for row in remaining]
                    if issues:
                        data["repair_feedback"] = "; ".join(issues)
                raw = flow.ask_seek(call_stage, prompt, data, max_tokens=18000,
                                    file_id=file_id if any(r["group"] == "IE" for r in remaining) else "")
                issues = []
                batch_expected = {row["id"] for row in remaining}
                for identifier, article in _collect_rows(raw, batch_expected, "items").items():
                    error = _validate_written_article(article)
                    if error:
                        issues.append(f"{identifier}: {error}")
                    else:
                        resolved_items[identifier] = article
                for identifier, reason_row in _collect_rows(raw, batch_expected, "skipped").items():
                    if identifier in resolved_items:
                        continue
                    if not isinstance(reason_row.get("reason"), str) or not reason_row["reason"].strip():
                        issues.append(f"{identifier}: skipped ID lacks a reason")
                    else:
                        resolved_skipped[identifier] = reason_row
                remaining = [row for row in batch
                             if row["id"] not in resolved_items and row["id"] not in resolved_skipped]
                if not remaining:
                    break
                log("preparation_batch_retry", stage=call_stage, attempt=attempt + 1,
                    remaining=[row["id"] for row in remaining], issues=issues)
            if remaining:
                missing_ids = ", ".join(row["id"] for row in remaining)
                raise Blocked(f"{call_stage} did not account for all approved input IDs ({missing_ids})")
            for row in batch:
                identifier = row["id"]
                if identifier in resolved_items:
                    written.append(resolved_items[identifier] | {"source": expected[identifier],
                                                                 "category": category,
                                                                 "odisha": category == "Odisha Supplement"})
                else:
                    skipped.append(resolved_skipped[identifier])
    dump(flow.directory / f"{stage}_skipped.json", skipped)
    return written


def checked_context(flow, articles, covered):
    audit = []
    for batch in groups(articles, 5):
        claims = {f"{a['id']}-{kind}-{i}": (a["headline"], kind, text)
                  for a in batch for kind in ("background", "static") for i, text in enumerate(a[kind], 1)}
        verified = {}
        if claims:
            answers, citations = {}, []
            remaining = dict(claims)
            for attempt in range(2):
                data = {"covered": covered, "claims": remaining} if attempt == 0 else {
                    "covered": covered, "claims": remaining, "retry_attempt": attempt,
                    "missing_ids": list(remaining),
                }
                raw = flow.ask_google("prepare_factcheck", CHECK, data, grounding=True, max_tokens=3800)
                answers.update(_collect_rows(raw, remaining))
                citations.extend(raw.get("grounding", {}).get("groundingChunks", []))
                remaining = {key: value for key, value in claims.items() if key not in answers}
                if not remaining:
                    break
                log("preparation_batch_retry", stage="prepare_factcheck", attempt=attempt + 1,
                    remaining=list(remaining))
            if remaining:
                raise Blocked("Fact-check omitted one or more claims; no final digest was marked ready")
            for identifier, (headline, kind, text) in claims.items():
                verdict = answers.get(identifier, {})
                status, url = verdict.get("status"), verdict.get("url", "")
                fixed = verdict.get("text", "")
                valid = (status in ("keep", "correct") and official_source(url, citations)
                         and isinstance(fixed, str) and bool(fixed.strip()))
                if valid:
                    verified[identifier] = text if status == "keep" else fixed.strip()
                audit.append({"id": identifier, "original": text, "result": verified.get(identifier),
                              "decision": status if valid else "remove", "source": url if valid else None,
                              "reason": verdict.get("reason") or "Not supported by the fact-check result"})
        for article in batch:
            for kind in ("background", "static"):
                article[kind] = [verified[key] for i in range(1, len(article[kind]) + 1)
                                 if (key := f"{article['id']}-{kind}-{i}") in verified]
    dump(flow.directory / "factcheck_log.json", audit)
    return audit


def official_source(url, citations):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        return False
    institutional = (".gov.in", ".nic.in", ".gov", ".un.org", ".unesco.org", ".who.int",
                     ".worldbank.org", ".imf.org", ".oecd.org", ".rbi.org.in", ".sebi.gov.in")
    if not host.endswith(institutional) and host not in {s[1:] for s in institutional}:
        return False
    for citation in citations:
        web = citation.get("web", {})
        cited_host = urlsplit(web.get("uri") or "").hostname or ""
        cited_title = str(web.get("title") or "").casefold().removeprefix("www.")
        source_host = host.removeprefix("www.")
        if cited_host == host or cited_title == source_host:
            return True
    return False


def important_days(covered):
    rows = load(OBSERVANCES)
    if not {"UN", "UNESCO"} <= {r.get("source") for r in rows}:
        raise Blocked("Important Days cache is missing an official calendar")
    curated = load(OBSERVANCE_EDITIONS).get(covered, {}) if OBSERVANCE_EDITIONS.is_file() else {}
    return [r | {"verified": curated.get(r["title"])} for r in rows if r.get("month_day") == covered[5:]]


def enrich_important_days(flow, covered, days):
    """Use Gemini search grounding to verify current-year themes/organizers for uncurated Important Days."""
    pending = {f"DAY-{idx:03}": day for idx, day in enumerate(days, 1) if not day.get("verified")}
    if not pending:
        return days
    payload_rows = [
        {"id": key, "title": row["title"], "source": row.get("source", ""),
         "date_text": row.get("date_text", ""), "url": row.get("url", ""),
         "reference": row.get("reference", "")}
        for key, row in pending.items()
    ]
    raw = flow.ask_google(
        "prepare_important_days",
        IMPORTANT_DAYS_CHECK,
        {"covered": covered, "year": covered[:4], "observances": payload_rows},
        grounding=True,
        max_tokens=4500,
        reserve="0.06",
    )
    citations = raw.get("grounding", {}).get("groundingChunks", [])
    rows = raw.get("items") or []
    by_id = {row["id"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
    audit = []
    for key, day in pending.items():
        verdict = by_id.get(key, {})
        url = str(verdict.get("url") or "")
        sources = [str(s) for s in (verdict.get("sources") or []) if isinstance(s, str)]
        if url and url not in sources:
            sources.insert(0, url)
        official = [s for s in sources if official_source(s, citations)]
        bluf = str(verdict.get("bluf") or "").strip()
        pointers = [str(p).strip() for p in (verdict.get("pointers") or []) if isinstance(p, str) and p.strip()]
        if verdict.get("verified") is True and official and bluf and pointers:
            day["verified"] = {"bluf": bluf, "pointers": pointers, "sources": official}
            audit.append({"id": key, "title": day["title"], "status": "verified", "sources": official})
        else:
            audit.append({"id": key, "title": day["title"], "status": "unverified_fallback"})
    dump(flow.directory / "important_days_log.json", audit)
    log("important_days_verified", covered=covered, total=len(pending),
        verified=sum(1 for row in audit if row["status"] == "verified"))
    return days


def merge_exact_articles(articles):
    merged = {}
    for row in articles:
        key = normalize(row["headline"])
        if not key:
            raise Blocked("Digest writer produced a headline with no readable words")
        if key in merged:
            primary = merged[key]
            primary["sources"].append(row["source"])
            primary["odisha"] = primary["odisha"] or row["odisha"]
            if row.get("category") == "Odisha Supplement" or row.get("odisha"):
                primary["category"] = "Odisha Supplement"
        else:
            merged[key] = row | {"category": canonical_category(row.get("category", ""),
                                                                    row["headline"],
                                                                    row.get("source", {}).get("group", "")),
                                 "sources": [row["source"]]}
    return list(merged.values())


def digest_markdown(edition, covered, articles, days):
    lines = ["# SwayamPrep Daily Current Affairs", "", f"**Target Edition Date:** {edition}",
             f"**Covering Developments:** {covered}", ""]
    category_articles = {category: [] for category in CATEGORIES}
    for article in articles:
        category = canonical_category(article.get("category", ""), article["headline"],
                                      article.get("source", {}).get("group", ""))
        article["category"] = category
        category_articles[category].append(article)

    for category in CATEGORIES:
        rows = category_articles[category]
        if not rows and category not in {"Important Days", "Odisha Supplement"}:
            continue
        chapter_no = CATEGORY_ORDER[category]
        heading = ("SPECIAL SUPPLEMENT: Odisha State Affairs" if category == "Odisha Supplement"
                   else f"Chapter {chapter_no}: {category}")
        lines += [f"## {heading}", ""]
        if category == "Important Days":
            for day in days:
                verified = day.get("verified") or {}
                observance_title = day["title"]
                proclamation = ("The United Nations General Assembly designated the observance in "
                                f"resolution {day['reference']}.") if str(day.get("reference", "")).startswith("A/RES/") else ""
                pointers = verified.get("pointers") or ([proclamation] if proclamation else [
                    f"The {day['source']} official observance calendar lists {observance_title} on {day['date_text']}."])
                lines += [f"### {observance_title}", "", "**BLUF:** " + verified.get(
                    "bluf", f"{observance_title} is listed in the {day['source']} observance calendar for {covered}."),
                    "", "**Exam Pointers:**", *(f"- {text}" for text in pointers), ""]
                if not verified:
                    lines += ["**Static Points:** This year's theme or event organizer was not verified.", ""]
            if not days:
                lines += [f"No observances matched {covered} in the saved UN and UNESCO calendars.", ""]
        if category == "Odisha Supplement" and not rows:
            lines += [f"No Odisha state-affairs articles qualified for {covered}.", ""]
        for article in rows:
            lines += [f"### {article['headline']}", "", f"**BLUF:** {article['bluf']}", "", "**Exam Pointers:**",
                      *(f"- {p}" for p in article["pointers"]), "", "**Detailed Description:**",
                      *article["details"], "", "**Background:**", *article["background"], "",
                      "**Static Points:**", *article["static"], ""]
    return "\n".join(lines) + "\n"


def make_quiz(flow, edition, markdown, limit):
    articles = read_articles(markdown)
    records = [{"article_id": key, "title": a.title, "category": a.category,
                "page": i, "current": a.answerable,
                "detailed_description": [line for line in a.current if line not in a.answerable],
                "background": a.background, "static": a.static}
               for i, (key, a) in enumerate(articles.items(), 1)]
    facts = {key: ({f"n{i}": line for i, line in enumerate(a.answerable, 1)}
                   | {f"d{i}": line for i, line in enumerate(
                       [line for line in a.current if line not in a.answerable], 1)}
                   | {f"b{i}": line for i, line in enumerate(a.background, 1)}
                   | {f"s{i}": line for i, line in enumerate(a.static, 1)})
             for key, a in articles.items()}
    dump(flow.directory / "digest_fact_index.json", facts)
    days = {key for key, a in articles.items() if a.category == "Important Days"}
    proof = [normalize(" ".join(a.answerable)) for a in articles.values()]
    prompt = prompts.MCQ.replace("the attached finished SwayamPrep\ndigest PDF and the article index",
                                 "the attached verified SwayamPrep digest Markdown and fact index")
    prompt += ("\nThis preparation mode has no PDF page citation: evidence.page is the one-based article "
               "record number. Both evidence.quote and evidence.digest_quote must be exact excerpts from "
               "that article's current-news BLUF, Summary or Exam Pointers. Include answer_fact_ids "
               "(nonempty current n IDs) and explanation_fact_ids (nonempty IDs from the same article's "
               "fact index). The correct answer must occur verbatim in an n fact; never answer from "
               "Detailed Description, Background or Static Points.")
    if days:
        prompt += ("\nMANDATORY: Reserve at least one slot for an article ID in important_day_ids. "
                   "Ask for the verified edition-specific theme, panel title, organizer, or proclaiming body, "
                   "in that order of preference. Never ask for the recurring date alone. Explain the verified "
                   "theme and who organized or proclaimed it when the digest states those facts. Distinguish a "
                   "local event title/host from the international observance. For this question only, a "
                   "verified proclamation or organizer in its exam pointers is eligible.")
    quiz_by_article, repair_feedback = {}, []
    for attempt in range(1, 3):
        raw = flow.ask_google("prepare_mcq", prompt,
                              {"edition": edition, "limit": limit - len(quiz_by_article),
                               "digest": markdown, "article_index": records, "fact_index": facts,
                               "important_day_ids": sorted(days), "attempt": attempt,
                               "already_accepted": [{"article_id": q["article_id"],
                                                     "event_key": q["event_key"]}
                                                    for q in quiz_by_article.values()],
                               "repair_feedback": repair_feedback},
                              max_tokens=13000, reserve="0.18")
        authored = {r["article_id"]: r for r in (raw.get("items") or []) if isinstance(r, dict)
                    and isinstance(r.get("article_id"), str)}
        valid, rejected = validate_candidates(raw.get("items"), articles, proof)
        for q in valid:
            source = facts[q["article_id"]]
            row = authored[q["article_id"]]
            answer, explanation = row.get("answer_fact_ids"), row.get("explanation_fact_ids")
            valid_ids = (isinstance(answer, list) and bool(answer) and
                         isinstance(explanation, list) and bool(explanation) and
                         all(isinstance(i, str) and i in source for i in answer + explanation) and
                         all(i.startswith("n") for i in answer) and
                         any(contains(normalize(source[i]), normalize(q["answer_en"])) for i in answer))
            if not valid_ids:
                rejected.append({"article_id": q["article_id"],
                                 "reason": "answer_fact_ids must point to current n facts containing the answer; explanation IDs must exist"})
                continue
            quiz_by_article.setdefault(q["article_id"],
                q | {"answer_fact_ids": answer, "explanation_fact_ids": explanation})
        repair_feedback = rejected[-20:]
        log("preparation_quiz_validation", attempt=attempt, checked=len(raw.get("items") or []),
            accepted=len(quiz_by_article), requested=limit, rejected=len(repair_feedback))
        if len(quiz_by_article) >= limit:
            break
    quiz = list(quiz_by_article.values())
    if not quiz:
        reasons = "; ".join(dict.fromkeys(row.get("reason", "invalid candidate") for row in repair_feedback))
        raise Blocked("No MCQs passed current-news source verification"
                      + (f": {reasons}" if reasons else ""))
    if days:
        quiz.sort(key=lambda row: row["article_id"] not in days)
    quiz = quiz[:limit]
    if not quiz:
        raise Blocked("No MCQs passed source verification")
    review = flow.ask_google("prepare_mcq_qa", prompts.QA + "\nVerified context is allowed in the explanation only; "
                             "reject any answer based on context rather than current reporting. Important Days "
                             "is the only exception for a verified proclamation or organizer.",
                             {"edition": edition, "important_day_ids": sorted(days),
                             "candidates": [q | {"current": articles[q["article_id"]].answerable,
                                                   "facts": facts[q["article_id"]]} for q in quiz]})
    accepted = review.get("accepted_ids")
    if not isinstance(accepted, list) or not all(isinstance(i, str) for i in accepted):
        raise Blocked("Invalid quiz review result")
    quiz = balance_options([q for q in quiz if q["question_id"] in accepted], edition)
    if not quiz:
        raise Blocked("No quiz questions passed editorial review")
    if days and not any(q["article_id"] in days for q in quiz):
        raise Blocked("The digest contains Important Days but its required MCQ did not pass validation")
    dump(flow.directory / "quiz.json", quiz)
    return quiz, articles


def prepare_scripts(flow, quiz, articles):
    inputs, scripts, approved = teaching_inputs(quiz, articles), {}, {}
    prompt = SCRIPT_PROMPT.replace("per supplied bullet, in the supplied order", "per supplied fact, in the supplied order")
    prompt += " The supplied beat targets contain fact IDs, not display prose. Explain each complete fact in Odia."
    for batch in groups(inputs, 5):
        plans, packets = {}, []
        for row in batch:
            targets = [{"id": f"line{i}", "fact_id": k} for i, k in enumerate(
                       [k for k in row["facts"] if k.startswith("p")] +
                       [k for k in row["facts"] if not k.startswith("p")][:2], 1)]
            plans[row["question_id"]] = targets
            packets.append({k: row[k] for k in ("question_id", "question_en", "options", "answer_en")}
                           | {"bullets": targets, "facts": {b["fact_id"]: row["facts"][b["fact_id"]] for b in targets}})
        pending, repair_feedback = batch, {}
        for attempt in range(2):
            ids = {r["question_id"] for r in pending}
            payload = [p for p in packets if p["question_id"] in ids]
            repair_prompt = prompt
            request_payload = {"items": payload, "attempt": attempt}
            if repair_feedback:
                repair_prompt += ("\nRepair only the listed question IDs. Correct every listed issue, "
                                  "keep all facts within the supplied source facts, and preserve the "
                                  "one-beat-per-fact structure.")
                request_payload["repair_feedback"] = repair_feedback
            result = flow.ask_google("prepare_odia_script", repair_prompt, request_payload, max_tokens=11000)
            returned = {s["question_id"]: s for s in result.get("items", []) if isinstance(s, dict)
                        and isinstance(s.get("question_id"), str)}
            failed, repair_feedback = [], {}
            for item in pending:
                key = item["question_id"]
                try:
                    scripts[key] = validate_script(returned.get(key), item, plans[key])
                except ValueError as exc:
                    repair_feedback[key] = str(exc)
                    log("preparation_script_review", question=key, reason=repair_feedback[key])
                    failed.append(item)
            pending = failed
            if not pending:
                break
        if pending:
            detail = "; ".join(f"{key}: {repair_feedback.get(key, 'validation failed')}"
                                for key in (row["question_id"] for row in pending))
            raise Blocked(f"Odia script needs review for {len(pending)} question(s): {detail}")
        bullet_prompt = ("Given the locked narration beats and their source facts, make matching English display bullets. "
                         "Return JSON {items:[{question_id,theme,bullets:[{fact_id,text}]}]}. "
                         "Keep each beat in order, use one exact case-insensitive 12-164 character excerpt per fact, "
                         "do not paraphrase or invent. Choose theme from " + ", ".join(THEMES) + ".")
        payload = [{"question_id": p["question_id"], "facts": p["facts"], "beats": p["bullets"],
                    "script": scripts[p["question_id"]]["teaching"]} for p in packets]
        response = flow.ask_google("prepare_teaching_bullets", bullet_prompt, {"items": payload}, max_tokens=5000)
        choices = {r["question_id"]: r for r in response.get("items", []) if isinstance(r, dict)
                   and isinstance(r.get("question_id"), str)}
        for p in packets:
            key = p["question_id"]
            try:
                row = validate_bullets(choices.get(key), p["facts"])
                if [b["fact_id"] for b in row["bullets"]] != [b["fact_id"] for b in plans[key]]:
                    raise ValueError("Bullet IDs do not match the locked script")
            except ValueError:
                log("preparation_bullet_excerpt_fallback", question=key)
                row = {"theme": "abstract", "bullets": [b | {"text": p["facts"][b["fact_id"]][:164].rsplit(" ", 1)[0]
                       if len(p["facts"][b["fact_id"]]) > 164 else p["facts"][b["fact_id"]],
                       "group": GROUPS[b["fact_id"][0]]} for b in plans[key]]}
            approved[key] = row
    store = Store()
    dump(flow.directory / "teaching_scripts.json", scripts)
    dump(flow.directory / "teaching_bullets.json", approved)
    write_review(flow.directory, store, story(inputs, scripts, approved), inputs, None)


def prepare_daily_intro(flow, edition, quiz):
    """Generate a unique date- and topic-aware 7-beat Odia intro + outro via Gemini."""
    topics = []
    for row in quiz:
        category = canonical_category(row.get("category"), row.get("headline", ""))
        headline = str(row.get("headline") or "").strip()
        if headline:
            topics.append({"category": category, "headline": headline})
    request = {
        "edition": edition,
        "question_count": len(quiz),
        "categories": sorted({t["category"] for t in topics}),
        "has_odisha": any(t["category"] == "Odisha Supplement" for t in topics),
        "highlights": topics[:8],
    }
    feedback = ""
    for attempt in range(2):
        prompt = INTRO_PROMPT
        payload = dict(request)
        if feedback:
            prompt += f"\nPrevious output failed validation: {feedback}. Fix and return exact JSON."
            payload["repair_feedback"] = feedback
        raw = flow.ask_google("prepare_daily_intro", prompt, payload, max_tokens=2800)
        try:
            validated = validate_daily_intro(raw)
        except ValueError as exc:
            feedback = str(exc)
            log("preparation_daily_intro_retry", attempt=attempt + 1, reason=feedback)
            continue
        dump(flow.directory / "daily_intro.json", validated)
        return validated
    raise Blocked(f"Daily intro generation failed validation: {feedback}")


def _sanitize_pdf_text(text):
    text = str(text)
    text = (text.replace("\u2011", "-").replace("\u2013", "-")
            .replace("\u2014", "-").replace("\u00b7", " | "))
    text = re.sub(r"\$\s*([^$\n]+?)\s*\$", r"\1", text)
    text = re.sub(r"\^\s*\{\\circ\}\s*C", "°C", text)
    text = re.sub(r"\\(?:mathrm|text)\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"(?<![<>=])\s*=\s*(?!=)", " = ", text)
    return re.sub(r" {2,}", " ", text).strip()


def _pdf_category_tag(headline, chapter):
    category = chapter_category(chapter, headline)
    return PDF_TAGS[category]


def _pdf_metrics(text):
    pattern = re.compile(
        r"(?:₹\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:crore|lakh|million|billion))?|"
        r"\d[\d,]*(?:\.\d+)?\s*(?:%|per cent|MW|km|kg|tonnes?|crore|lakh|million|billion))",
        re.I,
    )
    rows = []
    seen = set()
    for match in pattern.finditer(text):
        value = re.sub(r"\s+", " ", match.group(0)).strip()
        if value.casefold() in seen:
            continue
        seen.add(value.casefold())
        prefix_text = text[:match.start()]
        sentence_breaks = list(re.finditer(r"[.!?;]\s+(?=[A-Z₹])", prefix_text))
        sentence_start = sentence_breaks[-1].end() if sentence_breaks else 0
        bullet_start = prefix_text.rfind(" - ")
        if bullet_start >= 0:
            sentence_start = max(sentence_start, bullet_start + 3)
        prefix = prefix_text[max(sentence_start, match.start() - 60):]
        suffix_text = text[match.end():]
        suffix_break = re.search(r"[.!?;]\s+", suffix_text)
        suffix = suffix_text[:suffix_break.start()] if suffix_break else suffix_text[:55]
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", prefix)
        after_words = re.findall(r"[A-Za-z][A-Za-z'-]*", suffix)
        stop = {"a", "an", "at", "by", "of", "in", "up", "to", "the", "was", "were", "is", "has", "had",
                "and", "from", "saw", "rose", "grew", "growth", "recorded", "reported", "received",
                "reached", "stood", "driven", "total", "about", "approximately", "nearly", "for", "as"}
        metric_subjects = {"economy", "manufacturing", "exports", "imports", "investment", "consumption",
                           "gdp", "profit", "assistance", "grants", "production", "inflation", "budgeted",
                           "deposits", "lending", "revenue", "shortfall", "sector", "central", "state", "net", "gross"}
        suffix_subjects = [word for word in after_words if word.casefold() not in stop]
        if suffix_subjects and suffix_subjects[0].casefold() in metric_subjects:
            label_words = suffix_subjects[:2] if (suffix_subjects[0].casefold() in {"central", "state", "net", "gross"}
                                                  and len(suffix_subjects) > 1) else suffix_subjects[:1]
        else:
            label_words = [word for word in words[-4:] if word.casefold() not in stop][-2:]
        label = " ".join(label_words).upper() or "KEY FIGURE"
        rows.append({"value": value, "label": label[:24]})
        if len(rows) == 4:
            break
    return rows


def _pdf_keywords(text):
    rows = []
    patterns = (
        (0, re.compile(r"(?:₹\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:crore|lakh|million|billion))?|\d[\d,]*(?:\.\d+)?\s*(?:%|per cent|MW|km|kg|tonnes?|crore|lakh|million|billion))", re.I)),
        (1, re.compile(r"\b[A-Z][A-Z0-9&.-]{1,}\b")),
        (2, re.compile(r"\b(?:[A-Z][\w'-]+\s+){0,3}[A-Z][\w'-]+\s+(?:Act|Bill|Scheme|Mission|Programme|Portal|Index|Report|Policy|Yojana|Abhiyan)\b")),
        (3, re.compile(r"\b[A-Z][a-z]+(?:\s+(?:of|for|the|and|[A-Z][a-z]+)){1,3}\b")),
    )
    stop = {"the", "this", "these", "those", "according", "however", "after", "before", "during", "when", "while", "india's"}
    for priority, pattern in patterns:
        for match in pattern.finditer(text):
            value = match.group(0).strip()
            if value.split()[0].casefold() in stop or (value.isdigit() and len(value) == 4):
                continue
            if not any(char.isdigit() for char in value) and len(value) < 4:
                continue
            key = value.casefold()
            if all(existing[2] != key for existing in rows):
                rows.append((priority, match.start(), key, value))
    rows.sort(key=lambda row: (row[0], row[1]))
    return [row[3] for row in rows[:5]]


def render_pdf(path, blocks, *, edition="", covered="", contents=None, cover=False):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Flowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle

    styles = getSampleStyleSheet()
    font_dir = Path(__file__).parent / "assets" / "fonts"
    font_paths = {
        "NotoSans-Regular": font_dir / "NotoSans-Regular.ttf",
        "NotoSans-Bold": font_dir / "NotoSans-Bold.ttf",
        "PlusJakarta-Regular": font_dir / "PlusJakartaSans-Regular.ttf",
        "PlusJakarta-Bold": font_dir / "PlusJakartaSans-Bold.ttf",
    }
    missing = [font.name for font in font_paths.values() if not font.is_file()]
    if missing:
        raise Blocked(f"PDF font assets are missing: {', '.join(missing)}")
    for font_name, font_path in font_paths.items():
        pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
    pdfmetrics.registerFontFamily("NotoSans-Regular", normal="NotoSans-Regular", bold="NotoSans-Bold",
                                  italic="NotoSans-Regular", boldItalic="NotoSans-Bold")
    pdfmetrics.registerFontFamily("PlusJakarta-Regular", normal="PlusJakarta-Regular", bold="PlusJakarta-Bold",
                                  italic="PlusJakarta-Regular", boldItalic="PlusJakarta-Bold")
    if pdfmetrics.stringWidth("₹", "NotoSans-Regular", 10) <= 0 or pdfmetrics.stringWidth("₹", "PlusJakarta-Regular", 10) <= 0:
        raise Blocked("The bundled PDF font families must include the Indian Rupee glyph")

    body_font = "NotoSans-Regular"
    heading_font = "PlusJakarta-Bold"
    styles["Title"].fontName = heading_font
    styles["Title"].fontSize = 21
    styles["Title"].leading = 27
    styles["Title"].textColor = colors.HexColor("#14213D")
    styles["Title"].spaceAfter = 18
    styles["Heading1"].fontName = heading_font
    styles["Heading1"].fontSize = 15
    styles["Heading1"].leading = 20
    styles["Heading1"].textColor = colors.HexColor("#153E75")
    styles["Heading1"].spaceBefore = 15
    styles["Heading1"].spaceAfter = 10
    styles["Heading2"].fontName = heading_font
    styles["Heading2"].fontSize = 12
    styles["Heading2"].leading = 17
    styles["Heading2"].textColor = colors.HexColor("#126B68")
    styles["Heading2"].spaceBefore = 11
    styles["Heading2"].spaceAfter = 7
    styles["Heading3"].fontName = heading_font
    styles["Heading3"].fontSize = 8
    styles["Heading3"].leading = 12
    styles["Heading3"].textColor = colors.HexColor("#B42338")
    styles["Heading3"].spaceBefore = 6
    styles["Heading3"].spaceAfter = 3
    styles["BodyText"].fontName = body_font
    styles["BodyText"].textColor = colors.HexColor("#334155")
    styles["BodyText"].fontSize = 9.5
    styles["BodyText"].leading = 14.25
    styles["BodyText"].spaceAfter = 6
    styles["BodyText"].allowOrphans = 0
    styles["BodyText"].allowWidows = 0
    for style_name in ("Title", "Heading1", "Heading2", "Heading3", "BodyText"):
        styles[style_name].leftIndent = 0
        styles[style_name].rightIndent = 0
    custom = {
        "SectionNational": ("#FFFFFF", ["#0F172A", "#1E3A8A", "#0D9488"]),
        "SectionOdisha": ("#FFFFFF", ["#7C2D12", "#C2410C", "#D97706"]),
        "SectionImportant": ("#FFFFFF", ["#4C1D95", "#6D28D9", "#A855F7"]),
        "ArticleHeadline": ("#0F172A", "#F1F5F9"),
        "ArticleHeadlineOdisha": ("#7C2D12", "#FFF7ED"),
        "PointerHeading": ("#1E3A8A", "#EEF2FF"),
        "DetailsHeading": ("#0F766E", "#E7F6F2"),
        "BackgroundHeading": ("#6741A5", "#F1EAFE"),
        "StaticHeading": ("#945400", "#FFF3D6"),
        "CorrectAnswer": ("#126B4E", "#E4F6EC"),
        "BlufCard": ("#0F172A", "#F8FAFC"),
        "BlufCardNational": ("#0F172A", "#F8FAFC"),
        "BlufCardOdisha": ("#7C2D12", "#FFFBEB"),
        "PointerHeadingOdisha": ("#9A3412", "#FFF7ED"),
        "DetailsHeadingOdisha": ("#9A3412", "#FFF7ED"),
        "BackgroundHeadingOdisha": ("#9A3412", "#FFF7ED"),
        "StaticHeadingOdisha": ("#9A3412", "#FFF7ED"),
        "CategoryTag": ("#1E3A8A", "#EEF2FF"),
    }
    band_fills = {}
    for name, (fg, bg) in custom.items():
        is_bluf = name.startswith("BlufCard")
        is_tag = name == "CategoryTag"
        is_headline = name.startswith("ArticleHeadline")
        style_name = name
        if style_name in styles.byName:
            continue
        styles.add(ParagraphStyle(style_name, parent=styles["BodyText"],
                                  fontName=body_font if is_bluf else heading_font,
                                  fontSize=9.5 if is_bluf else 13.5 if is_headline else 7.2 if is_tag else 8,
                                  leading=14.25 if is_bluf else 17 if is_headline else 10 if is_tag else 11,
                                  textColor=colors.HexColor(fg),
                                  leftIndent=8 if name != "CategoryTag" else 0,
                                  rightIndent=8 if name != "CategoryTag" else 0,
                                  spaceBefore=12 if is_headline else 5,
                                  spaceAfter=6, keepWithNext=name not in {"BlufCard", "BlufCardOdisha"},
                                  allowOrphans=0, allowWidows=0))
        band_fills[name] = ([colors.HexColor(value) for value in bg]
                            if isinstance(bg, list) else colors.HexColor(bg))

    styles.add(ParagraphStyle("CoverCaption", parent=styles["BodyText"], fontName=body_font,
                              fontSize=9, leading=13, textColor=colors.HexColor("#64748B"),
                              spaceAfter=12))
    styles.add(ParagraphStyle("TOCHeading", parent=styles["Heading2"], fontName=heading_font,
                              fontSize=12, leading=15, textColor=colors.HexColor("#0F172A"),
                              spaceBefore=12, spaceAfter=7, keepWithNext=True))
    styles.add(ParagraphStyle("TOCEntry", parent=styles["BodyText"], fontName=body_font,
                              fontSize=8.5, leading=12, textColor=colors.HexColor("#1E3A8A"),
                              spaceAfter=4, allowOrphans=0, allowWidows=0))

    class EditorialParagraph(Paragraph):
        def split(self, avail_width, avail_height):
            pieces = super().split(avail_width, avail_height)
            if len(pieces) > 1:
                first_lines = len(getattr(getattr(pieces[0], "blPara", None), "lines", []))
                last_lines = len(getattr(getattr(pieces[-1], "blPara", None), "lines", []))
                if first_lines < 3 or last_lines < 3:
                    return []
            return pieces

    class BulletParagraph(Flowable):
        def __init__(self, paragraph, odisha=False, draw_bullet=True):
            super().__init__()
            self.paragraph = paragraph
            self.odisha = odisha
            self.draw_bullet = draw_bullet

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            _, self.body_height = self.paragraph.wrap(max(1, avail_width - 13), avail_height)
            self.height = self.body_height
            return self.width, self.height

        def draw(self):
            canvas = self.canv
            canvas.saveState()
            if self.draw_bullet:
                canvas.setFillColor(colors.HexColor("#9A3412" if self.odisha else "#1E3A8A"))
                canvas.roundRect(1, max(2, self.height - 9.5), 4, 4, 1.2, stroke=0, fill=1)
            self.paragraph.drawOn(canvas, 13, 0)
            canvas.restoreState()

        def split(self, avail_width, avail_height):
            pieces = self.paragraph.split(max(1, avail_width - 13), avail_height)
            if len(pieces) <= 1:
                return []
            return [BulletParagraph(piece, self.odisha, self.draw_bullet and index == 0)
                    for index, piece in enumerate(pieces)]

    def fill_rect(canvas, width, height, fill, radius=0):
        if isinstance(fill, list):
            canvas.saveState()
            clipping = canvas.beginPath()
            if radius:
                clipping.roundRect(0, 0, width, height, radius)
            else:
                clipping.rect(0, 0, width, height)
            canvas.clipPath(clipping, stroke=0, fill=0)
            canvas.linearGradient(0, height, width, 0, fill, positions=[0, 0.55, 1])
            canvas.restoreState()
        else:
            canvas.setFillColor(fill)
            if radius:
                canvas.roundRect(0, 0, width, height, radius, stroke=0, fill=1)
            else:
                canvas.rect(0, 0, width, height, stroke=0, fill=1)

    class BandParagraph(Flowable):
        def __init__(self, paragraph, fill, accent, pad_top=5, pad_bottom=5, chapter=None):
            super().__init__()
            self.paragraph = paragraph
            self.fill = fill
            self.accent = accent if isinstance(accent, list) else colors.HexColor(accent)
            self.pad_top = pad_top
            self.pad_bottom = pad_bottom
            self.chapter = chapter

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            _, body_height = self.paragraph.wrap(avail_width, max(1, avail_height - self.pad_top - self.pad_bottom))
            self.height = body_height + self.pad_top + self.pad_bottom
            return self.width, self.height

        def draw(self):
            canvas = self.canv
            canvas.saveState()
            fill_rect(canvas, self.width, self.height, self.fill)
            if isinstance(self.accent, list):
                positions = [0, 0.55, 1] if len(self.accent) == 3 else [0, 1]
                canvas.saveState()
                clipping = canvas.beginPath()
                clipping.rect(0, 0, 3.5, self.height)
                canvas.clipPath(clipping, stroke=0, fill=0)
                canvas.linearGradient(0, 0, 3.5, self.height, self.accent, positions=positions)
                canvas.restoreState()
            else:
                canvas.setFillColor(self.accent)
                canvas.rect(0, 0, 3.5, self.height, stroke=0, fill=1)
            self.paragraph.drawOn(canvas, 0, self.pad_bottom)
            if self.chapter:
                canvas._swayam_current_chapter = self.chapter
            canvas.restoreState()

        def split(self, avail_width, avail_height):
            inner_height = avail_height - self.pad_top - self.pad_bottom
            if inner_height <= 0:
                return []
            pieces = self.paragraph.split(avail_width, inner_height)
            if len(pieces) <= 1:
                return []
            return [BandParagraph(piece, self.fill, self.accent,
                                  self.pad_top if index == 0 else 2,
                                  self.pad_bottom if index == len(pieces) - 1 else 2,
                                  self.chapter)
                    for index, piece in enumerate(pieces)]

    class Masthead(Flowable):
        def __init__(self, info):
            super().__init__()
            self.info = info
            self.height = 88

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            return self.width, self.height

        def draw(self):
            canvas = self.canv
            canvas.saveState()
            fill_rect(canvas, self.width, self.height,
                      [colors.HexColor("#0F172A"), colors.HexColor("#1E3A8A"), colors.HexColor("#0D9488")], 10)
            canvas.setFillColor(colors.white)
            canvas.setFont("PlusJakarta-Bold", 19)
            canvas.drawString(15, self.height - 31, "SwayamPrep")
            canvas.setFont("PlusJakarta-Bold", 8)
            canvas.drawString(15, self.height - 48, "DAILY CURRENT AFFAIRS")
            canvas.setFont("NotoSans-Regular", 7.5)
            canvas.drawString(15, self.height - 64, f"{self.info.get('articles', 0)} curated articles  |  UPSC / OPSC")
            for index, (label, value) in enumerate((("EDITION", self.info.get("edition", "")),
                                                     ("COVERAGE", self.info.get("covered", "")))):
                x = self.width - 156
                y = self.height - 35 - index * 30
                canvas.setFillAlpha(0.28)
                canvas.setFillColor(colors.HexColor("#07111F"))
                canvas.roundRect(x, y, 142, 23, 7, stroke=0, fill=1)
                canvas.setFillAlpha(1)
                canvas.setFillColor(colors.white)
                canvas.setFont("PlusJakarta-Bold", 6.5)
                canvas.drawString(x + 8, y + 13.2, label)
                canvas.setFont("NotoSans-Bold", 8)
                canvas.drawRightString(x + 134, y + 6.2, value)
            canvas.restoreState()

    class CategoryPill(Flowable):
        def __init__(self, label, category):
            super().__init__()
            self.label = label
            self.category = category
            self.height = 17

        def wrap(self, avail_width, avail_height):
            self.width = min(avail_width, pdfmetrics.stringWidth(self.label, "PlusJakarta-Bold", 7.2) + 14)
            return self.width, self.height

        def draw(self):
            canvas = self.canv
            canvas.saveState()
            bg_hex, fg_hex = PDF_TAG_COLORS[self.category]
            bg = colors.HexColor(bg_hex)
            fg = colors.HexColor(fg_hex)
            canvas.setFillColor(bg)
            canvas.roundRect(0, 0, self.width, self.height, 5, stroke=0, fill=1)
            canvas.setFillColor(fg)
            canvas.setFont("PlusJakarta-Bold", 7.2)
            canvas.drawString(7, 5.2, self.label)
            canvas.restoreState()

    class KpiStrip(Flowable):
        def __init__(self, metrics, odisha=False):
            super().__init__()
            self.metrics = metrics[:4]
            self.odisha = odisha
            self.height = 40

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            return self.width, self.height

        def draw(self):
            canvas = self.canv
            canvas.saveState()
            gap = 5
            count = len(self.metrics)
            if not count:
                return
            cell_width = (self.width - gap * (count - 1)) / count
            accent = colors.HexColor("#9A3412" if self.odisha else "#1E3A8A")
            for index, metric in enumerate(self.metrics):
                x = index * (cell_width + gap)
                canvas.setFillColor(colors.HexColor("#FFFBEB" if self.odisha else "#F8FAFC"))
                canvas.setStrokeColor(colors.HexColor("#FDE68A" if self.odisha else "#E2E8F0"))
                canvas.roundRect(x, 0, cell_width, self.height, 5, stroke=1, fill=1)
                canvas.setFillColor(accent)
                canvas.setFont("PlusJakarta-Bold", 10.5)
                canvas.drawCentredString(x + cell_width / 2, 22, metric["value"][:18])
                canvas.setFillColor(colors.HexColor("#64748B"))
                canvas.setFont("PlusJakarta-Bold", 7.2)
                canvas.drawCentredString(x + cell_width / 2, 8, metric["label"][:25])
            canvas.restoreState()

    class TocBlock(Flowable):
        def __init__(self, entries):
            super().__init__()
            self.entries = entries
            self.table = None

        def wrap(self, avail_width, avail_height):
            self.width = avail_width
            rows = (len(self.entries) + 1) // 2
            cells = []
            for row in range(rows):
                cells.append([
                    EditorialParagraph(f'<link href="#{self.entries[row][1]}" color="#1E3A8A">{escape(self.entries[row][0])}</link>', styles["TOCEntry"]),
                    EditorialParagraph(
                        f'<link href="#{self.entries[row + rows][1]}" color="#1E3A8A">{escape(self.entries[row + rows][0])}</link>',
                        styles["TOCEntry"]) if row + rows < len(self.entries) else "",
                ])
            self.table = Table(cells, colWidths=[(avail_width - 20) / 2] * 2, hAlign="LEFT")
            self.table.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
            ]))
            _, self.height = self.table.wrap(avail_width, avail_height)
            return self.width, self.height

        def draw(self):
            self.table.drawOn(self.canv, 0, 0)

    def draw_page_background(canvas, doc):
        if doc.page <= 1:
            return
        canvas.saveState()
        if hasattr(canvas, "setFillAlpha"):
            canvas.setFillAlpha(0.035)
        canvas.setFillColor(colors.HexColor("#CBD5E1"))
        canvas.setFont("PlusJakarta-Bold", 36)
        canvas.drawCentredString(A4[0] / 2, A4[1] / 2, "SWAYAMPREP")
        canvas.restoreState()

    styles.add(ParagraphStyle("DigestBullet", parent=styles["BodyText"], leftIndent=0,
                              firstLineIndent=0, spaceAfter=5, allowOrphans=0, allowWidows=0))
    styles.add(ParagraphStyle("QuizOption", parent=styles["BodyText"], leftIndent=12,
                              firstLineIndent=-12, spaceAfter=5, allowOrphans=0, allowWidows=0))

    def marked(text, article_context=None, odisha=False):
        safe = _sanitize_pdf_text(text)
        terms = (article_context or {}).get("keywords", [])
        seen = (article_context or {}).setdefault("seen", set())
        matches = []
        for term in sorted(terms, key=lambda value: (-len(value), value.casefold())):
            key = term.casefold()
            if key in seen:
                continue
            match = re.search(re.escape(term), safe, re.I)
            if match:
                matches.append((match.start(), match.end(), term, key))
        matches.sort(key=lambda row: row[0])
        selected, end = [], -1
        for start, stop, term, key in matches:
            if start < end:
                continue
            selected.append((start, stop, term, key))
            seen.add(key)
            end = stop
            if len(seen) >= 5:
                break
        result, cursor = [], 0
        background = "#FFF7ED" if odisha else "#EEF2FF"
        foreground = "#7C2D12" if odisha else "#1E1B4B"
        for start, stop, term, _ in selected:
            result.append(escape(safe[cursor:start]))
            result.append(f'<font backColor="{background}" color="{foreground}"><b>{escape(safe[start:stop])}</b></font>')
            cursor = stop
        result.append(escape(safe[cursor:]))
        return "".join(result)

    def paragraph(kind, text, article_context=None):
        odisha = kind.endswith("Odisha") or (article_context or {}).get("odisha", False)
        safe = _sanitize_pdf_text(text) if isinstance(text, str) else text
        if kind.startswith("BlufCard"):
            content = "<b>BLUF:</b> " + marked(safe, article_context, odisha)
        elif kind == "DigestBullet":
            plain = safe.lstrip()
            words = list(re.finditer(r"\S+", plain))
            split_at = words[min(2, len(words) - 1)].end() if words else 0
            lead = f"<b>{escape(plain[:split_at])}</b>" if split_at else ""
            content = lead + (" " if split_at and split_at < len(plain) else "") + marked(plain[split_at:], article_context, odisha)
        elif kind in ("BodyText", "QuizOption", "CorrectAnswer"):
            content = marked(safe, article_context, odisha)
        elif kind.startswith("Section"):
            if isinstance(safe, dict):
                anchor = safe.get("anchor", "")
                chapter_text = safe.get("text", "")
            else:
                anchor, chapter_text = "", safe
            content = (f'<a name="{anchor}"/>' if anchor else "") + escape(chapter_text)
            safe = chapter_text
        elif kind in {"PointerHeading", "PointerHeadingOdisha", "DetailsHeading", "DetailsHeadingOdisha",
                      "BackgroundHeading", "BackgroundHeadingOdisha", "StaticHeading", "StaticHeadingOdisha"}:
            content = escape(safe.upper())
        else:
            content = escape(safe) if isinstance(safe, str) else ""
        if kind == "DigestBullet":
            result = EditorialParagraph(content, styles[kind])
            return BulletParagraph(result, odisha)
        elif kind == "TOCHeading":
            result = EditorialParagraph(content, styles[kind])
        elif kind == "CategoryTag":
            return CategoryPill(safe["label"], safe["category"])
        else:
            style_name = kind if kind in styles.byName else "BodyText"
            result = EditorialParagraph(content, styles[style_name])
        if kind in band_fills:
            accent = {
                "SectionNational": [colors.HexColor("#0F172A"), colors.HexColor("#1E3A8A"), colors.HexColor("#0D9488")],
                "SectionOdisha": [colors.HexColor("#7C2D12"), colors.HexColor("#C2410C"), colors.HexColor("#D97706")],
                "SectionImportant": [colors.HexColor("#4C1D95"), colors.HexColor("#6D28D9"), colors.HexColor("#A855F7")],
                "BlufCard": [colors.HexColor("#1E3A8A"), colors.HexColor("#0D9488")],
                "BlufCardOdisha": [colors.HexColor("#9A3412"), colors.HexColor("#D97706")],
                "BlufCardNational": [colors.HexColor("#1E3A8A"), colors.HexColor("#0D9488")],
                "PointerHeading": "#1E3A8A", "PointerHeadingOdisha": "#9A3412",
                "DetailsHeading": "#0D9488", "DetailsHeadingOdisha": "#9A3412",
                "BackgroundHeading": "#6D28D9", "BackgroundHeadingOdisha": "#9A3412",
                "StaticHeading": "#D97706", "StaticHeadingOdisha": "#9A3412",
                "CorrectAnswer": "#126B4E",
            }.get(kind, "#365B83")
            chapter = safe if kind.startswith("Section") else None
            return BandParagraph(result, band_fills[kind], accent, chapter=chapter)
        return result

    def make_flowable(kind, text, article_context=None):
        if kind == "Masthead":
            return Masthead(text)
        if kind == "TOC":
            return TocBlock(text)
        if kind == "KPI":
            return KpiStrip(text["metrics"], text.get("odisha", False))
        if kind == "break":
            return PageBreak()
        if kind == "keep":
            return KeepTogether([paragraph(item_kind, item_text, article_context)
                                 for item_kind, item_text in text])
        return paragraph(kind, text, article_context)

    parts = []
    article_context = None
    for kind, text in blocks:
        if kind == "ArticleStart":
            article_context = {"keywords": text.get("keywords", []),
                              "odisha": text.get("odisha", False), "seen": set()}
            continue
        if kind == "ArticleEnd":
            article_context = None
            continue
        if kind == "TOCHeading":
            parts.append(paragraph(kind, text))
        elif kind == "Masthead":
            parts.append(make_flowable(kind, text))
        elif kind == "TOC":
            parts.append(make_flowable(kind, text))
        elif kind == "KPI":
            parts.append(make_flowable(kind, text, article_context))
        elif kind == "break":
            parts.append(PageBreak())
        elif kind == "keep":
            parts.append(make_flowable(kind, text, article_context))
        elif kind not in {"ArticleStart", "ArticleEnd"}:
            parts.append(make_flowable(kind, text, article_context))

    class PageCountCanvas(Canvas):
        def __init__(self, *args, edition_date="", **kwargs):
            super().__init__(*args, **kwargs)
            self.edition_date = edition_date
            self.saved_states = []
            self._swayam_current_chapter = "DAILY CURRENT AFFAIRS"

        def showPage(self):
            state = dict(self.__dict__)
            state["_saved_chapter"] = self._swayam_current_chapter
            self.saved_states.append(state)
            self._startPage()

        def save(self):
            total = len(self.saved_states) or 1
            for page_number, state in enumerate(self.saved_states, 1):
                self.__dict__.update(state)
                page_w, page_h = self._pagesize
                self.saveState()
                if page_number > 1:
                    self.setStrokeColor(colors.HexColor("#E2E8F0"))
                    self.setLineWidth(0.5)
                    self.line(16 * mm, page_h - 14 * mm, page_w - 16 * mm, page_h - 14 * mm)
                    self.setFillColor(colors.HexColor("#64748B"))
                    self.setFont("PlusJakarta-Bold", 7.5)
                    self.drawString(16 * mm, page_h - 10.5 * mm, "SWAYAMPREP | DAILY CURRENT AFFAIRS")
                    chapter = state.get("_saved_chapter", "DAILY CURRENT AFFAIRS").upper()
                    if len(chapter) > 62:
                        chapter = chapter[:59] + "..."
                    self.drawRightString(page_w - 16 * mm, page_h - 10.5 * mm, chapter)
                self.setStrokeColor(colors.HexColor("#E2E8F0"))
                self.setLineWidth(0.5)
                self.line(16 * mm, 13 * mm, page_w - 16 * mm, 13 * mm)
                self.setFillColor(colors.HexColor("#64748B"))
                self.setFont("NotoSans-Regular", 7)
                self.drawString(16 * mm, 8 * mm, f"{self.edition_date} | swayamprep.in")
                self.setFillColor(colors.HexColor("#F1F5F9"))
                self.setStrokeColor(colors.HexColor("#CBD5E1"))
                self.roundRect(page_w - 16 * mm - 60, 5.5 * mm, 60, 14, 7, stroke=1, fill=1)
                self.setFillColor(colors.HexColor("#475569"))
                self.setFont("PlusJakarta-Bold", 7)
                self.drawCentredString(page_w - 16 * mm - 30, 9.1 * mm,
                                       f"Page {page_number} of {total}")
                self.restoreState()
                Canvas.showPage(self)
            Canvas.save(self)

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm, title=path.stem)
    doc.build(parts, onFirstPage=draw_page_background, onLaterPages=draw_page_background,
              canvasmaker=lambda *args, **kwargs: PageCountCanvas(*args, edition_date=edition, **kwargs))
    with fitz.open(path) as pdf:
        if not pdf.page_count or pdf.is_repaired:
            raise Blocked(f"PDF build failed: {path.name}")
        page_text = "\n".join(page.get_text() for page in pdf)
        def flatten(value):
            if isinstance(value, str):
                return value
            if isinstance(value, dict):
                return " ".join(flatten(item) for item in value.values())
            if isinstance(value, (list, tuple)):
                return " ".join(flatten(item) for item in value)
            return ""
        source_text = flatten(blocks)
        if "₹" in source_text and "₹" not in page_text:
            raise Blocked(f"PDF font fallback dropped the native Rupee symbol: {path.name}")
        if any(abs(page.rect.width - 595.276) > 1 or abs(page.rect.height - 841.89) > 1 for page in pdf):
            raise Blocked(f"PDF page geometry is not A4: {path.name}")
        embedded_families = {font[3].split("+")[-1] for page in pdf for font in page.get_fonts(full=True)}
        if not any("NotoSans" in name for name in embedded_families) or not any("PlusJakarta" in name for name in embedded_families):
            raise Blocked(f"Both Google font families must be embedded in {path.name}")


def export_pdfs(directory, edition, markdown, quiz=None, *, write_digest=True):
    text_lines = [line.strip() for line in markdown.splitlines() if line.strip()]
    target = re.search(r"\*\*Target Edition Date:\*\*\s*(\S+)", markdown)
    covered_match = re.search(r"\*\*Covering Developments:\*\*\s*(\S+)", markdown)
    edition_date = target.group(1) if target else edition
    covered = covered_match.group(1) if covered_match else ""
    article_count = sum(line.startswith("### ") for line in text_lines)
    blocks = []
    toc = []
    active_chapter = ""
    active_article = False
    pending_headline = None

    def close_article():
        nonlocal active_article
        if active_article:
            blocks.append(("ArticleEnd", ""))
            active_article = False

    for index, line in enumerate(text_lines):
        token, _, title = line.partition(" ")
        if line.startswith(("**Target Edition Date:**", "**Covering Developments:**")) or token == "#":
            continue
        if line in ("**Background:**", "**Static Points:**") and (
                index + 1 == len(text_lines) or text_lines[index + 1].startswith(("#", "**"))):
            continue
        if token == "##":
            close_article()
            pending_headline = None
            active_chapter = title
            active_category = chapter_category(title)
            is_odisha = active_category == "Odisha Supplement"
            if is_odisha:
                blocks.append(("break", ""))
            anchor = f"edition-section-{len(toc) + 1}"
            toc.append((title, anchor))
            style = ("SectionOdisha" if is_odisha else
                     "SectionImportant" if active_category == "Important Days" else "SectionNational")
            blocks.append((style, {"text": title, "anchor": anchor}))
            continue
        if token == "###":
            close_article()
            pending_headline = title
            active_article = True
            chapter_end = next((i for i in range(index + 1, len(text_lines))
                                if text_lines[i].startswith(("## ", "### "))), len(text_lines))
            article_text = " ".join(text_lines[index:chapter_end])
            odisha = chapter_category(active_chapter, title) == "Odisha Supplement"
            blocks.append(("ArticleStart", {"keywords": _pdf_keywords(_sanitize_pdf_text(article_text)),
                                             "odisha": odisha,
                                             "category": chapter_category(active_chapter, title)}))
            continue
        if line.startswith("**BLUF:**"):
            content = _sanitize_pdf_text(line[len("**BLUF:**"):].strip())
            if pending_headline is not None:
                canonical = chapter_category(active_chapter, pending_headline)
                category = _pdf_category_tag(pending_headline, active_chapter)
                bluf_kind = "BlufCardOdisha" if canonical == "Odisha Supplement" else "BlufCardNational"
                headline_kind = "ArticleHeadlineOdisha" if canonical == "Odisha Supplement" else "ArticleHeadline"
                blocks.append(("keep", [("CategoryTag", {"label": category, "category": canonical}),
                                         (headline_kind, pending_headline),
                                         (bluf_kind, content)]))
                metrics = _pdf_metrics(" ".join(text_lines[index:next(
                    (i for i in range(index + 1, len(text_lines))
                     if text_lines[i].startswith(("## ", "### "))), len(text_lines))]))
                if len(metrics) >= 3:
                    blocks.append(("KPI", {"metrics": metrics, "odisha": "odisha" in active_chapter.casefold()}))
                pending_headline = None
            else:
                blocks.append(("BlufCardNational", content))
            continue
        if line.startswith("**") and line.endswith("**"):
            label = line.strip("* :")
            is_odisha = "odisha" in active_chapter.casefold()
            style = {
                "Exam Pointers": "PointerHeadingOdisha" if is_odisha else "PointerHeading",
                "Detailed Description": "DetailsHeadingOdisha" if is_odisha else "DetailsHeading",
                "Background": "BackgroundHeadingOdisha" if is_odisha else "BackgroundHeading",
                "Static Points": "StaticHeadingOdisha" if is_odisha else "StaticHeading",
            }.get(label, "Heading3")
            blocks.append((style, label))
            continue
        if line.startswith("- "):
            blocks.append(("DigestBullet", _sanitize_pdf_text(line[2:])))
            continue
        if pending_headline is not None:
            headline_kind = "ArticleHeadlineOdisha" if "odisha" in active_chapter.casefold() else "ArticleHeadline"
            blocks.append((headline_kind, pending_headline))
            pending_headline = None
        if line in ("**Background:**", "**Static Points:**"):
            continue
        blocks.append(("BodyText", _sanitize_pdf_text(line.replace("**", ""))))
    close_article()
    if write_digest:
        cover_blocks = [
            ("Masthead", {"edition": edition_date, "covered": covered, "articles": article_count}),
            ("CoverCaption", "Verified daily current affairs | Prepared for UPSC and OPSC revision"),
            ("TOCHeading", "IN THIS EDITION"),
            ("TOC", toc),
            ("break", ""),
            *blocks,
        ]
        render_pdf(directory / f"swayamprep_daily_digest_{edition}.pdf", cover_blocks,
                   edition=edition_date, covered=covered, contents=toc, cover=True)
    if quiz is None:
        return
    quiz_blocks = [("Title", "Daily Current Affairs Quiz"),
                   ("Heading2", f"{edition_date}  |  UPSC / OPSC  |  {len(quiz)} questions")]
    for i, row in enumerate(quiz, 1):
        quiz_blocks.append(("keep", [("ArticleHeadline", f"{i}. {row['question_en']}")] +
                            [("QuizOption", f"{key}. {option}") for key, option in row["options"].items()]))
    quiz_blocks.extend([("break", ""), ("Title", "Answer Key and Explanations")])
    for i, row in enumerate(quiz, 1):
        quiz_blocks += [("CorrectAnswer", f"{i}. {row['correct_option']}. {row['answer_en']}"),
                        ("BodyText", row["explanation_en"])]
    render_pdf(directory / f"swayamprep_mcq_{edition}.pdf", quiz_blocks, edition=edition_date)


def edition_inputs(edition, *, fetch=True):
    day, source_day = dates(edition)
    covered = source_day.isoformat()
    paper, pages = newspaper(day, fetch=fetch)
    if fetch:
        collect_public_sources(edition)
    source_dir = ROOT / "downloads" / edition
    pib = source_rows(source_dir / f"pib_national_{covered}.json", covered, "PIB")
    odisha = source_rows(source_dir / f"odisha_feed_{edition}.json", covered, "ODISHA")
    return covered, paper, pages, pib, odisha


def run(edition, directory, limit, cap):
    covered, paper, pages, pib, odisha = edition_inputs(edition)
    rules = FILTER_RULES.read_text(encoding="utf-8")
    sections = re.findall(r"<role>.*?</self_check>", rules, re.S)
    if len(sections) != 2:
        raise Blocked("Expected distinct Indian Express and PIB rules in the filter guide")
    ie_rules, pib_rules = sections
    pib_rules = pib_rules.replace("{{TARGET_DATE}}", covered).split("<output_format>", 1)[0]
    guide = EDITORIAL_RULES.read_text(encoding="utf-8")
    flow = Prepare(directory, cap)
    chosen = ie_filter(flow, paper, pages, edition, ie_rules.replace("{{TARGET_DATE}}", edition))
    pib_chosen = filter_public(flow, pib, "prepare_pib_filter",
                               pib_rules + "\nThe supplied id is the stable document ID and all input is exact-date. "
                               "Apply the score-6 threshold; return allowed as a Boolean.")
    file_id = flow.seek_file(paper, pages)
    both = chosen + pib_chosen
    national = write_articles(flow, "prepare_digest_national", [r for r in both if not is_odisha(r)], guide, covered, file_id)
    odia_chosen = filter_public(flow, odisha, "prepare_odisha_filter",
                                "Keep only consequential state policies, institutions, development, data, ecology and OPSC facts.")
    regional = write_articles(flow, "prepare_digest_odisha", [r for r in both if is_odisha(r)] + odia_chosen,
                              guide, covered, file_id)
    articles = merge_exact_articles(national + regional)
    coverage = Counter(s["group"] for a in articles for s in a["sources"])
    if not articles or not set(coverage) >= {"IE", "PIB", "ODISHA"}:
        raise Blocked("The digest has lost one or more of the requested sources")
    checked_context(flow, articles, covered)
    days = enrich_important_days(flow, covered, important_days(covered))
    markdown = digest_markdown(edition, covered, articles, days)
    (directory / "grand_master_final_verified.md").write_text(markdown, encoding="utf-8")
    dump(directory / "article_sources.json", [{"digest_headline": a["headline"], "category": a["category"], "sources": [
         {k: v for k, v in source.items() if k != "body"} for source in a["sources"]]} for a in articles] +
         [{"digest_headline": d["title"], "sources": (d.get("verified") or {}).get("sources", [d["url"]])}
          for d in days])
    export_pdfs(directory, edition, markdown)
    quiz, index = make_quiz(flow, edition, markdown, limit)
    export_pdfs(directory, edition, "", quiz, write_digest=False)
    prepare_scripts(flow, quiz, index)
    prepare_daily_intro(flow, edition, quiz)
    dump(directory / "preparation_complete.json", {"edition": edition, "covered": covered, "paper_sha256": sha(paper),
         "articles": len(articles), "source_coverage": dict(coverage),
         "category_counts": dict(Counter(a["category"] for a in articles) + Counter({"Important Days": len(days)})),
         "important_days": len(days),
         "questions": len(quiz), "audio_generated": False})
    log("preparation_complete", edition=edition, questions=len(quiz), articles=len(articles))


def main():
    stdout_utf8()
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--date", required=True)
    cli.add_argument("--limit", type=int, choices=range(1, 21), default=20)
    cli.add_argument("--max-estimated-usd", type=Decimal, help="Optional estimate limit; unset means report only")
    cli.add_argument("--dry-run", action="store_true", help="Inspect local inputs without keys, writes, or network calls")
    args = cli.parse_args()
    if args.max_estimated_usd is not None and (not args.max_estimated_usd.is_finite() or args.max_estimated_usd <= 0):
        cli.error("--max-estimated-usd must be a positive finite amount")
    day, _ = dates(args.date)
    if args.dry_run:
        try:
            covered, paper, pages, pib, odisha = edition_inputs(day.isoformat(), fetch=False)
            log("preparation_preflight", edition=day.isoformat(), covered=covered, paper_pages=pages,
                paper_sha256=sha(paper), pib=len(pib), odisha=len(odisha), calendar_matches=len(important_days(covered)),
                live_api_calls=0)
        except Blocked as exc:
            log("preparation_blocked", reason=str(exc))
            raise SystemExit(1) from None
        return
    directory = ROOT / "outputs" / day.isoformat() / "editorial-preparation"
    directory.mkdir(parents=True, exist_ok=True)
    load_dotenv(ROOT / ".env")
    if (workbook := ROOT / "api keys.xlsx").is_file():
        load_workbook_keys(workbook)
    try:
        run(day.isoformat(), directory, args.limit, args.max_estimated_usd)
    except Blocked as exc:
        log("preparation_blocked", reason=str(exc))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
