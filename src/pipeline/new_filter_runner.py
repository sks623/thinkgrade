from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import pandas as pd
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import (
    DATA_DIR,
    DEEPSEEK_API_KEY,
    DEEPSEEK_ENDPOINT,
    GEMINI_API_KEY,
    GEMINI_ENDPOINT_TEMPLATE,
    OUTPUTS_DIR,
    STAGE1_MODELS,
    STAGE2_MODELS,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
)

SPEC_FILE = ROOT_DIR / "new filtering.md"


def get_prompts() -> tuple[str, str]:
    """Read IE and PIB filter prompts from new filtering.md."""
    text = SPEC_FILE.read_text(encoding="utf-8")
    
    # Extract IE prompt (lines 5 to 180)
    pib_marker = "From, that will listen to the PIB is."
    ie_part = text[text.find("<role>"):text.find(pib_marker)].strip()
    ie_part = ie_part.replace("{{TARGET_DATE}}", "2026-10-31")
    
    # Extract PIB prompt (lines 182 to 348)
    tail_marker = "But for testing, currently, the filtering will be sent"
    pib_part = text[text.find("<role>", text.find(pib_marker)):text.find(tail_marker)].strip()
    pib_part = pib_part.replace("{{TARGET_DATE}}", "2026-10-30")
    
    return ie_part, pib_part


IE_SYSTEM_PROMPT, PIB_SYSTEM_PROMPT = get_prompts()


def clean_json_str(raw: str) -> str:
    cleaned = raw.strip()
    if "```json" in cleaned:
        match = re.search(r"```json\s*(.*?)\s*```", cleaned, re.DOTALL)
        if match:
            return match.group(1).strip()
    elif "```" in cleaned:
        match = re.search(r"```\s*(.*?)\s*```", cleaned, re.DOTALL)
        if match:
            return match.group(1).strip()

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1].strip()

    return cleaned


def parse_json_resilient(raw_text: str) -> dict[str, Any]:
    """Parse JSON with auto-repair for common LLM syntax irregularities."""
    cleaned = clean_json_str(raw_text)
    try:
        return json.loads(cleaned)
    except Exception:
        # Remove trailing commas before } or ]
        fixed = re.sub(r",\s*([}\]])", r"\1", cleaned)
        return json.loads(fixed)


def call_ai_json(model_family: str, system_prompt: str, user_payload: str, timeout: int = 60, retries: int = 3) -> dict[str, Any]:
    """Uniform JSON caller for DeepSeek, Gemini, and GLM with retries."""
    for attempt in range(1, retries + 1):
        try:
            if model_family == "deepseek":
                headers = {"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"}
                body = {
                    "model": STAGE1_MODELS["deepseek"],
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_payload},
                    ],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.1,
                }
                r = requests.post(DEEPSEEK_ENDPOINT, headers=headers, json=body, timeout=timeout)
                r.raise_for_status()
                content = r.json()["choices"][0]["message"]["content"]
                return parse_json_resilient(content)

            elif model_family == "gemini":
                endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model=STAGE2_MODELS["gemini"], key=GEMINI_API_KEY)
                headers = {"Content-Type": "application/json"}
                body = {
                    "contents": [{"parts": [{"text": f"{system_prompt}\n\nINPUT DATA:\n{user_payload}"}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.1,
                    },
                }
                r = requests.post(endpoint, headers=headers, json=body, timeout=timeout)
                r.raise_for_status()
                parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                content = "".join(p.get("text", "") for p in parts)
                return parse_json_resilient(content)

            elif model_family == "glm":
                headers = {"Authorization": f"Bearer {ZAI_API_KEY}", "Content-Type": "application/json"}
                body = {
                    "model": STAGE1_MODELS["glm"],
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_payload},
                    ],
                    "thinking": {"type": "enabled"},
                    "reasoning_effort": "low",
                    "temperature": 0.1,
                }
                r = requests.post(ZAI_ENDPOINT, headers=headers, json=body, timeout=timeout)
                r.raise_for_status()
                content = r.json()["choices"][0]["message"]["content"]
                return parse_json_resilient(content)

            else:
                raise ValueError(f"Unknown model: {model_family}")

        except Exception as e:
            if attempt == retries:
                raise e
            time.sleep(2 * attempt)



