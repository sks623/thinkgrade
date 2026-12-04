from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import (
    DATA_DIR,
    GEMINI_API_KEY,
    GEMINI_ENDPOINT_TEMPLATE,
    OUTPUTS_DIR,
)

TARGET_IE_DATE = "2026-11-01"
TARGET_PIB_DATE = "2026-10-31"


def assemble_grand_prompt() -> tuple[str, dict[str, int]]:
    print("[1/4] Loading prompt rules from strict prompt rules .md...")
    rules_path = ROOT_DIR / "strict prompt rules .md"
    rules_text = rules_path.read_text(encoding="utf-8")

    print("[2/4] Loading today's Indian Express (24 pages)...")
    ep_dir = ROOT_DIR / "downloads" / TARGET_IE_DATE / "indian_express" / "extracted_pages"
    ie_pages = sorted(ep_dir.glob("page_*.txt"))
    ie_parts = []
    for pf in ie_pages:
        p_num = re.search(r"page_(\d+)", pf.name).group(1)
        txt = pf.read_text(encoding="utf-8").strip()
        ie_parts.append(f"--- PAGE {int(p_num)} ---\n{txt}")
    ie_full_text = "\n\n".join(ie_parts)

    print("[3/4] Loading 14 exam-oriented filtered PIB releases...")
    ds_json_path = DATA_DIR / "new_filtered" / TARGET_IE_DATE / "deepseek_filtered.json"
    ds_items = json.load(open(ds_json_path, encoding="utf-8"))
    pib_allowed = [x for x in ds_items if x.get("source") == "PIB" and x.get("decision") == "ALLOWED"]

    pib_dir = ROOT_DIR / "downloads" / TARGET_PIB_DATE / "pib_national"
    pib_parts = []
    for p in pib_allowed:
        doc_id = str(p.get("document_id", ""))
        matches = list(pib_dir.glob(f"*{doc_id}*.json"))
        if matches:
            raw_d = json.loads(matches[0].read_text(encoding="utf-8"))
            ministry = raw_d.get("section") or p.get("category") or "Government of India"
            headline = raw_d.get("headline") or raw_d.get("title") or p.get("headline", "")
            body = raw_d.get("full_text") or raw_d.get("raw_text") or ""
            pib_parts.append(f"==================================================\n[PIB DOCUMENT ID: {doc_id} | Ministry: {ministry}]\nTITLE: {headline}\nTEXT:\n{body}\n==================================================")
    pib_full_text = "\n\n".join(pib_parts)

    print("[4/4] Constructing master grand prompt...")
    grand_prompt = f"""You are the Lead Current Affairs Editor for thinkgrade.in, preparing the comprehensive, publication-grade daily current affairs digest for aspirants of UPSC (Civil Services Mains + Prelims), SSC CGL, Banking, and OPSC examinations.

Below are the complete, binding rules from the THINKGRADE.IN PROMPT LIBRARY:
{rules_text}

════════════════════════════════════════════════════════════════════════════════════════════
CRITICAL SOURCE & WEB SEARCH RESTRICTIONS (STRICT ENFORCEMENT - ZERO COMPROMISE):
════════════════════════════════════════════════════════════════════════════════════════════
1. WEB SEARCH IS PERMITTED AND REQUIRED ONLY FOR:
   (a) Static Points:
       - Established date/year
       - Headquarters (city, state/country)
       - Current Head (name + official designation)
       - Constitutional Article, statutory Act, or institutional background
   (b) Background:
       - Factual prior context and recent milestone history of the two most important entities/parties in the news
   (c) Important Days (if an entry covers a designated UN or National Day):
       - Theme for the year, observance history, nodal agency
2. ALL OTHER SECTIONS MUST BE COMPLETELY SOURCED FROM THE PROVIDED SOURCE TEXTS ONLY:
   - Headline (6 to 12 words, bold, declarative)
   - BLUF (40 to 60 words answering the single most likely exam MCQ)
   - Summary bullet points (WHO did WHAT, Ministry/Org, Outlay/₹ figures, Beneficiaries, Timeline/Deadlines, Purpose)
   - Detailed Description (3 to 5 sentences, 100% source-locked, no opinions or unmentioned claims)
   - Category-Specific section (e.g. Schemes, S&T, Economy parameters)
   - Every single ₹ rupee amount, percentage, quota, proper noun, date, and policy mechanism MUST be strictly transcribed from the provided texts.
   - ABSOLUTELY ZERO speculation, editorial commentary, political controversy, or hallucinated facts.

════════════════════════════════════════════════════════════════════════════════════════════
YOUR TASK (FULL OUTPUT IN ONE GO):
════════════════════════════════════════════════════════════════════════════════════════════
Process ALL the supplied source texts below:
1. Examine all 14 official Press Information Bureau (PIB) releases (all are pre-filtered as high exam value).
2. Examine today's Indian Express newspaper (all 24 pages). Identify every article that possesses clear syllabus value for UPSC / SSC (discarding crimes, political rhetoric, local accidents, sports scores, and celebrity news).
3. Produce the COMPLETE, full-length, publication-ready DAKSH-style current affairs edition in Markdown.
4. Structure the output into clear thematic chapters:
   - Chapter 1: National Affairs & Governance
   - Chapter 2: Economy, Banking & Finance
   - Chapter 3: International Relations & Bilateral Engagements
   - Chapter 4: Science, Technology & Space
   - Chapter 5: Defence & National Security
   - Chapter 6: Environment, Biodiversity & Climate
   - Chapter 7: Government Schemes & Welfare Initiatives
   - Chapter 8: Reports, Indices & Data
   - ...and any other chapters as relevant.
5. Provide the complete text for EVERY entry without truncating, summarizing into tables, or saying "continue similarly". Generate the full exhaustive edition in one go.

════════════════════════════════════════════════════════════════════════════════════════════
INPUT SOURCE DATA 1: EXAM-ORIENTED PRESS INFORMATION BUREAU (PIB) RELEASES
════════════════════════════════════════════════════════════════════════════════════════════
Date: {TARGET_PIB_DATE}
Total Approved Releases: {len(pib_allowed)}

{pib_full_text}

════════════════════════════════════════════════════════════════════════════════════════════
INPUT SOURCE DATA 2: TODAY'S THE INDIAN EXPRESS NEWSPAPER (FULL TEXT, ALL 24 PAGES)
════════════════════════════════════════════════════════════════════════════════════════════
Edition Date: {TARGET_IE_DATE} (Kolkata Edition)

{ie_full_text}
"""
    stats = {
        "rules_len": len(rules_text),
        "ie_len": len(ie_full_text),
        "pib_len": len(pib_full_text),
        "total_chars": len(grand_prompt),
        "est_tokens": len(grand_prompt) // 4,
    }
    return grand_prompt, stats


