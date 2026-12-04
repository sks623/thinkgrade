from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import (
    DATA_DIR,
    DEEPSEEK_API_KEY,
    DEEPSEEK_ENDPOINT,
    OUTPUTS_DIR,
    STAGE1_MODELS,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
)

EXTRACTION_SYSTEM_PROMPT = """You are an exact text extractor for a daily newspaper current-affairs pipeline.
Your job is to extract the complete, verbatim text of the requested articles from the provided newspaper page text.

STRICT RULES:
1. Extract the text of each requested article EXACTLY and VERBATIM as printed in the newspaper page text.
2. DO NOT summarize. DO NOT condense, paraphrase, or rephrase.
3. DO NOT hallucinate any content not present in the newspaper page text.
4. Preserve all numbers, statistics, names, statements, and quotes exactly as written.
5. Return ONLY a valid JSON object matching this schema:
{
  "articles": [
    {
      "page_no": "1",
      "headline": "Exact headline",
      "category": "Assigned Category",
      "full_text": "Complete verbatim text of the article..."
    }
  ]
}
"""


def clean_json_str(raw: str) -> str:
    cleaned = raw.strip()
    if "```json" in cleaned:
        m = re.search(r"```json\s*(.*?)\s*```", cleaned, re.DOTALL)
        if m:
            return m.group(1).strip()
    elif "```" in cleaned:
        m = re.search(r"```\s*(.*?)\s*```", cleaned, re.DOTALL)
        if m:
            return m.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1].strip()
    return cleaned


def parse_json_resilient(raw_text: str) -> dict[str, Any]:
    cleaned = clean_json_str(raw_text)
    try:
        return json.loads(cleaned)
    except Exception:
        fixed = re.sub(r",\s*([}\]])", r"\1", cleaned)
        return json.loads(fixed)


def call_extraction_ai(model_family: str, user_payload: str, timeout: int = 40) -> dict[str, Any]:
    """Call DeepSeek or GLM for verbatim extraction."""
    if model_family == "deepseek":
        headers = {"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"}
        body = {
            "model": STAGE1_MODELS["deepseek"],
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_payload},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.0,
        }
        r = requests.post(DEEPSEEK_ENDPOINT, headers=headers, json=body, timeout=timeout)
        r.raise_for_status()
        return parse_json_resilient(r.json()["choices"][0]["message"]["content"])

    elif model_family == "glm":
        headers = {"Authorization": f"Bearer {ZAI_API_KEY}", "Content-Type": "application/json"}
        body = {
            "model": STAGE1_MODELS["glm"],
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_payload},
            ],
            "thinking": {"type": "enabled"},
            "reasoning_effort": "high",
            "temperature": 0.0,
        }
        r = requests.post(ZAI_ENDPOINT, headers=headers, json=body, timeout=timeout)
        r.raise_for_status()
        return parse_json_resilient(r.json()["choices"][0]["message"]["content"])

    else:
        raise ValueError(f"Unknown model: {model_family}")


def load_deepseek_allowed_articles() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load ALLOWED articles from DeepSeek's new filtering cache."""
    cache_file = DATA_DIR / "new_filtered" / "2026-10-31" / "deepseek_filtered.json"
    if not cache_file.exists():
        raise FileNotFoundError(f"Missing cache: {cache_file}")
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    ie_allowed = [x for x in data if x.get("source") == "Indian Express" and x.get("decision") == "ALLOWED"]
    pib_allowed = [x for x in data if x.get("source") == "PIB" and x.get("decision") == "ALLOWED"]
    return ie_allowed, pib_allowed


def load_page_texts(pages: set[int]) -> dict[int, str]:
    """Load text of requested pages from extracted_pages dir."""
    ep_dir = ROOT_DIR / "downloads" / "2026-10-31" / "indian_express" / "extracted_pages"
    texts = {}
    for p in pages:
        p_file = ep_dir / f"page_{p:02d}.txt"
        if p_file.exists():
            texts[p] = p_file.read_text(encoding="utf-8")
        else:
            texts[p] = ""
    return texts


