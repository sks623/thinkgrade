"""Canonical editorial categories shared by digest, PDF, and MCQ rendering."""

from __future__ import annotations

import re
import unicodedata


CATEGORIES = (
    "National Affairs",
    "Economy",
    "Banking and Finance",
    "International Affairs",
    "Science and Technology",
    "Sports Affairs",
    "Defence Affairs",
    "Awards and Honours",
    "Reports and Indices",
    "Obituaries",
    "Summits and Conferences",
    "Books and Authors",
    "Important Days",
    "Government Schemes",
    "Apps and Portals",
    "Appointments and Resignations",
    "Persons and Places in News",
    "Odisha Supplement",
)

CATEGORY_ORDER = {category: index + 1 for index, category in enumerate(CATEGORIES)}

_ALIASES = {
    "national affairs": "National Affairs",
    "national": "National Affairs",
    "polity": "National Affairs",
    "polity governance": "National Affairs",
    "polity and governance": "National Affairs",
    "governance": "National Affairs",
    "economy": "Economy",
    "economic affairs": "Economy",
    "banking": "Banking and Finance",
    "finance": "Banking and Finance",
    "banking finance": "Banking and Finance",
    "banking and finance": "Banking and Finance",
    "international": "International Affairs",
    "international affairs": "International Affairs",
    "international relations": "International Affairs",
    "science technology": "Science and Technology",
    "science and technology": "Science and Technology",
    "sports": "Sports Affairs",
    "sport": "Sports Affairs",
    "sports affairs": "Sports Affairs",
    "defence": "Defence Affairs",
    "defense": "Defence Affairs",
    "defence affairs": "Defence Affairs",
    "security defence": "Defence Affairs",
    "security and defence": "Defence Affairs",
    "awards": "Awards and Honours",
    "honours": "Awards and Honours",
    "awards and honours": "Awards and Honours",
    "reports": "Reports and Indices",
    "indices": "Reports and Indices",
    "reports and indices": "Reports and Indices",
    "indexes and reports": "Reports and Indices",
    "awards and reports": "Awards and Honours",
    "obituary": "Obituaries",
    "obituaries": "Obituaries",
    "summits": "Summits and Conferences",
    "conferences": "Summits and Conferences",
    "summits and conferences": "Summits and Conferences",
    "books": "Books and Authors",
    "authors": "Books and Authors",
    "books and authors": "Books and Authors",
    "important day": "Important Days",
    "important days": "Important Days",
    "important days and observances": "Important Days",
    "schemes": "Government Schemes",
    "government scheme": "Government Schemes",
    "government schemes": "Government Schemes",
    "apps": "Apps and Portals",
    "portals": "Apps and Portals",
    "apps and portals": "Apps and Portals",
    "appointments": "Appointments and Resignations",
    "resignations": "Appointments and Resignations",
    "appointments and resignations": "Appointments and Resignations",
    "persons and places": "Persons and Places in News",
    "persons and places in news": "Persons and Places in News",
    "persons places": "Persons and Places in News",
    "geography": "Persons and Places in News",
    "odisha": "Odisha Supplement",
    "odisha supplement": "Odisha Supplement",
    "odisha state affairs": "Odisha Supplement",
}

