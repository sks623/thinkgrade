from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import requests

from .config import (
    DATA_DIR,
    DEEPSEEK_API_KEY,
    DEEPSEEK_ENDPOINT,
    GEMINI_API_KEY,
    GEMINI_ENDPOINT_TEMPLATE,
    PROMPT_RULES_FILE,
    ROOT_DIR,
    STAGE2_MODELS,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
)


def load_category_prompts() -> tuple[str, dict[str, dict[str, str]]]:
    """Load the Universal System Preamble and category prompts."""
    # Attempt loading from existing cache
    cache_file = ROOT_DIR / "thinkgrade-pipeline" / "data" / "static" / "prompt_guide_map.json"
    categories: dict[str, dict[str, str]] = {}
    preamble = ""

    if PROMPT_RULES_FILE.exists():
        text = PROMPT_RULES_FILE.read_text(encoding="utf-8-sig")
        # Extract Section 0
        m = re.search(r"##\s+\*\*SECTION 0.*?---\s*\n", text, flags=re.S)
        if m:
            preamble = m.group(0).strip()

    if cache_file.exists():
        try:
            cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
            categories = cached_data.get("categories", {})
        except Exception:
            pass

    if not preamble:
        preamble = (
            "You are a current-affairs editor for thinkgrade.in, an Indian competitive-exam "
            "content platform targeting UPSC, SSC CGL/CHSL, Banking, and OPSC (Odisha) aspirants. "
            "Convert raw source text into exam-ready, DAKSH-style articles. "
            "Preserve source facts, dates, ₹ amounts, and proper nouns exactly."
        )

    return preamble, categories


PREAMBLE, CATEGORY_PROMPTS = load_category_prompts()


def normalize_category_name(cat: str) -> str:
    """Normalize category name to match prompt keys."""
    cat_clean = (cat or "").strip().lower()
    mapping = {
        "polity": "National Affairs",
        "polity & governance": "National Affairs",
        "national affairs": "National Affairs",
        "economy": "Economy",
        "banking": "Banking and Finance",
        "international relations": "International Affairs",
        "international affairs": "International Affairs",
        "security & defence": "Defence Affairs",
        "defence": "Defence Affairs",
        "science & technology": "Science and Technology",
        "environment & ecology": "Environment and Ecology",
        "social issues & welfare": "National Affairs",
        "government schemes": "Government Schemes",
        "reports, indices & rankings": "Reports and Indices",
        "awards, appointments & persons": "Appointments and Resignations",
        "sports & events": "Sports Affairs",
        "odisha": "Odisha Supplement",
    }
    for k, v in mapping.items():
        if k in cat_clean:
            return v
    return "National Affairs"


def compose_stage2_prompt(
    category: str,
    target_date: str,
    items: list[dict[str, Any]],
) -> str:
    """Compose the Category Generation Prompt for up to 5 items."""
    norm_cat = normalize_category_name(category)
    cat_block = CATEGORY_PROMPTS.get(norm_cat, {})
    cat_prompt = cat_block.get("prompt", "")
    source_rules = cat_block.get("source_rules", "")

    items_text = []
    for idx, it in enumerate(items, 1):
        s_ref = it.get("source_reference", {})
        src_name = s_ref.get("source") or it.get("source", "Source")
        page_no = s_ref.get("page_number") or it.get("page_number")
        doc_id = s_ref.get("document_id") or it.get("document_id")

        ref_str = f"SOURCE: {src_name}"
        if page_no:
            ref_str += f" | Page {page_no}"
        if doc_id:
            ref_str += f" | Doc ID {doc_id}"
        ref_str += f" | Date: {target_date}"

        headline = it.get("headline", "Untitled Item")
        full_text = it.get("full_text", "")
        items_text.append(
            f"=== ARTICLE {idx} ===\n"
            f"ITEM ID: {it.get('item_id', f'item_{idx}')}\n"
            f"HEADLINE: {headline}\n"
            f"REFERENCE: [{ref_str}]\n"
            f"SOURCE TEXT:\n{full_text}\n"
        )

    all_items_content = "\n\n".join(items_text)

    composed = f"""{PREAMBLE}

TARGET PUBLICATION DATE: {target_date}
TARGET CATEGORY: {norm_cat}

CATEGORY EMPHASIS RULES:
{cat_prompt}

CRITICAL RULES FOR SEARCH & GROUNDING:
- Search mode is enabled.
- You MUST use search ONLY for the "Background" section (for recent news regarding the 2 primary entities within TARGET_DATE ± 7 days).
- For all other sections (Headline, BLUF, Summary bullets, Detailed Description, Static Points): you MUST strictly use ONLY the provided source text above.
- NEVER invent or import external figures, percentages, dates, or opinions into the summary bullets.
- If a fact is not in the text, do not assume it.

REQUIRED OUTPUT STRUCTURE PER ARTICLE:
For each article, format cleanly as follows:

**[Bold Headline — 6 to 12 words]**

**BLUF:** [40–60 words answering the top exam question on this topic]

**Summary**
- [Lead fact, names actor clearly]
- [Responsible Ministry / Organisation]
- [Target beneficiaries / affected party]
- [Outlay / key figures involved if present]
- [Timeline / deadlines]
- [Clear objective]

**Detailed Description**
[3–5 source-locked sentences covering objective and facts. No interpretation.]

**Background**
[2–4 sentences per main party based on search grounding within {target_date} ± 7 days.]

**Static Points**
- Established: [date if applicable]
- Headquarters: [city if applicable]
- Head: [designation and name if applicable]

[SOURCE: {items[0].get('source', 'News Source')} | Publication Date: {target_date}]

═════════════════════════════════════════════════════════════════
SOURCE ITEMS TO PROCESS ({len(items)} items):
═════════════════════════════════════════════════════════════════
{all_items_content}
"""
    return composed