def run_gemini_4_argon():
    grand_prompt, stats = assemble_grand_prompt()
    print("\n" + "=" * 70)
    print(f"GRAND PAYLOAD ASSEMBLED:")
    print(f"  Rules length : {stats['rules_len']:,} characters")
    print(f"  IE text (24p): {stats['ie_len']:,} characters")
    print(f"  PIB (14 docs): {stats['pib_len']:,} characters")
    print(f"  Total Prompt : {stats['total_chars']:,} characters (~{stats['est_tokens']:,} tokens)")
    print("=" * 70)

    endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model="gemini-4-argon", key=GEMINI_API_KEY)

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": grand_prompt}
                ]
            }
        ],
        "tools": [
            {"googleSearch": {}}
        ],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 32768,
        },
    }

    print("\n[SENDING TO GEMINI 4 ARGON]")
    print("  Model: models/gemini-4-argon")
    print("  Tools: Google Search enabled (restricted to static points & backgrounds)")
    print("  Max Output Tokens: 32,768")
    print("  HTTP Timeout: 900 seconds (15 minutes)...")
    print("  Please wait while Gemini 4 Argon reasons, searches, and generates the complete edition...\n")

    start_time = time.time()
    try:
        r = requests.post(endpoint, json=payload, timeout=900)
        elapsed = time.time() - start_time
        print(f"Response received in {elapsed:.1f} seconds! HTTP Status: {r.status_code}")

        if r.status_code != 200:
            print(f"[ERROR] API returned error: {r.status_code}")
            print(r.text[:1000])
            return

        res_json = r.json()
        candidates = res_json.get("candidates", [])
        if not candidates:
            print("[ERROR] No candidates in response!")
            print(res_json)
            return

        candidate = candidates[0]
        content = candidate.get("content", {})
        parts = content.get("parts", [])
        full_text = "".join(p.get("text", "") for p in parts)

        usage = res_json.get("usageMetadata", {})
        prompt_tokens = usage.get("promptTokenCount", 0)
        output_tokens = usage.get("candidatesTokenCount", 0)
        thoughts_tokens = usage.get("thoughtsTokenCount", 0)
        total_tokens = usage.get("totalTokenCount", 0)

        print("\n" + "=" * 70)
        print("TOKEN USAGE METRICS:")
        print(f"  Prompt / Input Tokens   : {prompt_tokens:,}")
        print(f"  Candidate / Output Tokens: {output_tokens:,}")
        if thoughts_tokens:
            print(f"  Thoughts / Reasoning Tokens: {thoughts_tokens:,}")
        print(f"  TOTAL TOKENS            : {total_tokens:,}")
        print(f"  Output Character Count  : {len(full_text):,} characters")
        print(f"  Generation Time Elapsed : {elapsed:.1f} seconds")
        print("=" * 70)

        # Save markdown output
        out_dir = OUTPUTS_DIR / TARGET_IE_DATE
        out_dir.mkdir(parents=True, exist_ok=True)
        out_md_path = out_dir / "grand_output_gemini_4_argon.md"
        out_md_path.write_text(full_text, encoding="utf-8")
        print(f"\n[SUCCESS] Wrote full grand output to: {out_md_path}")

        # Save metadata JSON
        meta_path = out_dir / "grand_output_gemini_4_argon_metadata.json"
        meta = {
            "model": "gemini-4-argon",
            "edition_date_ie": TARGET_IE_DATE,
            "edition_date_pib": TARGET_PIB_DATE,
            "elapsed_seconds": round(elapsed, 2),
            "usage": usage,
            "char_count": len(full_text),
            "output_file": str(out_md_path),
        }
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        print(f"[SUCCESS] Wrote metadata to: {meta_path}")

    except Exception as e:
        elapsed = time.time() - start_time
        print(f"[FATAL] Request failed after {elapsed:.1f} seconds: {e}")


if __name__ == "__main__":
    run_gemini_4_argon()
