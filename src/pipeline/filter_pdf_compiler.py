from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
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

from .config import DATA_DIR, OUTPUTS_DIR, ROOT_DIR


class NumberedCanvas(canvas.Canvas):
    """Dynamically adds page numbers and running header/footer."""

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

    def draw_page_decorations(self, total_pages: int):
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))
        
        # Header (pages > 1)
        if self._pageNumber > 1:
            self.drawString(36, A4[1] - 30, "Exam Relevance Filter Evaluation Report")
            self.setStrokeColor(colors.HexColor("#CBD5E1"))
            self.setLineWidth(0.5)
            self.line(36, A4[1] - 34, A4[0] - 36, A4[1] - 34)

        # Footer
        self.drawString(36, 25, "ThinkGrade Automated Daily Current Affairs - Stage 1 Filter Report")
        self.drawRightString(A4[0] - 36, 25, f"Page {self._pageNumber} of {total_pages}")
        self.setStrokeColor(colors.HexColor("#CBD5E1"))
        self.setLineWidth(0.5)
        self.line(36, 35, A4[0] - 36, 35)
        self.restoreState()


def clean_xml(text: str) -> str:
    text = re.sub(r"&(?!amp;|lt;|gt;|quot;)", "&amp;", str(text))
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    return text.strip()