def filter_indian_express_for_model(model_family: str) -> list[dict[str, Any]]:
    """Filter Indian Express 2026-10-31 page-by-page."""
    ep_dir = ROOT_DIR / "downloads" / "2026-10-31" / "indian_express" / "extracted_pages"
    page_files = sorted(ep_dir.glob("page_*.txt"))
    all_articles: list[dict[str, Any]] = []

    print(f"\n[{model_family.upper()}] Filtering {len(page_files)} Indian Express pages...")
    for idx, pf in enumerate(page_files, 1):
        text = pf.read_text(encoding="utf-8").strip()
        # Skip empty or tiny ad pages (< 250 chars)
        if len(text) < 250:
            print(f"  Page {pf.name}: Skipped (short advertisement / photo page)")
            continue

        match = re.search(r"page_(\d+)", pf.name)
        p_no = str(int(match.group(1))) if match else str(idx)
        user_input = f"publication_date: 2026-10-31\n[PAGE NUMBER: {p_no}]\n{text}"
        
        # For GLM, cap page text at 6000 chars to avoid gateway timeouts
        if model_family == "glm" and len(user_input) > 6000:
            user_input = user_input[:6000]

        try:
            res = call_ai_json(model_family, IE_SYSTEM_PROMPT, user_input, timeout=45)
            arts = res.get("articles", [])
            for a in arts:
                a["source"] = "Indian Express"
                if not a.get("page_no"):
                    a["page_no"] = p_no
                all_articles.append(a)
            print(f"  Page {idx:02d}: Extracted {len(arts)} article(s).")
        except Exception as e:
            print(f"  Page {idx:02d}: [WARN] Call failed ({e}). Retrying with trimmed excerpt...")
            try:
                res = call_ai_json(model_family, IE_SYSTEM_PROMPT, user_input[:3500], timeout=35)
                arts = res.get("articles", [])
                for a in arts:
                    a["source"] = "Indian Express"
                    if not a.get("page_no"):
                        a["page_no"] = p_no
                    all_articles.append(a)
                print(f"  Page {idx:02d}: Extracted {len(arts)} article(s) on retry.")
            except Exception as e2:
                print(f"  Page {idx:02d}: [ERROR] Skipped due to: {e2}")

    return all_articles


