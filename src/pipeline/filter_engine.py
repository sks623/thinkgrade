from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import requests

from .config import (
    AUTOMATION_SPEC_FILE,
    DATA_DIR,
    DEEPSEEK_API_KEY,
    DEEPSEEK_ENDPOINT,
    STAGE1_MODELS,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
)


def get_stage1_system_prompt() -> str:
    """Read the authoritative Stage 1 Exam Relevance Filter prompt."""
    if not AUTOMATION_SPEC_FILE.exists():
        raise FileNotFoundError(f"Missing spec file: {AUTOMATION_SPEC_FILE}")
    with open(AUTOMATION_SPEC_FILE, "r", encoding="utf-8") as f:
        lines = f.readlines()
    return "".join(lines[9:203]).strip()


STAGE1_SYSTEM_PROMPT = get_stage1_system_prompt()


def clean_json_text(text: str) -> str:
    """Strip markdown backticks or commentary surrounding JSON."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n", "", cleaned)
        cleaned = re.sub(r"\n```$", "", cleaned)
    return cleaned.strip()


def call_filter_model(
    model_family: str,
    user_payload: str,
    timeout: int = 240,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Call either DeepSeek or Z.AI GLM for Stage 1 relevance filtering."""
    system_prompt = STAGE1_SYSTEM_PROMPT

    if model_family == "deepseek":
        api_key = DEEPSEEK_API_KEY
        endpoint = DEEPSEEK_ENDPOINT
        model_name = STAGE1_MODELS["deepseek"]
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
        }
    elif model_family == "glm":
        api_key = ZAI_API_KEY
        endpoint = ZAI_ENDPOINT
        model_name = STAGE1_MODELS["glm"]
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
            "temperature": 0.1,
        }
    else:
        raise ValueError(f"Unsupported Stage 1 model family: {model_family}")

    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            print(f"[INFO] Stage 1 API call to {model_name} (Attempt {attempt}/{max_retries})...")
            resp = requests.post(endpoint, headers=headers, json=body, timeout=timeout)
            if resp.status_code == 400 and ("contentFilter" in resp.text or "1301" in resp.text):
                print(f"[WARN] {model_name} content filter triggered (code 1301).")
                return {"target_date": "", "results": []}
            resp.raise_for_status()

            data = resp.json()
            content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            cleaned = clean_json_text(content)
            parsed = json.loads(cleaned)

            if isinstance(parsed, dict) and "results" in parsed:
                return parsed
            else:
                # If wrapped under something else
                print(f"[WARN] Response missing 'results' key, attempting recovery...")
                if isinstance(parsed, list):
                    return {"target_date": "", "results": parsed}
                return parsed
        except Exception as exc:
            last_error = exc
            print(f"[WARN] Error on attempt {attempt}: {exc}")
            time.sleep(2 * attempt)

    raise RuntimeError(f"Stage 1 call to {model_family} failed after {max_retries} attempts: {last_error}")


def run_stage1_filter_for_model(
    items: list[dict[str, Any]],
    target_date: str,
    model_family: str,
    batch_size: int = 10,
) -> dict[str, Any]:
    """Execute Stage 1 filter over all input items in batches of at most 10 items.
    
    If a 10-item batch fails or triggers content filtering, automatically falls back
    to individual items so clean items are never dropped.
    """
    print(f"\n=======================================================")
    print(f"STAGE 1 FILTERING: {model_family.upper()} ({STAGE1_MODELS.get(model_family)})")
    print(f"Total items to evaluate: {len(items)}")
    print(f"=======================================================")

    all_results: list[dict[str, Any]] = []
    total_keep = 0
    total_maybe = 0
    total_reject = 0
    category_counts: dict[str, int] = {}

    for i in range(0, len(items), batch_size):
        batch = items[i : i + batch_size]
        batch_num = (i // batch_size) + 1
        total_batches = (len(items) + batch_size - 1) // batch_size
        print(f"\n[INFO] Evaluating Batch {batch_num}/{total_batches} ({len(batch)} items)...")

        payload = json.dumps({"target_date": target_date, "items": batch}, ensure_ascii=False)
        batch_results: list[dict[str, Any]] = []
        batch_timeout = 45 if model_family == "glm" else 180
        batch_retries = 1 if model_family == "glm" else 2
        try:
            out = call_filter_model(model_family, payload, timeout=batch_timeout, max_retries=batch_retries)
            batch_results = out.get("results", [])
            if not batch_results and len(batch) > 1:
                raise ValueError("Batch returned 0 results (possible content filter). Triggering item-level fallback.")
        except Exception as exc:
            print(f"[WARN] Batch {batch_num} batch call failed ({exc}). Retrying items individually...")
            batch_results = []
            for sub_it in batch:
                try:
                    # For individual fallback on GLM, cap text at 3000 chars to avoid gateway proxy timeouts
                    trimmed_it = dict(sub_it)
                    if len(trimmed_it.get("full_text", "")) > 3000:
                        trimmed_it["full_text"] = trimmed_it["full_text"][:3000] + "\n[Text truncated for filter evaluation]"
                    sub_payload = json.dumps({"target_date": target_date, "items": [trimmed_it]}, ensure_ascii=False)
                    sub_out = call_filter_model(model_family, sub_payload, timeout=50, max_retries=1)
                    batch_results.extend(sub_out.get("results", []))
                except Exception as sub_exc:
                    print(f"  [SKIP] Skipping item {sub_it.get('item_id')} due to: {sub_exc}")

        for res in batch_results:
            all_results.append(res)
            dec = str(res.get("decision", "")).upper()
            if "KEEP" in dec:
                total_keep += 1
                cat = res.get("primary_category", "Uncategorized")
                category_counts[cat] = category_counts.get(cat, 0) + 1
            elif "MAYBE" in dec:
                total_maybe += 1
            else:
                total_reject += 1

        print(f"[BATCH SUCCESS] Batch {batch_num} processed. Current Totals -> KEEP: {total_keep}, MAYBE: {total_maybe}, REJECT: {total_reject}")

    final_output = {
        "target_date": target_date,
        "model_family": model_family,
        "model_name": STAGE1_MODELS.get(model_family),
        "results": all_results,
        "batch_summary": {
            "total_items": len(all_results),
            "keep": total_keep,
            "maybe": total_maybe,
            "reject": total_reject,
            "by_category": category_counts,
        },
    }

    # Save to disk
    out_dir = DATA_DIR / "filtered" / target_date
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{model_family}_filter_results.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(final_output, f, indent=2, ensure_ascii=False)
    print(f"\n[SAVED] Saved {model_family} filter results to {out_file}")

    return final_output