def load_pib_allowed_full_texts(pib_allowed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Load full texts for DeepSeek allowed PIB releases from local downloads."""
    pib_dir = ROOT_DIR / "downloads" / "2026-10-30" / "pib_national"
    items = []
    for art in pib_allowed:
        doc_id = str(art.get("document_id") or art.get("item_id", ""))
        doc_file = pib_dir / f"{doc_id}.json"
        if not doc_file.exists():
            # Try matching by prid in file list
            matches = list(pib_dir.glob(f"*{doc_id}*.json"))
            doc_file = matches[0] if matches else None

        if doc_file and doc_file.exists():
            try:
                raw_doc = json.loads(doc_file.read_text(encoding="utf-8"))
                items.append({
                    "source": "PIB",
                    "document_id": doc_id,
                    "page_no": f"PRID {doc_id}",
                    "headline": raw_doc.get("headline") or art.get("headline", "Untitled PIB Release"),
                    "category": art.get("category", "Government Schemes"),
                    "ministry": raw_doc.get("section") or "Government of India",
                    "full_text": raw_doc.get("full_text", ""),
                })
            except Exception:
                pass
    return items


def build_page_tasks(ie_allowed: list[dict[str, Any]], max_per_call: int = 4) -> list[dict[str, Any]]:
    """Map each article to its exact matched page file and group by real page number."""
    ep_dir = ROOT_DIR / "downloads" / "2026-10-31" / "indian_express" / "extracted_pages"
    all_pages = {int(re.search(r"page_(\d+)", f.name).group(1)): f.read_text(encoding="utf-8") for f in ep_dir.glob("page_*.txt")}

    page_map: dict[int, list[dict[str, Any]]] = {}
    for art in ie_allowed:
        hl = art["headline"]
        snippet = re.sub(r"[^a-zA-Z0-9]", "", hl).lower()[:22]
        matched_p = None
        for p, txt in sorted(all_pages.items()):
            clean_t = re.sub(r"[^a-zA-Z0-9]", "", txt).lower()
            if snippet in clean_t:
                matched_p = p
                break
        if not matched_p:
            p_str = str(art.get("page_no", 1)).split(",")[0].strip()
            matched_p = int(p_str) if p_str.isdigit() else 1

        art["exact_page"] = matched_p
        page_map.setdefault(matched_p, []).append(art)

    tasks = []
    for p in sorted(page_map.keys()):
        arts = page_map[p]
        for i in range(0, len(arts), max_per_call):
            tasks.append({
                "page_no": p,
                "articles": arts[i : i + max_per_call],
            })
    return tasks


def run_extraction_for_model(model_family: str, max_per_batch: int = 4) -> list[dict[str, Any]] | None:
    """Run verbatim extraction on Indian Express articles page-by-page."""
    ie_allowed, _ = load_deepseek_allowed_articles()
    tasks = build_page_tasks(ie_allowed, max_per_call=max_per_batch)
    print(f"\n[{model_family.upper()}] Starting page-by-page extraction for {len(ie_allowed)} articles in {len(tasks)} tasks...")

    ep_dir = ROOT_DIR / "downloads" / "2026-10-31" / "indian_express" / "extracted_pages"
    all_extracted: list[dict[str, Any]] = []

    for t_idx, task in enumerate(tasks, 1):
        p_num = task["page_no"]
        batch_arts = task["articles"]
        p_file = ep_dir / f"page_{p_num:02d}.txt"
        p_text = p_file.read_text(encoding="utf-8") if p_file.exists() else ""

        lines = [f"TARGET ARTICLES TO EXTRACT VERBATIM (PAGE {p_num}):"]
        for idx, a in enumerate(batch_arts, 1):
            lines.append(f"{idx}. Headline: \"{a.get('headline')}\" | Category: {a.get('category')}")
        lines.append(f"\nPAGE {p_num} TEXT:\n{p_text}")
        payload = "\n".join(lines)

        print(f"  Task {t_idx:02d}/{len(tasks)} (Page {p_num:02d}): Extracting {len(batch_arts)} article(s)...")
        success = False
        timeout_val = 60 if model_family == "glm" else 90
        for attempt in range(1, 3):
            try:
                res = call_extraction_ai(model_family, payload, timeout=timeout_val)
                arts = res.get("articles", [])
                for art_res in arts:
                    art_res["source"] = "Indian Express"
                    if not art_res.get("page_no"):
                        art_res["page_no"] = str(p_num)
                    all_extracted.append(art_res)
                print(f"    -> Extracted {len(arts)} article(s) successfully.")
                success = True
                break
            except Exception as e:
                print(f"    [WARN] Attempt {attempt} failed ({e})")
                if attempt == 2 and model_family == "glm":
                    print("  [WARN] Skipping task due to error on Z.AI.")
        
        if not success:
            print(f"    [ERROR] Task {t_idx} (Page {p_num}) failed to extract.")

    return all_extracted


# ==========================================
# REPORTLAB PDF GENERATION WITH COLORED TEXT
# ==========================================

class NumberedCanvas(canvas.Canvas):
    """Canvas that computes total pages in second pass."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, page_count: int):
        self.saveState()
        self.setFont("Helvetica-Bold", 8)
        self.setFillColor(colors.HexColor("#1E3A8A"))

        # Running Header (pages > 1)
        if self._pageNumber > 1:
            self.drawString(36, A4[1] - 28, "THINKGRADE DAILY CURRENT AFFAIRS | EXTRACTED VERIFICATION DOSSIER")
            self.setFont("Helvetica", 8)
            self.setFillColor(colors.HexColor("#64748B"))
            self.drawRightString(A4[0] - 36, A4[1] - 28, "Date: 2026-10-31")
            self.setStrokeColor(colors.HexColor("#CBD5E1"))
            self.setLineWidth(0.5)
            self.line(36, A4[1] - 32, A4[0] - 36, A4[1] - 32)

        # Running Footer
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))
        self.drawString(36, 22, "Antigravity Headless Pipeline — Candidate Articles for UPSC / SSC / OPSC")
        page_str = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(A4[0] - 36, 22, page_str)
        self.setStrokeColor(colors.HexColor("#E2E8F0"))
        self.setLineWidth(0.5)
        self.line(36, 32, A4[0] - 36, 32)

        self.restoreState()


