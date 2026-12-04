"""Unit tests for pdf_engine.py: extraction, table parsing, guardrails, and highlighted PNG rendering."""

from __future__ import annotations

from io import BytesIO

import fitz
import pytest
from PIL import Image

from backend.app.pdf_engine import (
    PDFValidationError,
    extract_pdf,
    render_highlighted_page,
)
from backend.app.samples import ensure_sample_pdfs, list_sample_metadata, load_sample_pack
from backend.app.schemas import Verdict


@pytest.fixture(scope="module")
def sample_packs():
    return ensure_sample_pdfs(force_rebuild=True)


def test_all_three_synthetic_samples_generated_and_listed(sample_packs):
    metas = list_sample_metadata()
    ids = [m.sample_id for m in metas]
    assert ids == ["earnings_q3", "clinical_ml", "student_lease"]
    for meta in metas:
        loaded_meta, pdf_bytes = load_sample_pack(meta.sample_id)
        assert loaded_meta.sample_id == meta.sample_id
        assert len(pdf_bytes) > 5_000
        assert len(meta.summary_text) > 100


def test_earnings_pdf_text_and_table_extraction(sample_packs):
    _, pdf_bytes = load_sample_pack("earnings_q3")
    doc = extract_pdf(pdf_bytes)

    assert doc.page_count == 3
    assert not doc.is_scanned_warning
    assert "Meridian Cloud Systems" in doc.title
    page1_flat = " ".join(doc.pages[0].text.split())
    assert "18% year-over-year growth" in page1_flat
    assert "$4.2 billion" in page1_flat
    assert "\u00b7" not in doc.pages[0].text  # No Helvetica em-dash fallback artifacts

    # Page 2 must have a structured financial metrics table extracted via page.find_tables()
    page2 = doc.pages[1]
    assert len(page2.tables) >= 1
    table = page2.tables[0]
    assert table.headers == ["Financial Metric", "Q3 2026", "Q3 2025", "YoY Change"]
    flat_rows = [" ".join(r) for r in table.rows]
    assert any("Total Revenue" in r and "$4.20B" in r and "+18.0%" in r for r in flat_rows)
    assert any("Non-GAAP Gross Margin" in r and "64.2%" in r for r in flat_rows)
    assert "| Financial Metric |" in table.markdown


def test_clinical_ml_pdf_text_and_table_extraction(sample_packs):
    _, pdf_bytes = load_sample_pack("clinical_ml")
    doc = extract_pdf(pdf_bytes)

    assert doc.page_count == 3
    assert not doc.is_scanned_warning
    assert "N = 420" in doc.pages[0].text
    assert "p = 0.018" in doc.pages[0].text
    assert "statistical association rather than causal proof" in doc.pages[2].text

    page2 = doc.pages[1]
    assert len(page2.tables) >= 1
    table = page2.tables[0]
    assert table.headers == [
        "Clinical Endpoint",
        "CardioPulse-Net",
        "Standard Triage",
        "Statistical Test",
    ]
    flat_rows = [" ".join(r) for r in table.rows]
    assert any("AUROC" in r and "0.914" in r and "0.821" in r and "0.018" in r for r in flat_rows)
    assert any("4.2 hours" in r and "9.5 hours" in r for r in flat_rows)


def test_student_lease_pdf_text_and_table_extraction(sample_packs):
    _, pdf_bytes = load_sample_pack("student_lease")
    doc = extract_pdf(pdf_bytes)

    assert doc.page_count == 2
    assert not doc.is_scanned_warning
    assert "$1,350" in doc.pages[0].text
    assert "30 days" in doc.pages[0].text

    page2 = doc.pages[1]
    assert len(page2.tables) >= 1
    table = page2.tables[0]
    assert table.headers == [
        "Lease Provision",
        "Fee / Financial Term",
        "Required Notice / Grace Period",
    ]
    flat_rows = [" ".join(r) for r in table.rows]
    assert any("Late Rent Penalty" in r and "$75" in r and "3-day grace period" in r for r in flat_rows)
    assert any("Subletting" in r and "$250" in r and "60 days" in r for r in flat_rows)


