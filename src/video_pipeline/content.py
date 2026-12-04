from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import fitz

from .categories import chapter_category


class Blocked(RuntimeError):
    """A recoverable run that must not publish."""


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dump(path: Path, value) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dates(edition: str) -> tuple[date, date]:
    day = date.fromisoformat(edition)
    if day.isoformat() != edition:
        raise ValueError("Use YYYY-MM-DD")
    return day, day - timedelta(days=1)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(c if c.isalnum() or unicodedata.category(c).startswith("M")
                            else " " for c in text).split())


def contains(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def validate_edition(pdf: Path, markdown: Path, edition: str) -> list[str]:
    day, covered = dates(edition)
    head = markdown.read_text(encoding="utf-8-sig").splitlines()[:10]
    for labels, label, expected in ((('target edition date',), "target edition date", day),
                                    (("covering developments", "coverage"), "covering developments", covered)):
        expected_text = normalize(f"{expected.day} {expected:%B %Y}")
        if not any(any(alias in normalize(line) for alias in labels) and
                   any(contains(normalize(line), token) for token in
                       (expected_text, normalize(expected.isoformat())))
                   for line in head):
            raise Blocked(f"Verified Markdown does not declare the expected {label}")
    with fitz.open(pdf) as document:
        pages = [normalize(page.get_text()) for page in document]
    if not pages or len(" ".join(pages)) < 300:
        raise Blocked("Final PDF is missing readable text")
    cover = " ".join(pages[:2])
    date_strings = (normalize(day.isoformat()), normalize(f"{day.day} {day:%B %Y}"),
                    normalize(f"{day:%B} {day.day} {day:%Y}"))
    if not any(contains(cover, s) for s in date_strings):
        raise Blocked("PDF cover does not declare the expected edition date")
    return pages


@dataclass
class Article:
    title: str
    category: str
    current: list[str] = field(default_factory=list)
    answerable: list[str] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)
    lead: str = ""
    background: list[str] = field(default_factory=list)
    static: list[str] = field(default_factory=list)

    @property
    def article_id(self):
        return hashlib.sha256(f"{self.category}|{normalize(self.title)}".encode()).hexdigest()[:16]


SECTION = re.compile(r"^\s*\*\*([^*]+?)(?::\*\*|\*\*:?)\s*(.*)$")
CURRENT = {"bluf", "summary", "exam pointers", "summary exam pointers", "detailed description"}
ANSWERABLE = {"bluf", "summary", "exam pointers", "summary exam pointers"}
CONTEXT = {"background": "background", "static points": "static", "static gk": "static"}
CHAPTER = re.compile(r"^\s*(?:chapter\s+\d+\s*[:\-–—].+|special supplement\s*[:\-–—].+)\s*$", re.I)
HISTORY = re.compile(r"^(?:history(?: and origin)?|origin|first observance|static points|background|"
                     r"when observed|constitutional and statutory purpose)\b")


def read_articles(markdown: str) -> dict[str, Article]:
    chapter, section = "", ""
    active = None
    output = {}
    for line in markdown.splitlines():
        heading = re.match(r"^(#{1,3})\s+(\S.*?)\s*$", line)
        plain_chapter = CHAPTER.fullmatch(line)
        if plain_chapter:
            chapter, active, section = line.strip(), None, ""
            continue
        if heading:
            level, title = len(heading[1]), heading[2].strip("* ")
            if level <= 2 and CHAPTER.fullmatch(title):
                chapter, active, section = title, None, ""
            elif level == 3 or (level == 2 and chapter and re.match(r"^\d+(?:\.\d+)+\s+", title)):
                active, section = Article(title, chapter_category(chapter, title)), ""
                output[active.article_id] = active
            elif level <= 2:
                active, section = None, ""
            continue
        if not active or not line.strip() or line.strip() == "---":
            continue
        label = SECTION.match(line)
        if label:
            section, line = normalize(label[1]), label[2]
        if section not in CURRENT and section not in CONTEXT:
            continue
        line = re.sub(r"^\s*[-*+]\s+", "", line).replace("**", "").strip()
        if line and section in CONTEXT:
            getattr(active, CONTEXT[section]).append(line)
            continue
        if not line or HISTORY.match(normalize(line)):
            continue
        active.current.append(line)
        if section in ANSWERABLE:
            active.answerable.append(line)
        if section == "bluf":
            active.lead = line
        elif section != "detailed description" and normalize(line) not in map(normalize, active.summary):
            active.summary.append(line)
    return {key: article for key, article in output.items() if article.current}


