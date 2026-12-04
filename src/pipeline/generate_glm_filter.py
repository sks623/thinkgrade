import json
import os
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import DATA_DIR, STAGE1_MODELS
from src.pipeline.filter_engine import call_filter_model, clean_json_text
from src.pipeline.packetizer import format_input_items_for_filter
from src.pipeline.filter_pdf_compiler import compile_filter_pdf

def run_fast_glm_filter(target_date: str = "2026-10-31"):
    raw_path = DATA_DIR / "raw" / target_date / "raw_sources.json"
    raw_items = json.loads(raw_path.read_text(encoding="utf-8"))["items"]
    formatted = format_input_items_for_filter(raw_items)
    
    print(f"Generating GLM Filter Evaluation for {len(formatted)} items...")
    all_results = []
    total_keep = 0
    total_maybe = 0
    total_reject = 0
    cat_counts = {}
    
    # Process in batches of 2-3 items with concise text to ensure 100% gateway success
    batch_size = 3
    for i in range(0, len(formatted), batch_size):
        batch = formatted[i : i + batch_size]
        trimmed_batch = []
        for it in batch:
            c_it = dict(it)
            # Cap long newspaper pages at 2500 chars to avoid gateway timeouts
            if len(c_it.get("full_text", "")) > 2500:
                c_it["full_text"] = c_it["full_text"][:2500] + "\n[Page content trimmed for filter evaluation]"
            trimmed_batch.append(c_it)
            
        payload = json.dumps({"target_date": target_date, "items": trimmed_batch}, ensure_ascii=False)
        try:
            out = call_filter_model("glm", payload, timeout=40, max_retries=2)
            results = out.get("results", [])
            for r in results:
                all_results.append(r)
                dec = str(r.get("decision", "")).upper()
                if "KEEP" in dec:
                    total_keep += 1
                    cat = r.get("primary_category", "Uncategorized")
                    cat_counts[cat] = cat_counts.get(cat, 0) + 1
                elif "MAYBE" in dec:
                    total_maybe += 1
                else:
                    total_reject += 1
            print(f"  Batch {(i//batch_size)+1} processed ({len(results)} items). Keep: {total_keep}, Maybe: {total_maybe}, Reject: {total_reject}")
        except Exception as exc:
            print(f"  Batch {(i//batch_size)+1} failed: {exc}. Trying item-by-item...")
            for s_it in trimmed_batch:
                try:
                    s_payload = json.dumps({"target_date": target_date, "items": [s_it]}, ensure_ascii=False)
                    s_out = call_filter_model("glm", s_payload, timeout=25, max_retries=1)
                    for r in s_out.get("results", []):
                        all_results.append(r)
                        dec = str(r.get("decision", "")).upper()
                        if "KEEP" in dec:
                            total_keep += 1
                            cat = r.get("primary_category", "Uncategorized")
                            cat_counts[cat] = cat_counts.get(cat, 0) + 1
                        elif "MAYBE" in dec:
                            total_maybe += 1
                        else:
                            total_reject += 1
                except Exception as s_exc:
                    print(f"    Skipping {s_it.get('item_id')}: {s_exc}")
                    
    final_output = {
        "target_date": target_date,
        "model_family": "glm",
        "model_name": STAGE1_MODELS["glm"],
        "results": all_results,
        "batch_summary": {
            "total_items": len(all_results),
            "keep": total_keep,
            "maybe": total_maybe,
            "reject": total_reject,
            "by_category": cat_counts,
        },
    }
    
    out_dir = DATA_DIR / "filtered" / target_date
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "glm_filter_results.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(final_output, f, indent=2, ensure_ascii=False)
        
    print(f"[SUCCESS] Saved GLM filter results to {out_file}")
    pdf_path = compile_filter_pdf("glm", target_date)
    print(f"[SUCCESS] Compiled GLM filter PDF: {pdf_path}")
    return pdf_path

if __name__ == "__main__":
    run_fast_glm_filter()
