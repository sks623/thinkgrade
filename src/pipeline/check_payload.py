import json
import re
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import DATA_DIR

def prepare_payload():
    # 1. Indian Express pages (2026-11-01)
    ep_dir = ROOT_DIR / "downloads" / "2026-11-01" / "indian_express" / "extracted_pages"
    ie_pages = sorted(ep_dir.glob("page_*.txt"))
    ie_text_parts = []
    for pf in ie_pages:
        p_num = re.search(r"page_(\d+)", pf.name).group(1)
        txt = pf.read_text(encoding="utf-8").strip()
        ie_text_parts.append(f"--- PAGE {int(p_num)} ---\n{txt}")
    ie_full_text = "\n\n".join(ie_text_parts)

    # 2. 14 Exam-oriented PIB releases (2026-10-31)
    ds_json_path = DATA_DIR / "new_filtered" / "2026-11-01" / "deepseek_filtered.json"
    ds_items = json.load(open(ds_json_path, encoding="utf-8"))
    pib_allowed = [x for x in ds_items if x.get("source") == "PIB" and x.get("decision") == "ALLOWED"]
    
    pib_dir = ROOT_DIR / "downloads" / "2026-10-31" / "pib_national"
    pib_docs_parts = []
    for p in pib_allowed:
        doc_id = str(p.get("document_id", ""))
        matches = list(pib_dir.glob(f"*{doc_id}*.json"))
        if matches:
            raw_d = json.loads(matches[0].read_text(encoding="utf-8"))
            ministry = raw_d.get("section") or p.get("category") or "Government of India"
            headline = raw_d.get("headline") or raw_d.get("title") or p.get("headline", "")
            body = raw_d.get("full_text") or raw_d.get("raw_text") or ""
            pib_docs_parts.append(f"[PIB PRID {doc_id} | Ministry: {ministry}]\nTITLE: {headline}\nTEXT:\n{body}\n")
    pib_full_text = "\n\n".join(pib_docs_parts)

    # 3. Prompt rules
    rules_path = ROOT_DIR / "strict prompt rules .md"
    rules_text = rules_path.read_text(encoding="utf-8")

    print(f"IE Text: {len(ie_full_text):,} chars")
    print(f"PIB Text (14 docs): {len(pib_full_text):,} chars")
    print(f"Rules Text: {len(rules_text):,} chars")
    total_chars = len(ie_full_text) + len(pib_full_text) + len(rules_text)
    print(f"Total payload size: {total_chars:,} chars (~{total_chars//4:,} tokens)")

if __name__ == "__main__":
    prepare_payload()
