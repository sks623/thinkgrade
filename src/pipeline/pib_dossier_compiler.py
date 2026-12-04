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
from reportlab.platypus import HRFlowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .config import ROOT_DIR


class NumberedCanvas(canvas.Canvas):
    """Canvas that computes total page count dynamically."""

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
            self.draw_footer(num_pages)
            super().showPage()
        super().save()

    def draw_footer(self, page_count: int):
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))
        self.drawRightString(A4[0] - 36, 25, f"PIB Verification Dossier | Page {self._pageNumber} of {page_count}")
        self.drawString(36, 25, "Official Government Press Releases - Source Verification")
        if self._pageNumber > 1:
            self.drawString(36, A4[1] - 30, "PIB Releases Complete Dossier")
            self.setStrokeColor(colors.HexColor("#E2E8F0"))
            self.setLineWidth(0.5)
            self.line(36, A4[1] - 34, A4[0] - 36, A4[1] - 34)
        self.restoreState()


def clean_xml_text(text: str) -> str:
    text = re.sub(r"&(?!amp;|lt;|gt;|quot;)", "&amp;", text)
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    return text.strip()


def compile_pib_verification_pdf(target_date: str, output_path: Path | None = None) -> Path:
    """Compile all National and Odisha PIB releases for target_date into a single PDF."""
    base_dir = ROOT_DIR / "downloads" / target_date
    nat_pib_dir = base_dir / "pib_national"
    odi_pib_dir = base_dir / "pib_odisha"

    items: list[dict[str, Any]] = []

    # Read from json files in download folders
    for folder, source_lbl in [(nat_pib_dir, "National PIB"), (odi_pib_dir, "Odisha PIB")]:
        if folder.exists():
            for f in sorted(folder.glob("*.json")):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    data["source_label"] = source_lbl
                    items.append(data)
                except Exception:
                    pass

    # If download folders don't have them yet, check data/raw/{date}/raw_sources.json
    if not items:
        raw_file = ROOT_DIR / "data" / "raw" / target_date / "raw_sources.json"
        if raw_file.exists():
            raw_data = json.loads(raw_file.read_text(encoding="utf-8"))
            items = [
                it for it in raw_data.get("items", [])
                if "pib" in str(it.get("source", "")).lower() or it.get("document_id")
            ]

    # Deduplicate items by document_id or item_id
    seen_ids = set()
    deduped_items: list[dict[str, Any]] = []
    for it in items:
        did = str(it.get("document_id") or it.get("item_id") or "")
        if did and did in seen_ids:
            continue
        if did:
            seen_ids.add(did)
        deduped_items.append(it)
    items = deduped_items

    if output_path is None:
        base_dir.mkdir(parents=True, exist_ok=True)
        output_path = base_dir / f"PIB_ALL_RELEASES_VERIFICATION_{target_date}.pdf"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=42,
        bottomMargin=42,
    )

    base_styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "DossierTitle",
        parent=base_styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "DossierSubtitle",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12,
    )
    toc_item_style = ParagraphStyle(
        "TocItem",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#1E3A8A"),
        spaceAfter=3,
    )
    release_header_style = ParagraphStyle(
        "ReleaseHeader",
        parent=base_styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1E3A8A"),
        spaceBefore=8,
        spaceAfter=4,
    )
    meta_style = ParagraphStyle(
        "ReleaseMeta",
        parent=base_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#475569"),
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "ReleaseBody",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#1E293B"),
        spaceAfter=6,
    )

    story: list[Any] = []

    # Cover / Header
    story.append(Paragraph("PRESS INFORMATION BUREAU (PIB) COMPLETE VERIFICATION DOSSIER", title_style))
    story.append(
        Paragraph(
            f"<b>Date:</b> {target_date} &nbsp;|&nbsp; "
            f"<b>Total Releases Collected:</b> {len(items)} &nbsp;|&nbsp; "
            f"<b>Sources:</b> National PIB (Region 48 / English) &amp; PIB Bhubaneswar (Odisha)",
            subtitle_style,
        )
    )
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#1E3A8A"), spaceAfter=12))

    # Table of Contents
    story.append(Paragraph("<b>INDEX OF RELEASES:</b>", base_styles["Heading3"]))
    story.append(Spacer(1, 4))
    for idx, it in enumerate(items, 1):
        prid = it.get("document_id") or it.get("item_id", "").replace("PIB-", "")
        title = it.get("headline") or it.get("title", "Untitled")
        ministry = it.get("section") or "Government of India"
        src = it.get("source_label") or it.get("source", "PIB")
        toc_line = f"{idx}. <b>[PRID {prid}]</b> [{src} - {ministry}] {clean_xml_text(title)}"
        story.append(Paragraph(toc_line, toc_item_style))

    story.append(Spacer(1, 14))
    story.append(PageBreak())

    # Individual Releases
    for idx, it in enumerate(items, 1):
        prid = it.get("document_id") or it.get("item_id", "").replace("PIB-", "")
        title = it.get("headline") or it.get("title", "Untitled")
        ministry = it.get("section") or "Government of India"
        url = it.get("url", "")
        text = it.get("full_text") or it.get("raw_text", "")
        src = it.get("source_label") or it.get("source", "PIB")

        # Header box
        header_text = f"<b>RELEASE #{idx} | PRID: {prid}</b> &nbsp;|&nbsp; <b>{src}</b> &nbsp;|&nbsp; <b>Ministry:</b> {ministry}"
        p_hdr = Paragraph(header_text, ParagraphStyle("HdrBox", parent=base_styles["Normal"], textColor=colors.white, fontSize=8.5))
        hdr_table = Table([[p_hdr]], colWidths=[A4[0] - 72])
        hdr_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1E3A8A")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(hdr_table)
        story.append(Paragraph(clean_xml_text(title), release_header_style))
        if url:
            story.append(Paragraph(f"<b>URL:</b> {url}", meta_style))

        # Full Text (split into paragraphs)
        paragraphs = text.split("\n\n")
        for para in paragraphs:
            clean_p = para.strip().replace("\n", " ")
            if clean_p:
                story.append(Paragraph(clean_xml_text(clean_p), body_style))

        story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#CBD5E1"), spaceAfter=14, spaceBefore=8))

    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"[SUCCESS] Compiled PIB verification dossier: {output_path} ({output_path.stat().st_size / 1024:.1f} KB)")
    return output_path