def compile_filter_pdf(
    model_family: str,
    target_date: str,
    input_json_path: Path | None = None,
    output_pdf_path: Path | None = None,
) -> Path:
    """Generate a comprehensive review PDF for a model's Stage 1 filter results."""
    if input_json_path is None:
        input_json_path = DATA_DIR / "filtered" / target_date / f"{model_family}_filter_results.json"

    if not input_json_path.exists():
        raise FileNotFoundError(f"Filter results not found: {input_json_path}")

    data = json.loads(input_json_path.read_text(encoding="utf-8"))
    model_name = data.get("model_name") or model_family
    results = data.get("results", [])
    batch_summary = data.get("batch_summary", {})
    keep_count = batch_summary.get("keep", 0)
    maybe_count = batch_summary.get("maybe", 0)
    reject_count = batch_summary.get("reject", 0)
    cat_counts = batch_summary.get("by_category", {})

    if output_pdf_path is None:
        out_dir = OUTPUTS_DIR / target_date
        out_dir.mkdir(parents=True, exist_ok=True)
        clean_model = model_name.replace("/", "_").replace(":", "_")
        output_pdf_path = out_dir / f"filter_{model_family}_{clean_model}.pdf"

    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output_pdf_path),
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=42,
        bottomMargin=46,
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor("#334155"),
        spaceAfter=10,
    )
    section_h2 = ParagraphStyle(
        "SectionH2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1E3A8A"),
        spaceBefore=10,
        spaceAfter=6,
    )
    meta_style = ParagraphStyle(
        "ItemMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#475569"),
    )
    body_style = ParagraphStyle(
        "ItemBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#1E293B"),
    )

    story: list[Any] = []

    # Title Banner
    story.append(Paragraph(f"STAGE 1 EXAM RELEVANCE FILTER REPORT", title_style))
    story.append(
        Paragraph(
            f"<b>Target Date:</b> {target_date} &nbsp;|&nbsp; "
            f"<b>Model:</b> {model_name} ({model_family.upper()}) &nbsp;|&nbsp; "
            f"<b>Total Items Evaluated:</b> {len(results)}",
            subtitle_style,
        )
    )
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#1E3A8A"), spaceAfter=10))

    # Summary Statistics Table
    summary_data = [
        [
            Paragraph("<b>EVALUATION SUMMARY</b>", ParagraphStyle("S1", parent=meta_style, fontName="Helvetica-Bold", textColor=colors.white)),
            Paragraph(f"<b>KEEP: {keep_count}</b>", ParagraphStyle("S2", parent=meta_style, fontName="Helvetica-Bold", textColor=colors.white)),
            Paragraph(f"<b>MAYBE: {maybe_count}</b>", ParagraphStyle("S3", parent=meta_style, fontName="Helvetica-Bold", textColor=colors.white)),
            Paragraph(f"<b>REJECT: {reject_count}</b>", ParagraphStyle("S4", parent=meta_style, fontName="Helvetica-Bold", textColor=colors.white)),
            Paragraph(f"<b>PASS RATE: {((keep_count+maybe_count)/max(1, len(results)))*100:.1f}%</b>", ParagraphStyle("S5", parent=meta_style, fontName="Helvetica-Bold", textColor=colors.white)),
        ]
    ]
    t_summary = Table(summary_data, colWidths=[150, 80, 80, 80, 130])
    t_summary.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1E3A8A")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ]
        )
    )
    story.append(t_summary)
    story.append(Spacer(1, 10))

    # Category Breakdown
    if cat_counts:
        story.append(Paragraph("<b>Category Distribution (KEEP items):</b>", section_h2))
        cat_rows = []
        curr_row = []
        for cat, cnt in sorted(cat_counts.items(), key=lambda x: -x[1]):
            curr_row.append(Paragraph(f"• <b>{clean_xml(cat)}</b>: {cnt}", body_style))
            if len(curr_row) == 3:
                cat_rows.append(curr_row)
                curr_row = []
        if curr_row:
            while len(curr_row) < 3:
                curr_row.append(Paragraph("", body_style))
            cat_rows.append(curr_row)
        t_cats = Table(cat_rows, colWidths=[174, 174, 174])
        t_cats.setStyle(TableStyle([("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        story.append(t_cats)
        story.append(Spacer(1, 12))

    # Index Table
    story.append(Paragraph("<b>ITEM EVALUATION INDEX</b>", section_h2))
    idx_headers = ["#", "Item ID", "Decision", "Score", "Category", "Exam Tags"]
    idx_rows = [[Paragraph(f"<b>{h}</b>", ParagraphStyle("IH", parent=meta_style, fontName="Helvetica-Bold")) for h in idx_headers]]
    
    for i, it in enumerate(results, 1):
        dec = str(it.get("decision", "REJECT")).upper()
        if "KEEP" in dec:
            d_color = "#15803D"
        elif "MAYBE" in dec:
            d_color = "#B45309"
        else:
            d_color = "#64748B"
        
        d_p = Paragraph(f"<b><font color='{d_color}'>{dec}</font></b>", meta_style)
        tags_str = ", ".join(it.get("exam_tags", [])[:2])
        idx_rows.append([
            Paragraph(str(i), meta_style),
            Paragraph(clean_xml(it.get("item_id", "")), meta_style),
            d_p,
            Paragraph(f"{it.get('relevance_score', '-')}/10", meta_style),
            Paragraph(clean_xml(it.get("primary_category", "N/A")), meta_style),
            Paragraph(clean_xml(tags_str), meta_style),
        ])

    t_idx = Table(idx_rows, colWidths=[20, 110, 65, 45, 140, 142])
    t_idx.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(t_idx)
    story.append(PageBreak())

    # Detailed Item Cards
    story.append(Paragraph("<b>DETAILED ITEM EVALUATION CARDS</b>", section_h2))
    story.append(Spacer(1, 6))

    for idx, it in enumerate(results, 1):
        dec = str(it.get("decision", "REJECT")).upper()
        if "KEEP" in dec:
            banner_bg = colors.HexColor("#15803D")
            card_border = colors.HexColor("#BBF7D0")
        elif "MAYBE" in dec:
            banner_bg = colors.HexColor("#D97706")
            card_border = colors.HexColor("#FDE68A")
        else:
            banner_bg = colors.HexColor("#64748B")
            card_border = colors.HexColor("#E2E8F0")

        item_id = it.get("item_id", f"item_{idx}")
        score = it.get("relevance_score", 0)
        prio = it.get("priority", "NORMAL")
        cat = it.get("primary_category", "Uncategorized")
        headline = it.get("headline", "Untitled")
        reason = it.get("one_line_reason", "No reason provided")
        s_ref = it.get("source_reference", {})
        src_name = s_ref.get("source") or "Source"
        page_no = s_ref.get("page_number")
        doc_id = s_ref.get("document_id")
        ref_text = f"Source: {src_name}"
        if page_no:
            ref_text += f" | Page: {page_no}"
        if doc_id:
            ref_text += f" | Doc ID: {doc_id}"

        entities = ", ".join(it.get("key_entities", [])) or "None listed"
        numbers = ", ".join(it.get("key_numbers", [])) or "None listed"
        tags = ", ".join(it.get("exam_tags", [])) or "None"

        hdr_p = Paragraph(
            f"<b>#{idx} | {clean_xml(item_id)}</b> &nbsp;|&nbsp; <b>{dec}</b> (Score: {score}/10, Prio: {prio}) &nbsp;|&nbsp; <b>{clean_xml(cat)}</b>",
            ParagraphStyle("Hdr", parent=meta_style, textColor=colors.white, fontName="Helvetica-Bold", fontSize=8.5),
        )
        t_hdr = Table([[hdr_p]], colWidths=[A4[0] - 72])
        t_hdr.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), banner_bg),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )

        card_content = [
            Paragraph(f"<b>Headline:</b> {clean_xml(headline)}", ParagraphStyle("Hl", parent=body_style, fontName="Helvetica-Bold", fontSize=9, textColor=colors.HexColor("#0F172A"))),
            Spacer(1, 2),
            Paragraph(f"<b>Reference:</b> {clean_xml(ref_text)} &nbsp;|&nbsp; <b>Exam Tags:</b> {clean_xml(tags)}", meta_style),
            Spacer(1, 3),
            Paragraph(f"<b>Exam Relevance Reason:</b> {clean_xml(reason)}", body_style),
            Spacer(1, 3),
            Paragraph(f"<b>Key Entities:</b> {clean_xml(entities)} &nbsp;|&nbsp; <b>Key Figures/Numbers:</b> {clean_xml(numbers)}", meta_style),
        ]

        t_body = Table([[card_content]], colWidths=[A4[0] - 72])
        t_body.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                    ("BOX", (0, 0), (-1, -1), 1, card_border),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )

        item_block = [t_hdr, t_body, Spacer(1, 8)]
        story.append(KeepTogether(item_block))

    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"[SUCCESS] Compiled filter evaluation PDF: {output_pdf_path} ({output_pdf_path.stat().st_size / 1024:.1f} KB)")
    return output_pdf_path