def _mean_rgb_in_bbox(png_bytes: bytes, bbox: tuple[float, float, float, float], dpi: int) -> tuple[float, float, float]:
    """Compute mean RGB pixel values inside a PDF point bbox at given DPI."""
    scale = dpi / 72.0
    img = Image.open(BytesIO(png_bytes)).convert("RGB")
    x0 = max(0, int(bbox[0] * scale))
    y0 = max(0, int(bbox[1] * scale))
    x1 = min(img.width, max(x0 + 1, int(bbox[2] * scale)))
    y1 = min(img.height, max(y0 + 1, int(bbox[3] * scale)))
    crop = img.crop((x0, y0, x1, y1))
    pixels = list(crop.get_flattened_data()) if hasattr(crop, "get_flattened_data") else list(crop.getdata())
    n = max(len(pixels), 1)
    return (
        sum(p[0] for p in pixels) / n,
        sum(p[1] for p in pixels) / n,
        sum(p[2] for p in pixels) / n,
    )


def test_render_highlighted_page_applies_verdict_colors(sample_packs):
    _, pdf_bytes = load_sample_pack("earnings_q3")
    quote = "Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth"

    baseline = render_highlighted_page(pdf_bytes, page_number=1, quote=None, dpi=150)
    green_res = render_highlighted_page(
        pdf_bytes, page_number=1, quote=quote, verdict=Verdict.SUPPORTED, dpi=150
    )
    red_res = render_highlighted_page(
        pdf_bytes, page_number=1, quote=quote, verdict=Verdict.CONTRADICTED, dpi=150
    )
    amber_res = render_highlighted_page(
        pdf_bytes, page_number=1, quote=quote, verdict=Verdict.PARTIAL, dpi=150
    )
    violet_res = render_highlighted_page(
        pdf_bytes, page_number=1, quote=quote, verdict="OMISSION", dpi=150
    )

    # All renders must be valid PNGs at 150 DPI US Letter (~1275x1650)
    for res in (baseline, green_res, red_res, amber_res, violet_res):
        assert res.png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        img = Image.open(BytesIO(res.png_bytes))
        assert img.format == "PNG"
        assert img.width == res.width and img.height == res.height
        assert 1250 <= res.width <= 1300
        assert 1630 <= res.height <= 1670

    assert not baseline.highlight_applied
    assert green_res.highlight_applied and green_res.highlight_rect_count >= 1
    assert red_res.highlight_applied and red_res.highlight_rect_count >= 1
    assert amber_res.highlight_applied and amber_res.highlight_rect_count >= 1
    assert violet_res.highlight_applied and violet_res.highlight_rect_count >= 1

    # Verify visual pixel tint in the highlighted bbox matches the verdict color!
    bbox = green_res.matched_bboxes[0]
    base_rgb = _mean_rgb_in_bbox(baseline.png_bytes, bbox, dpi=150)
    green_rgb = _mean_rgb_in_bbox(green_res.png_bytes, bbox, dpi=150)
    red_rgb = _mean_rgb_in_bbox(red_res.png_bytes, bbox, dpi=150)
    amber_rgb = _mean_rgb_in_bbox(amber_res.png_bytes, bbox, dpi=150)
    violet_rgb = _mean_rgb_in_bbox(violet_res.png_bytes, bbox, dpi=150)

    # Green highlight lowers R & B relative to G compared to white background
    assert green_rgb[1] > green_rgb[0] + 15 and green_rgb[1] > green_rgb[2] + 10
    # Red highlight keeps R dominant over G & B
    assert red_rgb[0] > red_rgb[1] + 20 and red_rgb[0] > red_rgb[2] + 20
    # Amber highlight keeps R & G higher than B
    assert amber_rgb[0] > amber_rgb[2] + 20 and amber_rgb[1] > amber_rgb[2] + 10
    # Violet omission highlight keeps B dominant over G
    assert violet_rgb[2] > violet_rgb[1] + 20
    # Highlighted renders visually differ from unhighlighted baseline
    assert green_rgb != base_rgb and red_rgb != base_rgb and violet_rgb != base_rgb