CATEGORY_COLORS = {
    "International Relations": ("#1E3A8A", "#DBEAFE"),  # Dark Blue / Light Blue
    "Polity & Governance": ("#6B21A8", "#F3E8FF"),      # Purple / Light Purple
    "Judiciary": ("#4C1D95", "#EDE9FE"),                # Deep Violet
    "Economy, Banking & Finance": ("#15803D", "#DCFCE7"), # Green / Light Green
    "Environment, Ecology & Climate": ("#047857", "#D1FAE5"), # Forest Green
    "Science, Technology & Defence": ("#B91C1C", "#FEE2E2"),  # Crimson / Pink
    "Government Schemes": ("#C2410C", "#FFEDD5"),       # Orange / Peach
    "Social Issues, Health & Education": ("#0F766E", "#CCFBF1"), # Teal / Mint
    "Odisha Current Affairs": ("#B45309", "#FEF3C7"),    # Amber / Gold
    "Other": ("#334155", "#F1F5F9"),                    # Slate Gray
}


def get_cat_colors(cat_name: str) -> tuple[str, str]:
    for k, v in CATEGORY_COLORS.items():
        if k.lower() in cat_name.lower():
            return v
    return ("#1E3A8A", "#EFF6FF")


def generate_extracted_pdf(
    model_family: str,
    model_display_name: str,
    extracted_articles: list[dict[str, Any]],
    output_pdf_path: Path,
) -> Path:
    """Generate a styled PDF with colored badges, colored headlines, and clean layout."""
    doc = SimpleDocTemplate(
        str(output_pdf_path),
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=44,
        bottomMargin=42,
    )

    base_styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "CoverTitle",
        parent=base_styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#1E3A8A"),
        alignment=1, # Center
    )

    subtitle_style = ParagraphStyle(
        "CoverSubtitle",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#475569"),
        alignment=1,
    )

    headline_style = ParagraphStyle(
        "ArticleHeadline",
        parent=base_styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4,
    )

    meta_style = ParagraphStyle(
        "ArticleMeta",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#64748B"),
    )

    badge_style = ParagraphStyle(
        "CatBadge",
        parent=base_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10,
        alignment=1,
    )

    body_style = ParagraphStyle(
        "ArticleBody",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#1E293B"),
        spaceAfter=8,
    )

    story = []

    # Title Banner
    story.append(Paragraph("THINKGRADE DAILY CURRENT AFFAIRS — EXTRACTED ARTICLES DOSSIER", title_style))
    story.append(Spacer(1, 4))
    sub_text = (
        f"<b>Model:</b> {model_display_name} &nbsp;|&nbsp; <b>Edition:</b> 31-10-2026 (The Indian Express) + 30-10-2026 (PIB) &nbsp;|&nbsp; "
        f"<b>Total Articles Extracted:</b> {len(extracted_articles)}"
    )
    story.append(Paragraph(sub_text, subtitle_style))
    story.append(Spacer(1, 10))

    # Summary Stats Table
    ie_count = sum(1 for a in extracted_articles if a.get("source") == "Indian Express")
    pib_count = sum(1 for a in extracted_articles if a.get("source") == "PIB")
    total_words = sum(len(a.get("full_text", "").split()) for a in extracted_articles)

    summary_data = [
        [
            Paragraph("<b>Total Extracted Articles</b>", meta_style),
            Paragraph("<b>Indian Express Articles</b>", meta_style),
            Paragraph("<b>National PIB Releases</b>", meta_style),
            Paragraph("<b>Total Word Count</b>", meta_style),
        ],
        [
            Paragraph(f"<font size=11 color='#1E3A8A'><b>{len(extracted_articles)}</b></font>", meta_style),
            Paragraph(f"<font size=11 color='#2563EB'><b>{ie_count}</b></font>", meta_style),
            Paragraph(f"<font size=11 color='#059669'><b>{pib_count}</b></font>", meta_style),
            Paragraph(f"<font size=11 color='#0F172A'><b>{total_words:,} words</b></font>", meta_style),
        ],
    ]
    t_summary = Table(summary_data, colWidths=[130, 130, 130, 133])
    t_summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#E2E8F0")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
    ]))
    story.append(t_summary)
    story.append(Spacer(1, 14))

    # Render each article
    for idx, art in enumerate(extracted_articles, 1):
        elements = []
        hl = art.get("headline", "Untitled Article")
        cat = art.get("category", "General")
        src = art.get("source", "Indian Express")
        loc = art.get("page_no") or art.get("document_id") or "1"
        text = art.get("full_text", "").strip()
        word_count = len(text.split())

        text_color_hex, bg_color_hex = get_cat_colors(cat)

        # Category Badge + Metadata Table Header
        badge_p = Paragraph(f"<font color='{text_color_hex}'><b>{cat.upper()}</b></font>", badge_style)
        meta_p = Paragraph(f"<b>Article #{idx:02d}</b> &nbsp;|&nbsp; <b>Source:</b> {src} (Page/Doc: {loc}) &nbsp;|&nbsp; <b>Length:</b> {word_count} words", meta_style)

        header_table = Table([[meta_p, badge_p]], colWidths=[380, 143])
        header_table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BACKGROUND", (1, 0), (1, 0), colors.HexColor(bg_color_hex)),
            ("BOX", (1, 0), (1, 0), 1, colors.HexColor(text_color_hex)),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (1, 0), (1, 0), 6),
            ("RIGHTPADDING", (1, 0), (1, 0), 6),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 4))

        # Colored Headline with Accent Bar
        hl_escaped = hl.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        hl_table = Table([[Paragraph(f"<b>{hl_escaped}</b>", headline_style)]], colWidths=[523])
        hl_table.setStyle(TableStyle([
            ("LINELEFT", (0, 0), (0, -1), 3.5, colors.HexColor(text_color_hex)),
            ("LEFTPADDING", (0, 0), (0, -1), 8),
            ("TOPPADDING", (0, 0), (0, -1), 2),
            ("BOTTOMPADDING", (0, 0), (0, -1), 4),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F8FAFC")),
        ]))
        elements.append(hl_table)
        elements.append(Spacer(1, 6))

        # Full Text Paragraphs
        paragraphs = text.split("\n\n") if "\n\n" in text else text.split("\n")
        for para in paragraphs:
            para = para.strip()
            if not para:
                continue
            para_esc = para.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            elements.append(Paragraph(para_esc, body_style))

        elements.append(Spacer(1, 8))
        elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#E2E8F0"), spaceAfter=12))

        # Keep small articles together; large ones break naturally
        if len(text) < 1200:
            story.append(KeepTogether(elements))
        else:
            story.extend(elements)

    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"[SUCCESS] Generated verification PDF: {output_pdf_path} ({output_pdf_path.stat().st_size / 1024:.1f} KB)")
    return output_pdf_path