def call_stage2_model(
    model_family: str,
    prompt: str,
    timeout: int = 180,
    max_retries: int = 3,
) -> str:
    """Call the higher model family with web-search enabled."""
    if model_family == "gemini":
        model_name = STAGE2_MODELS["gemini"]
        endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model=model_name, key=GEMINI_API_KEY)
        headers = {"Content-Type": "application/json"}
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.2},
        }
    elif model_family == "glm":
        model_name = STAGE2_MODELS["glm"]
        endpoint = ZAI_ENDPOINT
        headers = {
            "Authorization": f"Bearer {ZAI_API_KEY}",
            "Content-Type": "application/json",
        }
        body = {
            "model": model_name,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }
    elif model_family == "deepseek":
        model_name = STAGE2_MODELS["deepseek"]
        endpoint = DEEPSEEK_ENDPOINT
        headers = {
            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
            "Content-Type": "application/json",
        }
        body = {
            "model": model_name,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }
    else:
        raise ValueError(f"Unknown Stage 2 model: {model_family}")

    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            print(f"[INFO] Stage 2 API call to {model_name} (Attempt {attempt}/{max_retries})...")
            # For GLM on retry, switch to standard completion without web_search tool if it timed out
            if model_family == "glm" and attempt > 1 and "tools" in body:
                print(f"[INFO] GLM fallback: switching to prompt-based search directive without API tool...")
                body.pop("tools", None)

            resp = requests.post(endpoint, headers=headers, json=body, timeout=timeout)
            resp.raise_for_status()

            if model_family == "gemini":
                data = resp.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts)
                return text.strip()
            else:
                data = resp.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                return content.strip()
        except Exception as exc:
            last_error = exc
            print(f"[WARN] Stage 2 {model_name} attempt {attempt} failed: {exc}")
            time.sleep(4 * attempt)

    raise RuntimeError(f"Stage 2 call to {model_family} failed after {max_retries} attempts: {last_error}")


def run_stage2_generation_for_model(
    kept_items: list[dict[str, Any]],
    target_date: str,
    model_family: str,
    batch_size: int = 5,
) -> dict[str, Any]:
    """Group kept items by category and generate DAKSH articles using the specified model."""
    print(f"\n=======================================================")
    print(f"STAGE 2 GENERATION: {model_family.upper()} ({STAGE2_MODELS.get(model_family)})")
    print(f"Total kept items to generate: {len(kept_items)}")
    print(f"=======================================================")

    # Group by primary category
    by_category: dict[str, list[dict[str, Any]]] = {}
    for item in kept_items:
        cat = item.get("primary_category") or "National Affairs"
        by_category.setdefault(cat, []).append(item)

    generated_chapters: dict[str, list[dict[str, Any]]] = {}
    total_articles = 0

    for cat_name, cat_items in by_category.items():
        print(f"\n[INFO] Generating Category '{cat_name}' ({len(cat_items)} items)...")
        generated_chapters[cat_name] = []

        # Batch up to 5 items
        for i in range(0, len(cat_items), batch_size):
            batch = cat_items[i : i + batch_size]
            prompt = compose_stage2_prompt(cat_name, target_date, batch)
            try:
                output_text = call_stage2_model(model_family, prompt)
                generated_chapters[cat_name].append(
                    {
                        "batch_index": (i // batch_size) + 1,
                        "item_ids": [it.get("item_id") for it in batch],
                        "headlines": [it.get("headline") for it in batch],
                        "generated_content": output_text,
                    }
                )
                total_articles += len(batch)
                print(f"[SUCCESS] Generated batch {(i // batch_size) + 1} for '{cat_name}'.")
            except Exception as exc:
                print(f"[ERROR] Failed to generate batch for '{cat_name}': {exc}")

    final_payload = {
        "target_date": target_date,
        "model_family": model_family,
        "model_name": STAGE2_MODELS.get(model_family),
        "total_articles": total_articles,
        "chapters": generated_chapters,
    }

    # Save to disk
    out_dir = DATA_DIR / "generated" / target_date
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{model_family}_generated.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(final_payload, f, indent=2, ensure_ascii=False)
    print(f"[SAVED] Saved {model_family} generation output to {out_file}")

    return final_payload