def test_render_highlighted_page_handles_table_quote_and_missing_quote_gracefully(sample_packs):
    _, earnings_bytes = load_sample_pack("earnings_q3")
    # Multi-line quote with irregular whitespace, curly quotes, ellipsis, and en-dashes
    # (direct search_for returns empty -> normalized_search / word_alignment fallback fires)
    messy_multiline_quote = (
        "\u201cTotal Q3 revenue   reached $4.2 billion,\n"
        "representing   18% year\u2013over\u2013year\n"
        "growth   compared with $3.56 billion...\u201d"
    )
    multiline_res = render_highlighted_page(
        earnings_bytes,
        page_number=1,
        quote=messy_multiline_quote,
        verdict=Verdict.SUPPORTED,
        dpi=150,
    )
    assert multiline_res.highlight_applied
    assert multiline_res.highlight_rect_count >= 2
    assert multiline_res.highlight_method in ("normalized_search", "word_alignment")

    _, pdf_bytes = load_sample_pack("student_lease")

    # Quote spanning table cells (pipe-delimited) -> word_alignment fallback highlights the row
    table_res = render_highlighted_page(
        pdf_bytes,
        page_number=2,
        quote="Subletting / Assignment | $250 administrative transfer fee + approval | 60 days advance written notice",
        verdict=Verdict.CONTRADICTED,
        dpi=150,
    )
    assert table_res.highlight_applied
    assert table_res.highlight_rect_count >= 2
    assert table_res.highlight_method == "word_alignment"

    # Completely absent quote must never crash; returns clean fallback PNG
    missing_res = render_highlighted_page(
        pdf_bytes,
        page_number=2,
        quote="This fabricated sentence does not appear anywhere on this page.",
        verdict=Verdict.UNSUPPORTED,
        dpi=150,
    )
    assert not missing_res.highlight_applied
    assert missing_res.highlight_rect_count == 0
    assert missing_res.png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


def test_pdf_guardrails_size_page_limit_and_scanned_warning():
    # Empty bytes
    with pytest.raises(PDFValidationError):
        extract_pdf(b"")

    # Corrupted PDF bytes
    with pytest.raises(PDFValidationError):
        extract_pdf(b"not a real pdf document")

    # Oversized file check
    _, valid_bytes = load_sample_pack("student_lease")
    with pytest.raises(PDFValidationError, match="maximum allowed size"):
        extract_pdf(valid_bytes, max_file_bytes=1024)

    # Exceeds MAX_PAGES (31 pages > 30)
    big_doc = fitz.open()
    for i in range(31):
        p = big_doc.new_page()
        p.insert_text((72, 72), f"Synthetic page {i + 1}")
    big_bytes = big_doc.tobytes()
    big_doc.close()

    with pytest.raises(PDFValidationError, match="exceeding the MVP limit"):
        extract_pdf(big_bytes, max_pages=30)

    # Scanned / image-only PDF (zero extractable text) triggers warning gracefully
    blank_doc = fitz.open()
    blank_doc.new_page()
    blank_bytes = blank_doc.tobytes()
    blank_doc.close()

    extracted = extract_pdf(blank_bytes)
    assert extracted.is_scanned_warning is True
    assert extracted.ocr_used is False
    assert extracted.pages[0].has_extractable_text is False


def test_pdf_ocr_fallback_populates_scanned_page_text(monkeypatch):
    from backend.app import pdf_engine

    blank_doc = fitz.open()
    blank_doc.new_page()
    blank_bytes = blank_doc.tobytes()
    blank_doc.close()

    monkeypatch.setattr(
        pdf_engine,
        "_ocr_page_text",
        lambda page, dpi=200: (
            "Scanned Lease Agreement: Early termination requires $2,700 buyout "
            "and 60 days advance written notice."
        ),
    )

    extracted = extract_pdf(blank_bytes, enable_ocr=True)
    assert extracted.ocr_used is True
    assert extracted.is_scanned_warning is False
    assert extracted.pages[0].ocr_applied is True
    assert "$2,700 buyout" in extracted.pages[0].text