def main():
    out_dir = OUTPUTS_DIR / "2026-10-31"
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = DATA_DIR / "extracted_articles" / "2026-10-31"
    cache_dir.mkdir(parents=True, exist_ok=True)

    ie_allowed, pib_allowed = load_deepseek_allowed_articles()
    print(f"Loaded DeepSeek filtering: {len(ie_allowed)} Indian Express allowed, {len(pib_allowed)} PIB allowed.")

    # 1. Load PIB allowed full text (already on disk)
    pib_items = load_pib_allowed_full_texts(pib_allowed)
    print(f"Loaded {len(pib_items)} PIB full text releases.")

    # 2. Run Z.AI GLM Extraction with reasoning_effort='high' as requested
    print("\n--- RUNNING Z.AI GLM EXTRACTION (reasoning_effort='high') ---")
    glm_cache_file = cache_dir / "glm_extracted_articles.json"
    glm_extracted = run_extraction_for_model("glm", max_per_batch=4)
    if glm_extracted:
        glm_full = glm_extracted + pib_items
        glm_cache_file.write_text(json.dumps(glm_full, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[SUCCESS] Saved {len(glm_full)} extracted articles to {glm_cache_file}")
        glm_pdf_path = out_dir / "extracted_articles_glm.pdf"
        generate_extracted_pdf("glm", "Z.AI GLM-5.3-Flash (Reasoning: High)", glm_full, glm_pdf_path)
    else:
        print("[WARN] Z.AI GLM extraction incomplete or skipped.")

    # 3. Run DeepSeek Extraction
    print("\n--- RUNNING DEEPSEEK EXTRACTION ---")
    ds_cache_file = cache_dir / "deepseek_extracted_articles.json"
    ds_extracted = run_extraction_for_model("deepseek", max_per_batch=4)
    if ds_extracted:
        ds_full = ds_extracted + pib_items
        ds_cache_file.write_text(json.dumps(ds_full, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[SUCCESS] Saved {len(ds_full)} extracted articles to {ds_cache_file}")
        ds_pdf_path = out_dir / "extracted_articles_deepseek.pdf"
        generate_extracted_pdf("deepseek", "DeepSeek-V4.1-Flash", ds_full, ds_pdf_path)
        print(f"\n[ALL COMPLETE] DeepSeek verification PDF ready: {ds_pdf_path}")
    else:
        print("[FATAL] DeepSeek extraction returned no articles.")


if __name__ == "__main__":
    main()
