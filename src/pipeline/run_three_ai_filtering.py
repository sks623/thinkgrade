from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import (
    DATA_DIR,
    GEMINI_API_KEY,
    GEMINI_ENDPOINT_TEMPLATE,
    OUTPUTS_DIR,
    STAGE1_MODELS,
    STAGE2_MODELS,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
)
from src.pipeline.new_filter_runner import parse_json_resilient, get_prompts

TARGET_IE_DATE = "2026-11-01"
TARGET_PIB_DATE = "2026-10-31"

IE_FILTER_PROMPT, PIB_FILTER_PROMPT = get_prompts()
IE_FILTER_PROMPT = IE_FILTER_PROMPT.replace("2026-10-31", TARGET_IE_DATE)
PIB_FILTER_PROMPT = PIB_FILTER_PROMPT.replace("2026-10-31", TARGET_PIB_DATE)


def call_gemini(system_prompt: str, user_payload: str, timeout: int = 90) -> dict[str, Any]:
    endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model="gemini-3.8-flash", key=GEMINI_API_KEY)
    body = {
        "contents": [{"parts": [{"text": f"{system_prompt}\n\nINPUT DATA:\n{user_payload}"}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }
    r = requests.post(endpoint, json=body, timeout=timeout)
    r.raise_for_status()
    parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
    content = "".join(p.get("text", "") for p in parts)
    return parse_json_resilient(content)


def call_glm(system_prompt: str, user_payload: str, timeout: int = 120) -> dict[str, Any]:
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


def filter_ie_batches(model_name: str) -> list[dict[str, Any]]:
    ep_dir = ROOT_DIR / "downloads" / TARGET_IE_DATE / "indian_express" / "extracted_pages"
    all_pages = sorted(ep_dir.glob("page_*.txt"))
    results: list[dict[str, Any]] = []

    print(f"\n[{model_name.upper()}] Starting 3-page batch filtering for Indian Express ({len(all_pages)} pages)...")

    for i in range(0, len(all_pages), 3):
        batch_files = all_pages[i : i + 3]
        p_nums = [int(re.search(r"page_(\d+)", f.name).group(1)) for f in batch_files]
        batch_id = f"batch_{(i//3)+1:02d}_p{p_nums[0]:02d}-p{p_nums[-1]:02d}"

        # Combine text for 3 pages
        page_chunks = []
        for pf in batch_files:
            match = re.search(r"page_(\d+)", pf.name)
            p_val = match.group(1) if match else "1"
            txt = pf.read_text(encoding="utf-8").strip()
            if len(txt) >= 200:
                page_chunks.append(f"=== PAGE {int(p_val)} ===\n{txt}")

        if not page_chunks:
            print(f"  {batch_id} (Pages {p_nums}): Skipped (all empty/ad pages)")
            continue

        payload = f"publication_date: {TARGET_IE_DATE}\n\n" + "\n\n".join(page_chunks)
        print(f"  {batch_id} (Pages {p_nums}): Sending to {model_name}...")

        try:
            if model_name == "gemini":
                res = call_gemini(IE_FILTER_PROMPT, payload)
            else:
                res = call_glm(IE_FILTER_PROMPT, payload)

            arts = res.get("articles", [])
            for a in arts:
                a["source"] = "Indian Express"
                if not a.get("batch_id"):
                    a["batch_id"] = batch_id
                results.append(a)
            print(f"  -> Extracted & scored {len(arts)} article(s).")
        except Exception as e:
            print(f"  [ERROR] {batch_id} failed: {e}. Retrying with excerpt...")
            try:
                time.sleep(2)
                if model_name == "gemini":
                    res = call_gemini(IE_FILTER_PROMPT, payload[:35000])
                else:
                    res = call_glm(IE_FILTER_PROMPT, payload[:30000])
                arts = res.get("articles", [])
                for a in arts:
                    a["source"] = "Indian Express"
                    a["batch_id"] = batch_id
                    results.append(a)
                print(f"  -> Extracted {len(arts)} article(s) on retry.")
            except Exception as e2:
                print(f"  [FATAL] {batch_id} failed on retry: {e2}")

        time.sleep(1)

    return results


def filter_pib_batches(model_name: str) -> list[dict[str, Any]]:
    pib_dir = ROOT_DIR / "downloads" / TARGET_PIB_DATE / "pib_national"
    pib_files = sorted(pib_dir.glob("*.json"))
    results: list[dict[str, Any]] = []

    print(f"\n[{model_name.upper()}] Starting PIB filtering ({len(pib_files)} releases)...")

    pib_docs = []
    for pf in pib_files:
        try:
            d = json.loads(pf.read_text(encoding="utf-8"))
            pib_docs.append(d)
        except Exception:
            pass

    batch_size = 10
    for i in range(0, len(pib_docs), batch_size):
        batch = pib_docs[i : i + batch_size]
        batch_num = (i // batch_size) + 1
        doc_payload = []
        for d in batch:
            doc_id = str(d.get("document_id") or d.get("source_id") or "")
            doc_payload.append({
                "document_id": doc_id,
                "publication_date": TARGET_PIB_DATE,
                "ministry": d.get("section") or "Government of India",
                "headline": d.get("headline") or d.get("title") or "Untitled",
                "full_text": (d.get("full_text") or d.get("raw_text") or "")[:2000],
            })

        user_input = json.dumps({"target_date": TARGET_PIB_DATE, "documents": doc_payload}, ensure_ascii=False)
        print(f"  PIB Batch {batch_num} ({len(doc_payload)} docs): Sending to {model_name}...")

        try:
            if model_name == "gemini":
                res = call_gemini(PIB_FILTER_PROMPT, user_input)
            else:
                res = call_glm(PIB_FILTER_PROMPT, user_input)

            docs = res.get("documents", [])
            for doc in docs:
                doc["source"] = "PIB"
                results.append(doc)
            print(f"  -> Evaluated {len(docs)} release(s).")
        except Exception as e:
            print(f"  [ERROR] PIB Batch {batch_num} failed: {e}")

        time.sleep(1)

    return results


def strip_all(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "", str(s).lower())


def build_three_ai_comparison(
    deepseek_items: list[dict[str, Any]],
    gemini_ie: list[dict[str, Any]],
    gemini_pib: list[dict[str, Any]],
    glm_ie: list[dict[str, Any]],
    glm_pib: list[dict[str, Any]],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    # 1. Align Indian Express
    ds_ie = [x for x in deepseek_items if x.get("source") == "Indian Express"]
    
    # Index Gemini and GLM with space-insensitive stripped headlines
    gem_ie_indexed = {strip_all(g.get("headline", "")): g for g in gemini_ie}
    glm_ie_indexed = {strip_all(gl.get("headline", "")): gl for gl in glm_ie}

    ie_rows = []
    for d in ds_ie:
        hl = d.get("headline", "").strip()
        dh_clean = strip_all(hl)
        p_no = str(d.get("page_no") or "").strip()

        # Find best match in Gemini
        g_match = None
        if dh_clean in gem_ie_indexed:
            g_match = gem_ie_indexed[dh_clean]
        else:
            for k, val in gem_ie_indexed.items():
                if len(dh_clean) >= 12 and (dh_clean[:12] in k or k[:12] in dh_clean):
                    g_match = val
                    break

        # Find best match in GLM
        glm_match = None
        if dh_clean in glm_ie_indexed:
            glm_match = glm_ie_indexed[dh_clean]
        else:
            for k, val in glm_ie_indexed.items():
                if len(dh_clean) >= 12 and (dh_clean[:12] in k or k[:12] in dh_clean):
                    glm_match = val
                    break

        d_dec = d.get("decision", "REJECTED").upper()
        d_score = int(d.get("score", 0))

        g_dec = (g_match.get("decision") or "REJECTED").upper() if g_match else "NOT_FOUND"
        g_score = int(g_match.get("score", 0)) if g_match else 0

        glm_dec = (glm_match.get("decision") or "REJECTED").upper() if glm_match else "NOT_FOUND"
        glm_score = int(glm_match.get("score", 0)) if glm_match else 0

        # Consensus calculation
        allowed_count = sum([1 for dec in [d_dec, g_dec, glm_dec] if dec == "ALLOWED"])
        if allowed_count == 3:
            consensus = "3/3 UNANIMOUS ALLOW"
        elif allowed_count == 2:
            who = []
            if d_dec == "ALLOWED": who.append("DeepSeek")
            if g_dec == "ALLOWED": who.append("Gemini")
            if glm_dec == "ALLOWED": who.append("GLM")
            consensus = f"2/3 SPLIT ({'+'.join(who)})"
        elif allowed_count == 1:
            who = "DeepSeek" if d_dec == "ALLOWED" else ("Gemini" if g_dec == "ALLOWED" else "GLM")
            consensus = f"1/3 OUTLIER ({who})"
        else:
            consensus = "3/3 UNANIMOUS REJECT"

        category = d.get("category") or (g_match.get("category") if g_match else (glm_match.get("category") if glm_match else "Other"))

        ie_rows.append({
            "Article ID": d.get("article_id") or f"IE_{p_no}",
            "Source": "Indian Express",
            "Page No": p_no,
            "Headline": hl,
            "Category": category,
            "DeepSeek Decision": d_dec,
            "DeepSeek Score": d_score,
            "Gemini Decision": g_dec,
            "Gemini Score": g_score,
            "GLM Decision": glm_dec,
            "GLM Score": glm_score,
            "Allowed Count": allowed_count,
            "Consensus": consensus,
            "DeepSeek Reason": d.get("reason", ""),
        })

    # 2. Align PIB
    ds_pib = [x for x in deepseek_items if x.get("source") == "PIB"]
    gem_pib_indexed = {str(x.get("document_id") or ""): x for x in gemini_pib}
    glm_pib_indexed = {str(x.get("document_id") or ""): x for x in glm_pib}

    pib_rows = []
    for d in ds_pib:
        doc_id = str(d.get("document_id") or "")
        hl = d.get("headline", "").strip()
        g_match = gem_pib_indexed.get(doc_id)
        glm_match = glm_pib_indexed.get(doc_id)

        d_dec = d.get("decision", "REJECTED").upper()
        d_score = int(d.get("score", 0))

        g_dec = (g_match.get("decision") or "REJECTED").upper() if g_match else "NOT_FOUND"
        g_score = int(g_match.get("score", 0)) if g_match else 0

        glm_dec = (glm_match.get("decision") or "REJECTED").upper() if glm_match else "NOT_FOUND"
        glm_score = int(glm_match.get("score", 0)) if glm_match else 0

        allowed_count = sum([1 for dec in [d_dec, g_dec, glm_dec] if dec == "ALLOWED"])
        if allowed_count == 3:
            consensus = "3/3 UNANIMOUS ALLOW"
        elif allowed_count == 2:
            who = []
            if d_dec == "ALLOWED": who.append("DeepSeek")
            if g_dec == "ALLOWED": who.append("Gemini")
            if glm_dec == "ALLOWED": who.append("GLM")
            consensus = f"2/3 SPLIT ({'+'.join(who)})"
        elif allowed_count == 1:
            who = "DeepSeek" if d_dec == "ALLOWED" else ("Gemini" if g_dec == "ALLOWED" else "GLM")
            consensus = f"1/3 OUTLIER ({who})"
        else:
            consensus = "3/3 UNANIMOUS REJECT"

        category = d.get("category") or (g_match.get("category") if g_match else "Other")

        pib_rows.append({
            "Document ID": doc_id,
            "Source": "PIB",
            "Headline": hl,
            "Category": category,
            "DeepSeek Decision": d_dec,
            "DeepSeek Score": d_score,
            "Gemini Decision": g_dec,
            "Gemini Score": g_score,
            "GLM Decision": glm_dec,
            "GLM Score": glm_score,
            "Allowed Count": allowed_count,
            "Consensus": consensus,
            "DeepSeek Reason": d.get("reason", ""),
        })

    df_ie = pd.DataFrame(ie_rows)
    df_pib = pd.DataFrame(pib_rows)

    # 3. Overall KPI Summary
    summary_data = [
        {"Model": "DeepSeek-V4.1-Flash", "Source": "Indian Express", "Evaluated": len(df_ie), "Allowed": (df_ie["DeepSeek Decision"] == "ALLOWED").sum(), "Allow Rate": f"{(df_ie['DeepSeek Decision'] == 'ALLOWED').mean():.1%}"},
        {"Model": "Gemini-3.8-Flash", "Source": "Indian Express", "Evaluated": len(df_ie), "Allowed": (df_ie["Gemini Decision"] == "ALLOWED").sum(), "Allow Rate": f"{(df_ie['Gemini Decision'] == 'ALLOWED').mean():.1%}"},
        {"Model": "GLM-5.3-Flash", "Source": "Indian Express", "Evaluated": len(df_ie), "Allowed": (df_ie["GLM Decision"] == "ALLOWED").sum(), "Allow Rate": f"{(df_ie['GLM Decision'] == 'ALLOWED').mean():.1%}"},
        {"Model": "DeepSeek-V4.1-Flash", "Source": "National PIB", "Evaluated": len(df_pib), "Allowed": (df_pib["DeepSeek Decision"] == "ALLOWED").sum(), "Allow Rate": f"{(df_pib['DeepSeek Decision'] == 'ALLOWED').mean():.1%}"},
        {"Model": "Gemini-3.8-Flash", "Source": "National PIB", "Evaluated": len(df_pib), "Allowed": (df_pib["Gemini Decision"] == "ALLOWED").sum(), "Allow Rate": f"{(df_pib['Gemini Decision'] == 'ALLOWED').mean():.1%}"},
        {"Model": "GLM-5.3-Flash", "Source": "National PIB", "Evaluated": len(df_pib), "Allowed": (df_pib["GLM Decision"] == "ALLOWED").sum(), "Allow Rate": f"{(df_pib['GLM Decision'] == 'ALLOWED').mean():.1%}"},
    ]
    df_summary = pd.DataFrame(summary_data)

    return df_summary, df_ie, df_pib


def export_rich_three_ai_excel(
    df_summary: pd.DataFrame,
    df_ie: pd.DataFrame,
    df_pib: pd.DataFrame,
    out_xlsx: Path,
):
    wb = openpyxl.Workbook()
    # Remove default sheet
    wb.remove(wb.active)

    # Styles
    navy_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    dark_gray_fill = PatternFill(start_color="333333", end_color="333333", fill_type="solid")
    light_blue_fill = PatternFill(start_color="E6F0FA", end_color="E6F0FA", fill_type="solid")
    white_bold = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    navy_bold_title = Font(name="Calibri", size=16, bold=True, color="1B365D")
    section_title = Font(name="Calibri", size=13, bold=True, color="1B365D")
    regular_font = Font(name="Calibri", size=10)
    bold_font = Font(name="Calibri", size=10, bold=True)
    thin_border = Border(
        left=Side(style="thin", color="CCCCCC"),
        right=Side(style="thin", color="CCCCCC"),
        top=Side(style="thin", color="CCCCCC"),
        bottom=Side(style="thin", color="CCCCCC"),
    )

    allow_fill = PatternFill(start_color="E2F0D9", end_color="E2F0D9", fill_type="solid")
    allow_font = Font(name="Calibri", size=10, bold=True, color="385723")
    reject_fill = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
    reject_font = Font(name="Calibri", size=10, color="C65911")
    unanimous_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    unanimous_font = Font(name="Calibri", size=10, bold=True, color="006100")
    split_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
    split_font = Font(name="Calibri", size=10, bold=True, color="B25900")
    outlier_fill = PatternFill(start_color="EDEDED", end_color="EDEDED", fill_type="solid")

    # ==========================================
    # SHEET 1: Summary Dashboard
    # ==========================================
    ws_sum = wb.create_sheet("Three AI Dashboard")
    ws_sum.views.sheetView[0].showGridLines = True

    ws_sum["A1"] = f"UPSC Exam Filtering: Three AI Benchmark ({TARGET_IE_DATE})"
    ws_sum["A1"].font = navy_bold_title
    ws_sum["A2"] = "Comparing DeepSeek-V4.1-Flash vs Gemini-3.8-Flash vs Z.AI GLM-5.3-Flash (3 Pages/Batch)"
    ws_sum["A2"].font = Font(name="Calibri", size=11, italic=True, color="555555")

    # Summary Table
    ws_sum["A4"] = "1. Model Performance Summary"
    ws_sum["A4"].font = section_title

    headers = ["Model", "Source", "Evaluated", "Allowed", "Allow Rate %"]
    for col_idx, h in enumerate(headers, 1):
        cell = ws_sum.cell(row=5, column=col_idx, value=h)
        cell.fill = navy_fill
        cell.font = white_bold
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, row in df_summary.iterrows():
        ws_sum.cell(row=6 + r_idx, column=1, value=row["Model"]).font = bold_font
        ws_sum.cell(row=6 + r_idx, column=2, value=row["Source"]).font = regular_font
        ws_sum.cell(row=6 + r_idx, column=3, value=row["Evaluated"]).alignment = Alignment(horizontal="center")
        ws_sum.cell(row=6 + r_idx, column=4, value=row["Allowed"]).alignment = Alignment(horizontal="center")
        ws_sum.cell(row=6 + r_idx, column=5, value=row["Allow Rate"]).alignment = Alignment(horizontal="center")
        for c in range(1, 6):
            ws_sum.cell(row=6 + r_idx, column=c).border = thin_border

    # Agreement Breakdown
    ws_sum["A14"] = "2. Consensus & Agreement Analysis"
    ws_sum["A14"].font = section_title

    all_consensus = list(df_ie["Consensus"]) + list(df_pib["Consensus"])
    c_counts = pd.Series(all_consensus).value_counts()

    ws_sum.cell(row=15, column=1, value="Consensus Tier").fill = dark_gray_fill
    ws_sum.cell(row=15, column=1).font = white_bold
    ws_sum.cell(row=15, column=2, value="Item Count").fill = dark_gray_fill
    ws_sum.cell(row=15, column=2).font = white_bold
    ws_sum.cell(row=15, column=3, value="Share of Corpus").fill = dark_gray_fill
    ws_sum.cell(row=15, column=3).font = white_bold

    total_items = len(all_consensus)
    for idx, (tier, cnt) in enumerate(c_counts.items(), 16):
        ws_sum.cell(row=idx, column=1, value=tier).font = bold_font
        ws_sum.cell(row=idx, column=2, value=cnt).alignment = Alignment(horizontal="center")
        ws_sum.cell(row=idx, column=3, value=f"{cnt/total_items:.1%}").alignment = Alignment(horizontal="center")
        for c in range(1, 4):
            ws_sum.cell(row=idx, column=c).border = thin_border

    # Auto-width
    for col in ws_sum.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws_sum.column_dimensions[col_letter].width = max(max_len + 4, 14)

    # ==========================================
    # SHEET 2: Indian Express Comparison
    # ==========================================
    ws_ie = wb.create_sheet("Indian Express")
    ws_ie.views.sheetView[0].showGridLines = True

    ie_headers = [
        "Article ID", "Page", "Headline", "Category",
        "DeepSeek Dec", "DS Score",
        "Gemini Dec", "Gem Score",
        "GLM Dec", "GLM Score",
        "Consensus", "DeepSeek Reason"
    ]

    for col_idx, h in enumerate(ie_headers, 1):
        cell = ws_ie.cell(row=1, column=col_idx, value=h)
        cell.fill = navy_fill
        cell.font = white_bold
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, row in df_ie.iterrows():
        r_num = r_idx + 2
        ws_ie.cell(row=r_num, column=1, value=row["Article ID"]).font = regular_font
        ws_ie.cell(row=r_num, column=2, value=row["Page No"]).alignment = Alignment(horizontal="center")
        ws_ie.cell(row=r_num, column=3, value=row["Headline"]).font = regular_font
        ws_ie.cell(row=r_num, column=4, value=row["Category"]).font = regular_font

        # DeepSeek
        c_ds = ws_ie.cell(row=r_num, column=5, value=row["DeepSeek Decision"])
        c_ds.alignment = Alignment(horizontal="center")
        c_ds.fill = allow_fill if row["DeepSeek Decision"] == "ALLOWED" else reject_fill
        c_ds.font = allow_font if row["DeepSeek Decision"] == "ALLOWED" else reject_font
        ws_ie.cell(row=r_num, column=6, value=row["DeepSeek Score"]).alignment = Alignment(horizontal="center")

        # Gemini
        c_gem = ws_ie.cell(row=r_num, column=7, value=row["Gemini Decision"])
        c_gem.alignment = Alignment(horizontal="center")
        c_gem.fill = allow_fill if row["Gemini Decision"] == "ALLOWED" else reject_fill
        c_gem.font = allow_font if row["Gemini Decision"] == "ALLOWED" else reject_font
        ws_ie.cell(row=r_num, column=8, value=row["Gemini Score"]).alignment = Alignment(horizontal="center")

        # GLM
        c_glm = ws_ie.cell(row=r_num, column=9, value=row["GLM Decision"])
        c_glm.alignment = Alignment(horizontal="center")
        c_glm.fill = allow_fill if row["GLM Decision"] == "ALLOWED" else reject_fill
        c_glm.font = allow_font if row["GLM Decision"] == "ALLOWED" else reject_font
        ws_ie.cell(row=r_num, column=10, value=row["GLM Score"]).alignment = Alignment(horizontal="center")

        # Consensus
        c_cons = ws_ie.cell(row=r_num, column=11, value=row["Consensus"])
        c_cons.alignment = Alignment(horizontal="center")
        if "UNANIMOUS ALLOW" in row["Consensus"]:
            c_cons.fill = unanimous_fill
            c_cons.font = unanimous_font
        elif "SPLIT" in row["Consensus"]:
            c_cons.fill = split_fill
            c_cons.font = split_font
        elif "OUTLIER" in row["Consensus"]:
            c_cons.fill = outlier_fill
            c_cons.font = bold_font
        else:
            c_cons.font = regular_font

        ws_ie.cell(row=r_num, column=12, value=row["DeepSeek Reason"]).font = Font(name="Calibri", size=9, color="555555")

        for c in range(1, 13):
            ws_ie.cell(row=r_num, column=c).border = thin_border

    ws_ie.auto_filter.ref = ws_ie.dimensions
    ws_ie.freeze_panes = "D2"

    for col in ws_ie.columns:
        col_letter = get_column_letter(col[0].column)
        if col_letter in ["A", "B", "E", "F", "G", "H", "I", "J"]:
            ws_ie.column_dimensions[col_letter].width = 12
        elif col_letter == "C":
            ws_ie.column_dimensions[col_letter].width = 46
        elif col_letter in ["D", "K"]:
            ws_ie.column_dimensions[col_letter].width = 22
        elif col_letter == "L":
            ws_ie.column_dimensions[col_letter].width = 40

    # ==========================================
    # SHEET 3: PIB Comparison
    # ==========================================
    ws_pib = wb.create_sheet("PIB National")
    ws_pib.views.sheetView[0].showGridLines = True

    pib_headers = [
        "Document ID", "Headline", "Category",
        "DeepSeek Dec", "DS Score",
        "Gemini Dec", "Gem Score",
        "GLM Dec", "GLM Score",
        "Consensus", "DeepSeek Reason"
    ]

    for col_idx, h in enumerate(pib_headers, 1):
        cell = ws_pib.cell(row=1, column=col_idx, value=h)
        cell.fill = navy_fill
        cell.font = white_bold
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, row in df_pib.iterrows():
        r_num = r_idx + 2
        ws_pib.cell(row=r_num, column=1, value=row["Document ID"]).alignment = Alignment(horizontal="center")
        ws_pib.cell(row=r_num, column=2, value=row["Headline"]).font = regular_font
        ws_pib.cell(row=r_num, column=3, value=row["Category"]).font = regular_font

        # DeepSeek
        c_ds = ws_pib.cell(row=r_num, column=4, value=row["DeepSeek Decision"])
        c_ds.alignment = Alignment(horizontal="center")
        c_ds.fill = allow_fill if row["DeepSeek Decision"] == "ALLOWED" else reject_fill
        c_ds.font = allow_font if row["DeepSeek Decision"] == "ALLOWED" else reject_font
        ws_pib.cell(row=r_num, column=5, value=row["DeepSeek Score"]).alignment = Alignment(horizontal="center")

        # Gemini
        c_gem = ws_pib.cell(row=r_num, column=6, value=row["Gemini Decision"])
        c_gem.alignment = Alignment(horizontal="center")
        c_gem.fill = allow_fill if row["Gemini Decision"] == "ALLOWED" else reject_fill
        c_gem.font = allow_font if row["Gemini Decision"] == "ALLOWED" else reject_font
        ws_pib.cell(row=r_num, column=7, value=row["Gemini Score"]).alignment = Alignment(horizontal="center")

        # GLM
        c_glm = ws_pib.cell(row=r_num, column=8, value=row["GLM Decision"])
        c_glm.alignment = Alignment(horizontal="center")
        c_glm.fill = allow_fill if row["GLM Decision"] == "ALLOWED" else reject_fill
        c_glm.font = allow_font if row["GLM Decision"] == "ALLOWED" else reject_font
        ws_pib.cell(row=r_num, column=9, value=row["GLM Score"]).alignment = Alignment(horizontal="center")

        # Consensus
        c_cons = ws_pib.cell(row=r_num, column=10, value=row["Consensus"])
        c_cons.alignment = Alignment(horizontal="center")
        if "UNANIMOUS ALLOW" in row["Consensus"]:
            c_cons.fill = unanimous_fill
            c_cons.font = unanimous_font
        elif "SPLIT" in row["Consensus"]:
            c_cons.fill = split_fill
            c_cons.font = split_font
        elif "OUTLIER" in row["Consensus"]:
            c_cons.fill = outlier_fill
            c_cons.font = bold_font
        else:
            c_cons.font = regular_font

        ws_pib.cell(row=r_num, column=11, value=row["DeepSeek Reason"]).font = Font(name="Calibri", size=9, color="555555")

        for c in range(1, 12):
            ws_pib.cell(row=r_num, column=c).border = thin_border

    ws_pib.auto_filter.ref = ws_pib.dimensions
    ws_pib.freeze_panes = "C2"

    for col in ws_pib.columns:
        col_letter = get_column_letter(col[0].column)
        if col_letter in ["A", "D", "E", "F", "G", "H", "I"]:
            ws_pib.column_dimensions[col_letter].width = 13
        elif col_letter == "B":
            ws_pib.column_dimensions[col_letter].width = 48
        elif col_letter in ["C", "J"]:
            ws_pib.column_dimensions[col_letter].width = 22
        elif col_letter == "K":
            ws_pib.column_dimensions[col_letter].width = 40

    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_xlsx)
    print(f"\n[SUCCESS] Wrote rich Three AI Excel workbook to: {out_xlsx}")


def main():
    print("=" * 70)
    print("STARTING THREE AI COMPARISON FILTERING (DEEPSEEK vs GEMINI vs GLM)")
    print("=" * 70)

    # 1. Load DeepSeek results from cache
    ds_json_path = DATA_DIR / "new_filtered" / TARGET_IE_DATE / "deepseek_filtered.json"
    if not ds_json_path.exists():
        print(f"[ERROR] DeepSeek results not found at {ds_json_path}!")
        return
    with open(ds_json_path, encoding="utf-8") as f:
        deepseek_items = json.load(f)
    print(f"Loaded {len(deepseek_items)} pre-filtered items from DeepSeek-V4.1-Flash.")

    # 2. Run Gemini 3.8 Flash (IE 3-page batches + PIB)
    print("\n--- RUNNING GEMINI-3.8-FLASH ---")
    gemini_ie = filter_ie_batches("gemini")
    gemini_pib = filter_pib_batches("gemini")
    gemini_all = gemini_ie + gemini_pib

    # Save Gemini cache
    gem_cache_dir = DATA_DIR / "new_filtered" / TARGET_IE_DATE
    gem_cache_dir.mkdir(parents=True, exist_ok=True)
    (gem_cache_dir / "gemini_filtered.json").write_text(json.dumps(gemini_all, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[CACHE] Saved {len(gemini_all)} items to data/new_filtered/{TARGET_IE_DATE}/gemini_filtered.json")

    # 3. Run Z.AI GLM-5.3-Flash (IE 3-page batches + PIB)
    print("\n--- RUNNING Z.AI GLM-5.3-FLASH ---")
    glm_ie = filter_ie_batches("glm")
    glm_pib = filter_pib_batches("glm")
    glm_all = glm_ie + glm_pib

    # Save GLM cache
    (gem_cache_dir / "glm_filtered.json").write_text(json.dumps(glm_all, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[CACHE] Saved {len(glm_all)} items to data/new_filtered/{TARGET_IE_DATE}/glm_filtered.json")

    # 4. Build Three AI alignment & Excel
    df_summary, df_ie, df_pib = build_three_ai_comparison(
        deepseek_items=deepseek_items,
        gemini_ie=gemini_ie,
        gemini_pib=gemini_pib,
        glm_ie=glm_ie,
        glm_pib=glm_pib,
    )

    out_xlsx = OUTPUTS_DIR / TARGET_IE_DATE / "three_ai_comparison_filtering.xlsx"
    export_rich_three_ai_excel(df_summary, df_ie, df_pib, out_xlsx)

    # Export merged CSV as well
    out_csv = OUTPUTS_DIR / TARGET_IE_DATE / "three_ai_comparison_filtering.csv"
    df_all = pd.concat([df_ie, df_pib], ignore_index=True)
    df_all.to_csv(out_csv, index=False)
    print(f"[SUCCESS] Exported CSV to: {out_csv}")


if __name__ == "__main__":
    main()
