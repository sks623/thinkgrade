import json
import re
import sys
from pathlib import Path
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import requests
from src.pipeline.config import ZAI_API_KEY, ZAI_ENDPOINT, STAGE1_MODELS
from src.pipeline.new_filter_runner import parse_json_resilient
import pandas as pd
TARGET_IE_DATE = "2026-11-01"

# Load extraction prompt
from src.pipeline.daily_pipeline_2026_11_01 import EXTRACTION_SYSTEM_PROMPT

def call_glm_extraction(prompt_text: str, timeout: int = 180):
    headers = {"Authorization": f"Bearer {ZAI_API_KEY}", "Content-Type": "application/json"}
    body = {
        "model": STAGE1_MODELS["glm"],
        "messages": [
            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "high",
        "temperature": 0.0,
    }
    r = requests.post(ZAI_ENDPOINT, headers=headers, json=body, timeout=timeout)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return parse_json_resilient(content)

def run():
    # 1. Load current extracted articles
    ext_path = ROOT_DIR / "data" / "extracted_articles" / TARGET_IE_DATE / "extracted_articles_glm.json"
    with open(ext_path, encoding="utf-8") as f:
        existing_articles = json.load(f)

    existing_headlines = [a.get("headline", "").lower().strip() for a in existing_articles if a.get("source") == "Indian Express"]

    # 2. Load DeepSeek allowed
    df = pd.read_csv(ROOT_DIR / "outputs" / TARGET_IE_DATE / "filtering_results_deepseek.csv")
    ie_allowed = df[(df["Source"] == "Indian Express") & (df["DeepSeek Decision"] == "ALLOWED")]

    missing_targets = []
    for _, row in ie_allowed.iterrows():
        h = str(row["Headline"]).strip()
        hl = h.lower()
        if not any(hl[:25] in eh or eh[:25] in hl for eh in existing_headlines):
            p_str = str(row["Page / Doc ID"]).strip()
            p_val = int(p_str) if p_str.isdigit() else 1
            missing_targets.append({
                "article_id": row["Article ID"],
                "printed_page": p_val,
                "headline": h,
                "category": row["Category"],
            })

    print(f"Total missing IE targets to extract: {len(missing_targets)}")
    if not missing_targets:
        print("All targets already extracted!")
        return

    # Group missing targets by page clusters: [4,5,6], [13,15], [16,17]
    clusters = [
        {"name": "missing_p04-p06", "pages": [4, 5, 6]},
        {"name": "missing_p13-p15", "pages": [13, 15]},
        {"name": "missing_p16-p17", "pages": [16, 17]},
    ]

    ep_dir = ROOT_DIR / "downloads" / TARGET_IE_DATE / "indian_express" / "extracted_pages"

    newly_extracted = []
    for c in clusters:
        cluster_pages = c["pages"]
        cluster_targets = [t for t in missing_targets if t["printed_page"] in cluster_pages]
        if not cluster_targets:
            continue

        print(f"\nProcessing cluster {c['name']} (Pages {cluster_pages}) with {len(cluster_targets)} target(s)...")
        page_texts = []
        for p in cluster_pages:
            pf = ep_dir / f"page_{p:02d}.txt"
            if pf.exists():
                page_texts.append(f"--- PAGE {p} ---\n{pf.read_text(encoding='utf-8')}")
        combined_text = "\n\n".join(page_texts)

        prompt_input = f"""INPUT FOR THIS BATCH:
- Batch ID: {c['name']}
- Pages supplied: {cluster_pages}
- Expected edition date: {TARGET_IE_DATE}
- TARGET ARTICLES:
{json.dumps(cluster_targets, indent=2)}

- OPEN CONTINUATIONS:
[]

NEWSPAPER PAGE TEXT:
{combined_text}
"""
        try:
            print("  Calling GLM-5.3-Flash with timeout=180s...")
            res = call_glm_extraction(prompt_input, timeout=180)
            arts = res.get("articles", [])
            print(f"  -> Successfully extracted {len(arts)} article(s)!")
            for a in arts:
                a["source"] = "Indian Express"
                newly_extracted.append(a)
        except Exception as e:
            print(f"  [ERROR] Cluster failed: {e}")
            # Individual fallback per article
            print("  Attempting per-article targeted extraction fallback...")
            for t in cluster_targets:
                pf = ep_dir / f"page_{t['printed_page']:02d}.txt"
                single_prompt = f"""INPUT FOR THIS BATCH:
- Batch ID: single_p{t['printed_page']}
- Pages supplied: [{t['printed_page']}]
- Expected edition date: {TARGET_IE_DATE}
- TARGET ARTICLES:
{json.dumps([t], indent=2)}

- OPEN CONTINUATIONS:
[]

NEWSPAPER PAGE TEXT:
--- PAGE {t['printed_page']} ---
{pf.read_text(encoding='utf-8')}
"""
                try:
                    res_single = call_glm_extraction(single_prompt, timeout=120)
                    for a in res_single.get("articles", []):
                        a["source"] = "Indian Express"
                        newly_extracted.append(a)
                    print(f"    -> Extracted: {t['headline'][:50]}")
                except Exception as se:
                    print(f"    [WARN] Single failed for {t['headline'][:30]}: {se}")

    if newly_extracted:
        print(f"\nMerging {len(newly_extracted)} newly extracted articles with {len(existing_articles)} existing...")
        # Insert Indian Express articles before PIB
        all_combined = []
        ie_existing = [a for a in existing_articles if a.get("source") == "Indian Express"]
        pib_existing = [a for a in existing_articles if a.get("source") != "Indian Express"]
        
        all_combined.extend(ie_existing)
        all_combined.extend(newly_extracted)
        all_combined.extend(pib_existing)

        with open(ext_path, "w", encoding="utf-8") as f:
            json.dump(all_combined, f, indent=2, ensure_ascii=False)
        print(f"[SUCCESS] Updated extracted articles JSON: {len(all_combined)} total items.")

        # Re-generate verification PDF
        from src.pipeline.daily_pipeline_2026_11_01 import generate_verification_pdf
        pdf_path = ROOT_DIR / "outputs" / TARGET_IE_DATE / "extracted_articles_glm.pdf"
        generate_verification_pdf(all_combined, pdf_path)
        print(f"[SUCCESS] Updated verification PDF: {pdf_path}")

if __name__ == "__main__":
    run()
