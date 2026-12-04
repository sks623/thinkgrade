import fitz

from src.video_pipeline.preparation import (
    _pdf_category_tag,
    _pdf_metrics,
    _sanitize_pdf_text,
    export_pdfs,
)


def test_pdf_math_cleanup_and_subject_tags():
    assert _sanitize_pdf_text(r"$2.46^{\circ}C$") == "2.46°C"
    assert _sanitize_pdf_text(r"$2022-23=100$") == "2022-23 = 100"
    assert _sanitize_pdf_text(r"$WSIS+20$") == "WSIS+20"
    assert _pdf_category_tag("RBI reports ₹8 Lakh Crore profit", "Chapter 2: Economy") == "BANKING & FINANCE"
    assert _pdf_category_tag("DGP appointed", "SPECIAL SUPPLEMENT: Odisha State Affairs") == "ODISHA"
    assert len(_pdf_metrics("GDP grew 7.9%, manufacturing 9.3%, exports rose 15.3%")) == 3


def test_kpi_labels_follow_the_metric_clause():
    metrics = _pdf_metrics(
        "GDP grew by 7.9%. Manufacturing grew 9.3%. Nominal GDP growth was 6.8%. "
        "- Exports rose 15.3% year-on-year, while imports were up 1.6%."
    )
    assert metrics[0]["label"] == "GDP"
    assert metrics[1]["label"] == "MANUFACTURING"
    assert metrics[2]["label"] == "NOMINAL GDP"
    assert metrics[3]["label"] == "EXPORTS"


def test_daily_pdf_design_embeds_fonts_links_contents_and_rupee(tmp_path):
    markdown = """# SwayamPrep Daily Current Affairs

**Target Edition Date:** 2026-12-01
**Covering Developments:** 2026-11-30

## Chapter 2: Economy

### RBI Announces New Facility
**BLUF:** RBI announced a ₹8 Lakh Crore facility on 30 November 2026.
**Exam Pointers:**
- RBI announced a ₹8 Lakh Crore facility for banks.
- The facility supports liquidity in the financial system.
- It was announced on 30 November 2026.

**Detailed Description:**
The facility was announced to support liquidity in the financial system.

## SPECIAL SUPPLEMENT: Odisha State Affairs

### Odisha Announces a New Portal
**BLUF:** Odisha launched a new portal for citizens.
**Exam Pointers:**
- Odisha launched the new portal.
"""
    quiz = [{
        "question_en": "Which institution announced the facility?",
        "options": {"A": "RBI", "B": "SEBI", "C": "SBI", "D": "NABARD"},
        "correct_option": "A",
        "answer_en": "RBI",
        "explanation_en": "RBI announced the facility.",
    }]
    export_pdfs(tmp_path, "2026-12-01", markdown, quiz)
    digest_path = tmp_path / "swayamprep_daily_digest_2026-12-01.pdf"
    with fitz.open(digest_path) as pdf:
        assert len(pdf) >= 3
        assert abs(pdf[0].rect.width - 595.276) < 1
        assert abs(pdf[0].rect.height - 841.89) < 1
        assert "IN THIS EDITION" in pdf[0].get_text()
        assert len(pdf[0].get_links()) >= 2
        text = "\n".join(page.get_text() for page in pdf)
        assert "₹8 Lakh Crore" in text
        assert "�" not in text and "\x00" not in text
        embedded = {font[3].split("+")[-1] for page in pdf for font in page.get_fonts(full=True)}
        assert any("NotoSans" in name for name in embedded)
        assert any("PlusJakarta" in name for name in embedded)
        national_page = next(i for i, page in enumerate(pdf) if "RBI Announces New Facility" in page.get_text())
        odisha_page = next(i for i, page in enumerate(pdf) if "Odisha Announces a New Portal" in page.get_text())
        assert "BLUF:" in pdf[national_page].get_text()
        assert "BANKING & FINANCE" in pdf[national_page].get_text()
        assert "DETAILED DESCRIPTION" in pdf[national_page].get_text()
        assert odisha_page > national_page
        assert "SPECIAL SUPPLEMENT: Odisha State Affairs" in pdf[odisha_page].get_text()
        assert "Page 1 of" in pdf[0].get_text()

    with fitz.open(tmp_path / "swayamprep_mcq_2026-12-01.pdf") as pdf:
        assert abs(pdf[0].rect.width - 595.276) < 1
        assert "Which institution announced the facility?" in pdf[0].get_text()