def validate_candidates(raw, articles: dict[str, Article], pages: list[str]):
    result, rejected = [], []
    stories, events, answers = set(), set(), set()
    if not isinstance(raw, list):
        return result, [{"reason": "items must be a JSON array"}]
    for index, item in enumerate(raw, 1):
        def reject(reason):
            rejected.append({"candidate": index,
                             "article_id": item.get("article_id") if isinstance(item, dict) else None,
                             "event_key": item.get("event_key") if isinstance(item, dict) else None,
                             "reason": reason})

        if not isinstance(item, dict) or not isinstance(item.get("article_id"), str):
            reject("missing article_id")
            continue
        article_id = item["article_id"]
        article = articles.get(article_id)
        if not article:
            reject("article_id is not in the parsed digest")
            continue
        if not article.answerable:
            reject("article has no current-news BLUF, Summary or Exam Pointers")
            continue
        if article_id in stories:
            reject("duplicate article; one question per story")
            continue
        keys = ("event_key", "question_en", "explanation_en", "answer_en", "correct_option")
        if any(not isinstance(item.get(key), str) or not item[key].strip() for key in keys):
            reject("missing required question, answer, event or explanation field")
            continue
        option, opts = item["correct_option"], item.get("options")
        if (not isinstance(opts, dict) or set(opts) != set("ABCD") or
                any(not isinstance(v, str) or not normalize(v) or len(v) > 120 for v in opts.values()) or
                len({normalize(v) for v in opts.values()}) != 4 or option not in "ABCD" or
                opts.get(option) != item["answer_en"] or
                len(item["question_en"]) > 230 or len(item["explanation_en"]) > 1600):
            reject("options must be distinct A-D choices and answer_en must exactly equal the correct option")
            continue
        action = normalize(item["event_key"])
        identity = (normalize(item["question_en"]), normalize(item["answer_en"]))
        if not action or action in events or identity in answers:
            reject("duplicate or empty event/question-answer pair")
            continue
        proof = item.get("evidence")
        if not isinstance(proof, list) or not 1 <= len(proof) <= 5:
            reject("provide one to five evidence records")
            continue
        article_text = normalize(" ".join(article.answerable))
        evidence_error = None
        for ref in proof:
            if not isinstance(ref, dict) or type(ref.get("page")) is not int or not 1 <= ref["page"] <= len(pages):
                evidence_error = "evidence page is outside the supplied source"
                break
            source_quote = ref.get("quote")
            digest_quote = ref.get("digest_quote") or ref.get("article_quote") or source_quote
            if not isinstance(source_quote, str) or len(normalize(source_quote).split()) < 5:
                evidence_error = "source evidence must be a verbatim quote of at least five words"
                break
            if not contains(normalize(pages[ref["page"] - 1]), normalize(source_quote)):
                evidence_error = "source quote does not match the cited page"
                break
            if not isinstance(digest_quote, str) or not contains(article_text, normalize(digest_quote)):
                evidence_error = "digest_quote is not an exact excerpt from current-news BLUF/Summary/Exam Pointers"
                break
        if evidence_error:
            reject(evidence_error)
            continue
        answer = normalize(item["answer_en"])
        if not any(contains(normalize(ref.get("digest_quote") or ref.get("article_quote") or ref["quote"]), answer)
                   and contains(normalize(ref["quote"]), answer) for ref in proof):
            reject("the exact answer must appear in both the digest excerpt and source quote")
            continue
        stories.add(article_id)
        events.add(action)
        answers.add(identity)
        pointers = article.summary or ([article.lead] if article.lead else article.current[:1])
        result.append({key: item[key] for key in (*keys, "options", "evidence", "article_id")} |
                      {"question_id": f"q-{article_id}", "category": article.category,
                       "headline": article.title,
                       "pointers": {f"p{i}": point for i, point in enumerate(pointers, 1)}})
    return result, rejected


def candidates(raw, articles: dict[str, Article], pages: list[str]) -> list[dict]:
    return validate_candidates(raw, articles, pages)[0]


def validate_scripts(raw, wanted: list[dict]) -> dict:
    expected = {item["question_id"]: set(item["pointers"]) for item in wanted}
    accepted = {}
    if not isinstance(raw, list):
        return accepted
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("question_id"), str):
            continue
        key = item["question_id"]
        covered = item.get("covered_pointer_ids")
        fields = ("reveal_lead_in_or", "explanation_or")
        if (key not in expected or not isinstance(covered, list) or
                not all(isinstance(value, str) for value in covered) or set(covered) != expected[key] or
                item.get("unexplained_pointer_ids") != [] or
                not all(isinstance(item.get(name), str) and re.search(r"[\u0b05-\u0b39]", item[name])
                        for name in fields)):
            continue
        accepted[key] = {name: item[name].strip() for name in fields}
    return accepted