def filter_pib_for_model(model_family: str) -> list[dict[str, Any]]:
    """Filter PIB 2026-10-30 releases in batches of 10 documents."""
    pib_dir = ROOT_DIR / "downloads" / "2026-10-30" / "pib_national"
    pib_files = sorted(pib_dir.glob("*.json"))
    pib_docs: list[dict[str, Any]] = []
    for pf in pib_files:
        try:
            d = json.loads(pf.read_text(encoding="utf-8"))
            pib_docs.append(d)
        except Exception:
            pass

    all_docs_res: list[dict[str, Any]] = []
    batch_size = 10
    print(f"\n[{model_family.upper()}] Filtering {len(pib_docs)} PIB releases in batches of {batch_size}...")

    for i in range(0, len(pib_docs), batch_size):
        batch = pib_docs[i : i + batch_size]
        batch_num = (i // batch_size) + 1
        
        # Prepare batch payload
        doc_payload = []
        for d in batch:
            doc_payload.append({
                "document_id": str(d.get("document_id") or d.get("item_id")),
                "publication_date": "2026-10-30",
                "ministry": d.get("section") or "Government of India",
                "headline": d.get("headline") or "Untitled",
                "full_text": d.get("full_text", "")[:2000],  # Concise body for fast filter scoring
            })

        user_input = json.dumps({"target_date": "2026-10-30", "documents": doc_payload}, ensure_ascii=False)
        try:
            res = call_ai_json(model_family, PIB_SYSTEM_PROMPT, user_input, timeout=45)
            docs = res.get("documents", [])
            for doc in docs:
                doc["source"] = "PIB"
                all_docs_res.append(doc)
            print(f"  Batch {batch_num}: Evaluated {len(docs)} document(s).")
        except Exception as e:
            print(f"  Batch {batch_num}: [WARN] Batch call failed ({e}). Retrying item-by-item...")
            for doc_single in doc_payload:
                try:
                    s_input = json.dumps({"target_date": "2026-10-30", "documents": [doc_single]}, ensure_ascii=False)
                    s_res = call_ai_json(model_family, PIB_SYSTEM_PROMPT, s_input, timeout=25)
                    for doc in s_res.get("documents", []):
                        doc["source"] = "PIB"
                        all_docs_res.append(doc)
                except Exception as s_e:
                    print(f"    Skipping PIB doc {doc_single.get('document_id')}: {s_e}")

    return all_docs_res


def run_all_filtering_and_build_excel(models: list[str] = ["deepseek", "gemini", "glm"], force_refresh: bool = False) -> tuple[Path, Path]:
    """Execute new filtering across models and compile Excel/CSV comparison."""
    model_outputs: dict[str, list[dict[str, Any]]] = {}

    out_json_dir = DATA_DIR / "new_filtered" / "2026-10-31"
    out_json_dir.mkdir(parents=True, exist_ok=True)

    for m in models:
        m_file = out_json_dir / f"{m}_filtered.json"
        if m_file.exists() and not force_refresh:
            print(f"[INFO] Using existing filter cache for {m}: {m_file}")
            model_outputs[m] = json.loads(m_file.read_text(encoding="utf-8"))
        else:
            ie_items = filter_indian_express_for_model(m)
            pib_items = filter_pib_for_model(m)
            combined = ie_items + pib_items
            model_outputs[m] = combined
            m_file.write_text(json.dumps(combined, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"[SUCCESS] Saved {len(combined)} filtered items for {m} to {m_file}")

    # Build master aligned comparison table
    print(f"\n[INFO] Aligning articles across models {models} for comparison Excel...")
    
    def get_match_key(source: str, loc: str, hl: str, current_keys: dict[str, dict[str, Any]]) -> str:
        if source == "PIB":
            # For PIB, match strictly by document_id
            return f"PIB_{loc}"
        
        # For Indian Express, match by page and headline similarity
        norm_curr = re.sub(r"[^a-zA-Z0-9\s]", "", hl).lower()
        curr_words = set(norm_curr.split())
        
        for k, v in current_keys.items():
            if v["source"] == "Indian Express" and str(v["location"]) == str(loc):
                norm_ex = re.sub(r"[^a-zA-Z0-9\s]", "", v["headline"]).lower()
                ex_words = set(norm_ex.split())
                if curr_words and ex_words:
                    intersection = len(curr_words & ex_words)
                    union = len(curr_words | ex_words)
                    sim = intersection / union if union > 0 else 0
                    if sim >= 0.45 or norm_curr in norm_ex or norm_ex in norm_curr:
                        return k
        
        # New key if no match found
        slug = re.sub(r"[^a-zA-Z0-9]", "", hl).lower()[:40]
        return f"IE_{loc}_{slug}"

    master_articles: dict[str, dict[str, Any]] = {}

    for m in models:
        for it in model_outputs[m]:
            src = it.get("source", "Indian Express")
            loc = str(it.get("page_no") or it.get("document_id") or "1")
            hl = str(it.get("headline", "Untitled")).strip()
            
            key = get_match_key(src, loc, hl, master_articles)

            if key not in master_articles:
                entry = {
                    "source": src,
                    "location": loc,
                    "headline": hl,
                }
                for mod in models:
                    entry[f"{mod}_decision"] = "-"
                    entry[f"{mod}_score"] = "-"
                    entry[f"{mod}_category"] = "-"
                master_articles[key] = entry

            dec = str(it.get("decision", "REJECTED")).upper()
            score = it.get("score", 0)
            cat = it.get("category", "Other")

            master_articles[key][f"{m}_decision"] = dec
            master_articles[key][f"{m}_score"] = score
            master_articles[key][f"{m}_category"] = cat

    # Compute consensus
    rows = []
    for art in master_articles.values():
        allowed_count = sum(1 for m in models if "ALLOW" in str(art.get(f"{m}_decision", "")).upper())
        if allowed_count == len(models):
            consensus = f"{allowed_count}/{len(models)} ALLOWED (Both Agreed)"
        elif allowed_count > 0:
            consensus = f"{allowed_count}/{len(models)} ALLOWED (Split)"
        else:
            consensus = f"0/{len(models)} ALLOWED (Both Rejected)"
        art["consensus"] = consensus
        art["allowed_count"] = allowed_count
        rows.append(art)

    # Sort: Source, then location, then consensus
    def sort_key(x):
        loc_val = int(x["location"]) if str(x["location"]).isdigit() else 9999
        return (x["source"], loc_val, -x["allowed_count"])

    rows.sort(key=sort_key)

    # Prepare DataFrame
    df = pd.DataFrame(rows)
    rename_dict = {
        "source": "Source",
        "location": "Page / Doc ID",
        "headline": "Headline",
        "consensus": "AI Consensus",
    }
    for m in models:
        name = "DeepSeek" if m == "deepseek" else ("Gemini" if m == "gemini" else "GLM")
        rename_dict[f"{m}_decision"] = f"{name} Decision"
        rename_dict[f"{m}_score"] = f"{name} Score"
        rename_dict[f"{m}_category"] = f"{name} Category"
    
    df.rename(columns=rename_dict, inplace=True)
    
    cols = ["Source", "Page / Doc ID", "Headline"]
    for m in models:
        name = "DeepSeek" if m == "deepseek" else ("Gemini" if m == "gemini" else "GLM")
        cols.extend([f"{name} Decision", f"{name} Score", f"{name} Category"])
    cols.append("AI Consensus")
    df = df[cols]

    # Save CSV
    out_dir = OUTPUTS_DIR / "2026-10-31"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "article_filtering_comparison_all_3_ai.csv"
    csv_path2 = out_dir / "article_filtering_comparison_deepseek_gemini.csv"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    df.to_csv(csv_path2, index=False, encoding="utf-8-sig")
    print(f"[SUCCESS] CSV comparison saved: {csv_path}")

    # Build Styled Excel File
    excel_path = out_dir / "article_filtering_comparison_all_3_ai.xlsx"
    excel_path2 = out_dir / "article_filtering_comparison_deepseek_gemini.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "AI Filtering Comparison"

    # Styling definitions
    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_bold = Font(name="Calibri", size=10, bold=True)
    font_regular = Font(name="Calibri", size=10)
    
    fill_header = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_allowed = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")  # Light green
    fill_rejected = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid") # Light gray
    fill_high_consensus = PatternFill(start_color="86EFAC", end_color="86EFAC", fill_type="solid") # Vibrant green
    fill_med_consensus = PatternFill(start_color="FEF08A", end_color="FEF08A", fill_type="solid") # Yellow

    border_thin = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    # Title block
    end_col_letter = openpyxl.utils.get_column_letter(len(cols))
    ws.merge_cells(f"A1:{end_col_letter}1")
    cell_t = ws["A1"]
    cell_t.value = "THINKGRADE DAILY CURRENT AFFAIRS — STAGE 1 ARTICLE FILTERING COMPARISON"
    cell_t.font = Font(name="Calibri", size=14, bold=True, color="1E3A8A")
    cell_t.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells(f"A2:{end_col_letter}2")
    cell_sub = ws["A2"]
    cell_sub.value = "Target Date: 2026-10-31 | Indian Express (31-10-2026) & National PIB (30-10-2026) | Models: DeepSeek-V4.1-Flash vs Gemini-3.8-Flash"
    cell_sub.font = Font(name="Calibri", size=10, italic=True, color="475569")
    cell_sub.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20

    # Headers
    headers = list(df.columns)
    ws.append(headers)
    header_row_idx = 3
    ws.row_dimensions[header_row_idx].height = 24

    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row_idx, column=col_idx)
        cell.fill = fill_header
        cell.font = font_header
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border_thin

    # Data Rows
    consensus_col_idx = len(cols)
    decision_col_indices = [idx + 1 for idx, c in enumerate(cols) if "Decision" in c]
    score_col_indices = [idx + 1 for idx, c in enumerate(cols) if "Score" in c]

    for row_idx, r_data in enumerate(df.values.tolist(), start=4):
        ws.append(r_data)
        ws.row_dimensions[row_idx].height = 20
        for col_idx in range(1, len(r_data) + 1):
            c = ws.cell(row=row_idx, column=col_idx)
            c.font = font_regular
            c.border = border_thin
            val_str = str(c.value or "")

            # Alignments
            if col_idx in [1, 2] + decision_col_indices + score_col_indices + [consensus_col_idx]:
                c.alignment = Alignment(horizontal="center", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")

            # Decision coloring
            if val_str == "ALLOWED":
                c.fill = fill_allowed
                c.font = Font(name="Calibri", size=10, bold=True, color="15803D")
            elif val_str == "REJECTED":
                c.fill = fill_rejected
                c.font = Font(name="Calibri", size=10, color="64748B")

            # Consensus coloring
            if col_idx == consensus_col_idx:
                if f"{len(models)}/{len(models)}" in val_str:
                    c.fill = fill_high_consensus
                    c.font = font_bold
                elif "Split" in val_str or "/2" in val_str:
                    c.fill = fill_med_consensus
                    c.font = font_bold

    # Column Widths
    for col_idx, col_name in enumerate(cols, 1):
        letter = openpyxl.utils.get_column_letter(col_idx)
        if "Headline" in col_name:
            ws.column_dimensions[letter].width = 50
        elif "Category" in col_name:
            ws.column_dimensions[letter].width = 24
        elif "Consensus" in col_name:
            ws.column_dimensions[letter].width = 24
        elif "Decision" in col_name:
            ws.column_dimensions[letter].width = 18
        elif "Score" in col_name:
            ws.column_dimensions[letter].width = 14
        elif "Page" in col_name or "Doc" in col_name:
            ws.column_dimensions[letter].width = 15
        else:
            ws.column_dimensions[letter].width = 16

    # Freeze panes below headers
    ws.freeze_panes = "A4"
    ws.auto_filter.ref = f"A3:{end_col_letter}{len(df) + 3}"

    wb.save(excel_path)
    wb.save(excel_path2)
    print(f"[SUCCESS] Formatted Excel comparison saved: {excel_path} ({excel_path.stat().st_size / 1024:.1f} KB)")
    return excel_path, csv_path
    print(f"[SUCCESS] Formatted Excel comparison saved: {excel_path} ({excel_path.stat().st_size / 1024:.1f} KB)")
    return excel_path, csv_path


if __name__ == "__main__":
    run_all_filtering_and_build_excel()
