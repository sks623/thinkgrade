from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import HRFlowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .config import OUTPUTS_DIR


class NumberedCanvas(canvas.Canvas):
    """Canvas that performs a two-pass rendering to compute total page numbers."""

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
            self.draw_page_number(num_pages)
            super().showPage()
        super().save()

    def draw_page_number(self, page_count: int):
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))

        # Footer
        footer_text = f"ThinkGrade Auto-Digest | Page {self._pageNumber} of {page_count}"
        self.drawRightString(A4[0] - 36, 25, footer_text)
        self.drawString(36, 25, "Confidential - For AI Evaluation & Review")

        # Top Running Header (Pages > 1)
        if self._pageNumber > 1:
            self.drawString(36, A4[1] - 30, "ThinkGrade Daily Current Affairs Digest")
            self.setStrokeColor(colors.HexColor("#E2E8F0"))
            self.setLineWidth(0.5)
            self.line(36, A4[1] - 34, A4[0] - 36, A4[1] - 34)

        self.restoreState()


def clean_markdown_to_reportlab(text: str) -> str:
    """Convert standard markdown markup into ReportLab XML-like tags."""
    # Escape ampersands not already part of an entity
    text = re.sub(r"&(?!amp;|lt;|gt;|quot;)", "&amp;", text)
    # Convert bold **text** -> <b>text</b>
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    # Convert italic *text* -> <i>text</i>
    text = re.sub(r"\*(.+?)\*", r"<i>\1</i>", text)
    # Handle less-than and greater-than safely
    text = text.replace("< ", "&lt; ").replace(" >", " &gt;")
    return text.strip()


def build_review_pdf(
    generated_payload: dict[str, Any],
    output_path: Path | None = None,
) -> Path:
    """Compile generated model output into a styled, publication-grade review PDF."""
    target_date = generated_payload.get("target_date", "Unknown Date")
    model_family = generated_payload.get("model_family", "model")
    model_name = generated_payload.get("model_name", "AI Model")
    chapters = generated_payload.get("chapters", {})
    total_articles = generated_payload.get("total_articles", 0)

    if output_path is None:
        out_dir = OUTPUTS_DIR / target_date
        out_dir.mkdir(parents=True, exist_ok=True)
        output_path = out_dir / f"review_{model_family}_{model_name.replace('.', '_')}.pdf"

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

    # Custom styles
    title_style = ParagraphStyle(
        "DocTitle",
        parent=base_styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12,
    )
    chapter_style = ParagraphStyle(
        "ChapterHeading",
        parent=base_styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=13,
        leading=17,
        textColor=colors.white,
        spaceAfter=0,
    )
    headline_style = ParagraphStyle(
        "ArticleHeadline",
        parent=base_styles["Heading3"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1E3A8A"),
        spaceBefore=10,
        spaceAfter=4,
    )
    bluf_style = ParagraphStyle(
        "BlufText",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#1E293B"),
    )
    bullet_style = ParagraphStyle(
        "SummaryBullet",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#334155"),
        leftIndent=14,
        spaceAfter=2,
    )
    body_style = ParagraphStyle(
        "BodyText",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#334155"),
        spaceAfter=4,
    )
    section_label_style = ParagraphStyle(
        "SectionLabel",
        parent=base_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#0F172A"),
        spaceBefore=4,
        spaceAfter=2,
    )
    source_tag_style = ParagraphStyle(
        "SourceTag",
        parent=base_styles["Normal"],
        fontName="Helvetica-Oblique",
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#64748B"),
        spaceBefore=4,
        spaceAfter=8,
    )

    story: list[Any] = []

    # Title Header Block
    story.append(Paragraph("THINKGRADE DAILY CURRENT AFFAIRS DIGEST", title_style))
    story.append(
        Paragraph(
            f"<b>Target Date:</b> {target_date} &nbsp;|&nbsp; "
            f"<b>Model Evaluated:</b> {model_name} ({model_family.upper()}) &nbsp;|&nbsp; "
            f"<b>Articles:</b> {total_articles}",
            subtitle_style,
        )
    )
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#0284C7"), spaceAfter=14))

    # Iterate over Chapters
    for cat_name, batches in chapters.items():
        # Chapter header bar
        cell_p = Paragraph(f"CHAPTER: {cat_name.upper()}", chapter_style)
        header_table = Table([[cell_p]], colWidths=[A4[0] - 72])
        header_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1E3A8A")),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        story.append(header_table)
        story.append(Spacer(1, 8))

        # Render generated content
        for batch in batches:
            raw_text = batch.get("generated_content", "")
            lines = raw_text.splitlines()

            i = 0
            while i < len(lines):
                line = lines[i].strip()
                if not line:
                    i += 1
                    continue

                # Headline
                if line.startswith("**[") or (line.startswith("**") and line.endswith("**") and len(line) < 130 and not line.startswith("**BLUF")):
                    clean_h = re.sub(r"^\*\*\[?|\*+\]?$", "", line).strip()
                    story.append(Paragraph(clean_h, headline_style))
                    i += 1
                    continue

                # BLUF
                if line.startswith("**BLUF:**") or line.startswith("BLUF:"):
                    bluf_content = re.sub(r"^\*\*BLUF:\*\*\s*|^BLUF:\s*", "", line)
                    p_bluf = Paragraph(f"<b>BLUF:</b> {clean_markdown_to_reportlab(bluf_content)}", bluf_style)
                    bluf_table = Table([[p_bluf]], colWidths=[A4[0] - 80])
                    bluf_table.setStyle(
                        TableStyle(
                            [
                                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F0F9FF")),
                                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#BAE6FD")),
                                ("TOPPADDING", (0, 0), (-1, -1), 5),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                            ]
                        )
                    )
                    story.append(Spacer(1, 2))
                    story.append(bluf_table)
                    story.append(Spacer(1, 4))
                    i += 1
                    continue

                # Section subheadings (Summary, Detailed Description, Background, Static Points)
                if line.startswith("**") and line.endswith("**"):
                    section_title = line.strip("*")
                    story.append(Paragraph(section_title, section_label_style))
                    i += 1
                    continue

                # Bullet points
                if line.startswith("- ") or line.startswith("* "):
                    bullet_text = line[2:].strip()
                    story.append(Paragraph(f"• {clean_markdown_to_reportlab(bullet_text)}", bullet_style))
                    i += 1
                    continue

                # Source Tag
                if line.startswith("[SOURCE:") or "[SOURCE:" in line:
                    story.append(Paragraph(line, source_tag_style))
                    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#E2E8F0"), spaceAfter=8, spaceBefore=4))
                    i += 1
                    continue

                # Regular body paragraph
                story.append(Paragraph(clean_markdown_to_reportlab(line), body_style))
                i += 1

            story.append(Spacer(1, 6))

        story.append(Spacer(1, 10))

    # Build Document
    print(f"[INFO] Compiling PDF to {output_path}...")
    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"[SUCCESS] Review PDF compiled: {output_path} ({output_path.stat().st_size / 1024:.1f} KB)")
    return output_path