_BANKING = re.compile(r"\b(rbi|reserve bank|sebi|npci|bank(?:s|ing)?|psbs?|lending|deposit|monetary policy|repo rate|capital adequacy|insurance regulator)\b", re.I)
_SPORTS = re.compile(r"\b(sport(?:ing)?|cricket|football|hockey|olympic|tournament|championship|medal|athlete|match|league)\b", re.I)
_APPOINTMENT = re.compile(r"\b(appoint(?:s|ed|ment)?|takes charge|resign(?:s|ed|ation)?|named as|elected as|re-appointed|in-charge)\b", re.I)
_APP_PORTAL = re.compile(r"\b(app|portal|website|dashboard|digital platform|online platform|mobile application|gateway)\b", re.I)
_SCHEME = re.compile(r"\b(scheme|yojana|mission|abhiyan|programme|program|welfare initiative)\b", re.I)
_REPORT = re.compile(r"\b(report|index|indices|survey|ranking|ranked|scorecard)\b", re.I)
_AWARD = re.compile(r"\b(award|honou?r|prize|decoration|medal)\b", re.I)
_DEFENCE = re.compile(r"\b(defen[cs]e|military|navy|army|air force|drdo|missile|armed forces|cyber exercise)\b", re.I)
_SCIENCE = re.compile(r"\b(science|technology|research|study|vaccine|dna|pcr|isro|space|satellite|nuclear|reactor|genome|climate model|scientists?|el ni[nñ]o|monsoon|cyclone|weather|climate|imd|biodiversity|wildlife|pollution)\b", re.I)
_INTERNATIONAL = re.compile(r"\b(bilateral|foreign ministry|international|global|world body|united nations|unesco|g20|brics|diplomacy|country-to-country|re-elected to .* council)\b", re.I)
_SUMMIT = re.compile(r"\b(summit|conference|plenary|conclave|convention|ministerial meeting)\b", re.I)
_BOOK = re.compile(r"\b(book|author|novel|writer|publication|memoir)\b", re.I)
_OBITUARY = re.compile(r"\b(passes away|dies|death of|obituary|aged \d+|demise)\b", re.I)
_OBSERVANCE = re.compile(r"\b(?:world|international|national)\s+[\w-]+\s+day\b|\bday of remembrance\b|\bobservance\b", re.I)
_PLACE_PERSON = re.compile(r"\b(unesco site|gi tag|geographical indication|place in news|person in news|district in news)\b", re.I)
def _key(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"^\s*(?:chapter\s+\d+\s*[:\-–—]\s*)", "", text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _infer(headline: str) -> str:
    title = str(headline or "")
    checks = (
        (_OBSERVANCE, "Important Days"), (_OBITUARY, "Obituaries"),
        (_APPOINTMENT, "Appointments and Resignations"), (_SPORTS, "Sports Affairs"),
        (_BANKING, "Banking and Finance"), (_APP_PORTAL, "Apps and Portals"),
        (_SCHEME, "Government Schemes"), (_REPORT, "Reports and Indices"),
        (_AWARD, "Awards and Honours"), (_DEFENCE, "Defence Affairs"),
        (_INTERNATIONAL, "International Affairs"), (_SUMMIT, "Summits and Conferences"),
        (_BOOK, "Books and Authors"), (_PLACE_PERSON, "Persons and Places in News"),
    )
    for pattern, category in checks:
        if pattern.search(title):
            return category
    if _SCIENCE.search(title):
        return "Science and Technology"
    return "National Affairs"


def canonical_category(raw: str | None, headline: str = "", group: str = "") -> str:
    """Resolve source/model labels to the fixed exam-category vocabulary."""
    if str(group or "").strip().upper() == "ODISHA":
        return "Odisha Supplement"

    label = _key(raw or "")
    if label in _ALIASES:
        resolved = _ALIASES[label]
        title = str(headline or "")
        if resolved == "Economy" and _BANKING.search(title):
            return "Banking and Finance"
        if resolved == "Government Schemes" and _APP_PORTAL.search(title):
            return "Apps and Portals"
        if resolved == "Awards and Honours" and _REPORT.search(title) and not _AWARD.search(title):
            return "Reports and Indices"
        return resolved

    if label in {"environment", "environment ecology", "environment and ecology", "environmental affairs"}:
        return "Science and Technology" if _SCIENCE.search(headline) else "National Affairs"
    if label in {"social issues welfare", "social issues and welfare", "social welfare"}:
        return "Government Schemes" if _SCHEME.search(headline) else "National Affairs"
    if label in {"awards and reports", "awards reports"}:
        if _REPORT.search(headline) and not _AWARD.search(headline):
            return "Reports and Indices"
        return "Awards and Honours"
    if label in {"government schemes apps and portals", "schemes apps portals"}:
        return "Apps and Portals" if _APP_PORTAL.search(headline) else "Government Schemes"
    if label in {"national and international affairs", "current affairs", "national international"}:
        return _infer(headline)
    if label and label not in {"uncategorized", "general", "other", "news"}:
        # A valid-looking but unfamiliar model label must never escape the enum.
        return _infer(headline)
    return _infer(headline)


def chapter_category(chapter: str, headline: str = "") -> str:
    text = str(chapter or "").strip()
    if text.casefold().startswith("special supplement"):
        return "Odisha Supplement"
    if "odisha supplement" in text.casefold() or "odisha state affairs" in text.casefold():
        return "Odisha Supplement"
    return canonical_category(text, headline)


def category_prompt_parts(library: str) -> tuple[str, dict[str, tuple[str, str]]]:
    """Parse exact universal, source-rule, and category prompt text from the local guide."""
    section_matches = list(re.finditer(r"(?m)^##\s+\*\*SECTION\s+(\d+)\s+[—-].*?\*\*\s*$", library))
    sections: dict[int, str] = {}
    for index, match in enumerate(section_matches):
        end = section_matches[index + 1].start() if index + 1 < len(section_matches) else len(library)
        sections[int(match.group(1))] = library[match.end():end].strip()

    universal_block = sections.get(0, "")
    universal = re.sub(r"(?m)^###\s+\*\*\*.*?\*\*\*\s*$", "", universal_block, count=1).strip()
    universal = re.sub(r"\n---\s*$", "", universal).strip()

    section_for = {
        1: ("National Affairs",), 2: ("Economy", "Banking and Finance"),
        3: ("International Affairs",), 4: ("Science and Technology",),
        5: ("Sports Affairs",), 6: ("Defence Affairs",), 7: ("Awards and Honours",),
        8: ("Reports and Indices",), 9: ("Obituaries",), 10: ("Summits and Conferences",),
        11: ("Books and Authors",), 12: ("Important Days",),
        13: ("Government Schemes", "Apps and Portals"),
        14: ("Appointments and Resignations",), 15: ("Persons and Places in News",),
        16: ("Odisha Supplement",),
    }
    prompts: dict[str, tuple[str, str]] = {}
    for number, categories in section_for.items():
        block = sections.get(number, "")
        source_match = re.search(
            r"(?ms)^###\s+\*\*SOURCE RULES\s+[—-].*?\*\*\s*\n(.*?)(?=^###\s+\*\*|\Z)", block)
        prompt_match = re.search(
            r"(?ms)^###\s+\*\*PROMPT\s+[—-].*?\*\*\s*\n(.*?)(?=^###\s+\*\*|\Z)", block)
        if not source_match or not prompt_match:
            raise ValueError(f"Strict prompt guide section {number} lacks source rules or prompt")
        source_rules = source_match.group(1).strip()
        category_prompt = prompt_match.group(1).strip()
        category_prompt = re.sub(r"\\?\[PASTE UNIVERSAL PREAMBLE HERE\\?\]", "", category_prompt).strip()
        for category in categories:
            prompts[category] = (source_rules, category_prompt)

    missing = set(CATEGORIES) - set(prompts)
    if missing:
        raise ValueError("Strict prompt guide is missing canonical categories: " + ", ".join(sorted(missing)))
    return universal, prompts


def compose_article_prompt(library: str, category: str, output_contract: str) -> str:
    canonical = canonical_category(category)
    universal, prompts = category_prompt_parts(library)
    source_rules, category_prompt = prompts[canonical]
    return "\n\n".join(part for part in (
        universal,
        "SOURCE RULES — " + canonical + "\n" + source_rules,
        "CATEGORY PROMPT — " + canonical + "\n" + category_prompt,
        "FINAL OUTPUT CONTRACT\n" + output_contract,
    ) if part.strip())


VIDEO_THEMES = {
    "National Affairs": "civic_axis", "Economy": "market_wave",
    "Banking and Finance": "capital_orbit", "International Affairs": "global_arc",
    "Science and Technology": "orbital_lab", "Sports Affairs": "kinetic_track",
    "Defence Affairs": "radar_sweep", "Awards and Honours": "laurel_rise",
    "Reports and Indices": "metric_grid", "Obituaries": "remembrance_halo",
    "Summits and Conferences": "converging_rings", "Books and Authors": "page_turn",
    "Important Days": "calendar_sunrise", "Government Schemes": "delivery_path",
    "Apps and Portals": "interface_nodes", "Appointments and Resignations": "handover_orbit",
    "Persons and Places in News": "atlas_pin", "Odisha Supplement": "coastal_terrace",
}

VIDEO_ACCENTS = {
    "National Affairs": "#F59E0B", "Economy": "#E5C17B", "Banking and Finance": "#34D399",
    "International Affairs": "#818CF8", "Science and Technology": "#38BDF8",
    "Sports Affairs": "#FB7185", "Defence Affairs": "#FB923C", "Awards and Honours": "#F472B6",
    "Reports and Indices": "#22D3EE", "Obituaries": "#A78BFA", "Summits and Conferences": "#2DD4BF",
    "Books and Authors": "#FBBF24", "Important Days": "#C084FC", "Government Schemes": "#4ADE80",
    "Apps and Portals": "#60A5FA", "Appointments and Resignations": "#F87171",
    "Persons and Places in News": "#A3E635", "Odisha Supplement": "#D97706",
}

PDF_TAGS = {
    "National Affairs": "NATIONAL AFFAIRS", "Economy": "ECONOMY",
    "Banking and Finance": "BANKING & FINANCE", "International Affairs": "INTERNATIONAL",
    "Science and Technology": "SCIENCE & TECHNOLOGY", "Sports Affairs": "SPORTS",
    "Defence Affairs": "DEFENCE", "Awards and Honours": "AWARDS & HONOURS",
    "Reports and Indices": "REPORTS & INDICES", "Obituaries": "OBITUARIES",
    "Summits and Conferences": "SUMMITS & CONFERENCES", "Books and Authors": "BOOKS & AUTHORS",
    "Important Days": "IMPORTANT DAYS", "Government Schemes": "GOVERNMENT SCHEMES",
    "Apps and Portals": "APPS & PORTALS", "Appointments and Resignations": "APPOINTMENTS",
    "Persons and Places in News": "PERSONS & PLACES", "Odisha Supplement": "ODISHA",
}

PDF_TAG_COLORS = {
    "National Affairs": ("#FEF3C7", "#92400E"), "Economy": ("#FEF3C7", "#854D0E"),
    "Banking and Finance": ("#DCFCE7", "#166534"), "International Affairs": ("#E0E7FF", "#3730A3"),
    "Science and Technology": ("#E0F2FE", "#075985"), "Sports Affairs": ("#FFE4E6", "#9F1239"),
    "Defence Affairs": ("#FFEDD5", "#9A3412"), "Awards and Honours": ("#FCE7F3", "#9D174D"),
    "Reports and Indices": ("#CFFAFE", "#155E75"), "Obituaries": ("#EDE9FE", "#5B21B6"),
    "Summits and Conferences": ("#CCFBF1", "#115E59"), "Books and Authors": ("#FEF9C3", "#854D0E"),
    "Important Days": ("#F3E8FF", "#6B21A8"), "Government Schemes": ("#DCFCE7", "#166534"),
    "Apps and Portals": ("#DBEAFE", "#1E40AF"), "Appointments and Resignations": ("#FEE2E2", "#991B1B"),
    "Persons and Places in News": ("#ECFCCB", "#3F6212"), "Odisha Supplement": ("#FFF7ED", "#7C2D12"),
}
