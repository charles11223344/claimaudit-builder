"""PyMuPDF-based PDF text/table extractor and color-coded highlighted page PNG renderer."""

from __future__ import annotations

import os
import re
import shutil
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional

import pymupdf as fitz  # PyMuPDF

from .config import settings
from .schemas import ExtractedDocument, ExtractedPage, ExtractedTable, Verdict


class PDFValidationError(ValueError):
    """Raised when an uploaded PDF fails size, page count, or format guardrails."""


# RGB tuples in [0.0, 1.0] for PyMuPDF highlight annotations
VERDICT_HIGHLIGHT_COLORS: dict[Verdict, tuple[float, float, float]] = {
    Verdict.SUPPORTED: (0.13, 0.77, 0.37),      # Emerald green
    Verdict.CONTRADICTED: (0.94, 0.27, 0.27),   # Crimson red
    Verdict.PARTIAL: (0.96, 0.62, 0.04),        # Warm amber
    Verdict.UNSUPPORTED: (0.58, 0.64, 0.72),    # Neutral slate
    Verdict.OPINION: (0.58, 0.64, 0.72),        # Neutral slate
}

OMISSION_HIGHLIGHT_COLOR: tuple[float, float, float] = (0.55, 0.36, 0.96)  # Violet


@dataclass(frozen=True)
class RenderedPageResult:
    """Result of rendering a PDF page to PNG with optional evidence highlighting."""

    png_bytes: bytes
    page_number: int
    width: int
    height: int
    highlight_applied: bool
    highlight_rect_count: int
    highlight_method: str
    matched_bboxes: tuple[tuple[float, float, float, float], ...]


def _clean_cell(cell: object) -> str:
    if cell is None:
        return ""
    text = str(cell)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _table_to_markdown(headers: list[str], rows: list[list[str]]) -> str:
    if not headers and not rows:
        return ""
    col_count = max(
        len(headers),
        max((len(r) for r in rows), default=0),
    )
    if col_count == 0:
        return ""

    norm_headers = headers + [""] * (col_count - len(headers))
    lines = [
        "| " + " | ".join(norm_headers) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for row in rows:
        padded = row + [""] * (col_count - len(row))
        lines.append("| " + " | ".join(padded) + " |")
    return "\n".join(lines)


def _table_to_searchable_lines(headers: list[str], rows: list[list[str]]) -> str:
    """Create readable row summaries so table quotes verify cleanly."""
    lines: list[str] = []
    if headers:
        lines.append(" ".join(h for h in headers if h))
    for row in rows:
        non_empty = [c for c in row if c]
        if not non_empty:
            continue
        lines.append(" ".join(non_empty))
        if headers and len(headers) == len(row):
            pairs = [
                f"{h}: {v}"
                for h, v in zip(headers, row)
                if h and v
            ]
            if pairs:
                lines.append("; ".join(pairs))
    return "\n".join(lines)


def _extract_tables_from_page(page: fitz.Page, page_number: int) -> list[ExtractedTable]:
    tables: list[ExtractedTable] = []
    try:
        finder = page.find_tables()
    except Exception:
        return tables

    if not finder or not finder.tables:
        return tables

    for idx, table in enumerate(finder.tables):
        try:
            raw_rows = table.extract()
        except Exception:
            continue
        if not raw_rows:
            continue

        cleaned_rows = [
            [_clean_cell(cell) for cell in row]
            for row in raw_rows
        ]
        # Drop completely blank rows
        cleaned_rows = [r for r in cleaned_rows if any(cell for cell in r)]
        if len(cleaned_rows) < 2:
            continue

        max_cols = max(len(r) for r in cleaned_rows)
        if max_cols < 2:
            continue

        headers = cleaned_rows[0]
        body_rows = cleaned_rows[1:]
        markdown = _table_to_markdown(headers, body_rows)
        bbox = tuple(float(v) for v in table.bbox) if table.bbox else (0.0, 0.0, 0.0, 0.0)
        tables.append(
            ExtractedTable(
                page_number=page_number,
                table_index=idx,
                headers=headers,
                rows=body_rows,
                markdown=markdown,
                bbox=(bbox[0], bbox[1], bbox[2], bbox[3]),
            )
        )
    return tables


def _derive_document_title(
    doc: fitz.Document,
    pages: list[ExtractedPage],
    fallback_title: Optional[str] = None,
) -> str:
    meta_title = (doc.metadata or {}).get("title") or ""
    meta_title = re.sub(r"\s+", " ", meta_title).strip()
    if meta_title and len(meta_title) >= 3 and meta_title.lower() not in {"untitled", "document"}:
        return meta_title

    if pages:
        for line in pages[0].text.splitlines():
            candidate = re.sub(r"\s+", " ", line).strip()
            if 5 <= len(candidate) <= 140:
                return candidate

    if fallback_title:
        return fallback_title
    return "Uploaded PDF Document"


def validate_pdf_bytes(
    pdf_bytes: bytes,
    max_file_bytes: Optional[int] = None,
    max_pages: Optional[int] = None,
) -> fitz.Document:
    """Validate byte size, PDF header/parseability, and page count guardrail."""
    limit_bytes = max_file_bytes if max_file_bytes is not None else settings.max_file_bytes
    limit_pages = max_pages if max_pages is not None else settings.max_pages

    if not pdf_bytes:
        raise PDFValidationError("Uploaded PDF file is empty.")
    if len(pdf_bytes) > limit_bytes:
        limit_mb = limit_bytes / (1024 * 1024)
        raise PDFValidationError(
            f"PDF exceeds maximum allowed size of {limit_mb:.0f} MB."
        )

    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PDFValidationError(f"Could not parse PDF file: {exc}") from exc

    if doc.page_count < 1:
        doc.close()
        raise PDFValidationError("PDF contains zero pages.")
    if doc.page_count > limit_pages:
        count = doc.page_count
        doc.close()
        raise PDFValidationError(
            f"PDF has {count} pages, exceeding the MVP limit of {limit_pages} pages."
        )
    return doc


def is_ocr_available() -> bool:
    """Return True if Tesseract OCR binary is installed for PyMuPDF OCR fallback."""
    if not hasattr(fitz.Page, "get_textpage_ocr"):
        return False
    return bool(shutil.which("tesseract") or os.environ.get("TESSDATA_PREFIX"))


def _ocr_page_text(page: fitz.Page, dpi: int = 200) -> str:
    """Run PyMuPDF's built-in Tesseract OCR on a scanned page if available."""
    if not is_ocr_available():
        return ""
    try:
        tp = page.get_textpage_ocr(flags=0, language="eng", dpi=dpi, full=True)
        return (page.get_text("text", textpage=tp) or "").replace("\r\n", "\n").strip()
    except Exception:
        return ""


def extract_pdf(
    pdf_bytes: bytes,
    fallback_title: Optional[str] = None,
    max_file_bytes: Optional[int] = None,
    max_pages: Optional[int] = None,
    enable_ocr: bool = True,
) -> ExtractedDocument:
    """Extract per-page text and structured tables from a PDF using PyMuPDF (with optional OCR)."""
    doc = validate_pdf_bytes(
        pdf_bytes=pdf_bytes,
        max_file_bytes=max_file_bytes,
        max_pages=max_pages,
    )
    try:
        pages: list[ExtractedPage] = []
        total_chars = 0
        ocr_used = False

        for idx in range(doc.page_count):
            page = doc.load_page(idx)
            page_num = idx + 1
            raw_text = page.get_text("text") or ""
            raw_text = raw_text.replace("\r\n", "\n").strip()

            tables = _extract_tables_from_page(page, page_num)
            char_count = len(re.sub(r"\s+", "", raw_text))
            page_ocr_applied = False

            # Automatic OCR fallback for scanned / image-only pages when Tesseract is available
            if enable_ocr and char_count < 15 and not tables:
                ocr_text = _ocr_page_text(page)
                ocr_chars = len(re.sub(r"\s+", "", ocr_text))
                if ocr_chars >= 15:
                    raw_text = ocr_text
                    char_count = ocr_chars
                    page_ocr_applied = True
                    ocr_used = True

            combined_parts = [raw_text] if raw_text else []
            for tbl in tables:
                table_block = (
                    f"\n[Table {tbl.table_index + 1} on Page {page_num}]\n"
                    f"{tbl.markdown}\n"
                    f"{_table_to_searchable_lines(tbl.headers, tbl.rows)}"
                )
                combined_parts.append(table_block)
            combined_text = "\n\n".join(part for part in combined_parts if part).strip()

            total_chars += char_count
            has_text = char_count >= 15 or bool(tables)

            rect = page.rect
            pages.append(
                ExtractedPage(
                    page_number=page_num,
                    text=raw_text,
                    tables=tables,
                    combined_text=combined_text,
                    width=float(rect.width),
                    height=float(rect.height),
                    char_count=char_count,
                    has_extractable_text=has_text,
                    ocr_applied=page_ocr_applied,
                )
            )

        title = _derive_document_title(doc, pages, fallback_title=fallback_title)
        avg_chars = total_chars / max(len(pages), 1)
        has_any_table = any(p.tables for p in pages)
        is_scanned_warning = (total_chars < 50 or avg_chars < 20) and not has_any_table

        return ExtractedDocument(
            title=title,
            page_count=len(pages),
            pages=pages,
            total_chars=total_chars,
            is_scanned_warning=is_scanned_warning,
            ocr_used=ocr_used,
        )
    finally:
        doc.close()


def _normalize_search_quote(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    replacements = {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = re.sub(r"\s+", " ", text).strip()
    text = text.strip('"\' .…')
    return text


def _normalize_word_token(token: str) -> str:
    token = unicodedata.normalize("NFKC", token).lower()
    token = re.sub(r"[^a-z0-9%$.,/\-+]", "", token)
    token = token.strip(".,;:!?\"'()[]{}")
    return token


def _dedupe_rects(rects: Iterable[fitz.Rect]) -> list[fitz.Rect]:
    unique: list[fitz.Rect] = []
    for rect in rects:
        if rect.is_empty or rect.width <= 0 or rect.height <= 0:
            continue
        is_dup = False
        for existing in unique:
            intersection = rect & existing
            if not intersection.is_empty:
                overlap_ratio = intersection.get_area() / max(
                    min(rect.get_area(), existing.get_area()), 1e-6
                )
                if overlap_ratio > 0.85:
                    is_dup = True
                    break
        if not is_dup:
            unique.append(rect)
    return unique


def _search_by_word_alignment(page: fitz.Page, quote: str) -> list[fitz.Rect]:
    """Fallback alignment against page word boxes when quotes wrap lines or tables."""
    quote_tokens = [
        _normalize_word_token(tok)
        for tok in quote.split()
        if _normalize_word_token(tok)
    ]
    if len(quote_tokens) < 2:
        return []

    raw_words = page.get_text("words") or []
    if not raw_words:
        return []

    # Sort words by reading order (block, line, word index)
    raw_words.sort(key=lambda w: (w[5], w[6], w[7]))
    page_tokens = [_normalize_word_token(w[4]) for w in raw_words]

    q_len = len(quote_tokens)
    p_len = len(page_tokens)
    if p_len == 0:
        return []

    best_score = 0.0
    best_span: Optional[tuple[int, int]] = None

    # Allow slight length variance for split hyphenated tokens or punctuation
    min_win = max(1, int(q_len * 0.75))
    max_win = min(p_len, max(q_len, int(q_len * 1.25) + 2))

    # Fast anchor positions where first or second quote token appears
    anchor_tokens = set(quote_tokens[: min(3, q_len)])
    candidate_starts = [
        i for i, tok in enumerate(page_tokens) if tok in anchor_tokens
    ]
    if not candidate_starts:
        candidate_starts = list(range(0, p_len))

    quote_set = set(quote_tokens)
    for start in candidate_starts:
        for win in (q_len, min_win, max_win):
            end = min(p_len, start + win)
            if end <= start:
                continue
            window_tokens = page_tokens[start:end]
            # Sequential overlap ratio
            qi = 0
            matched_seq = 0
            for wt in window_tokens:
                if not wt:
                    continue
                if qi < q_len and wt == quote_tokens[qi]:
                    matched_seq += 1
                    qi += 1
                elif wt in quote_set:
                    # Look ahead slightly in quote_tokens
                    for look in range(qi + 1, min(q_len, qi + 4)):
                        if wt == quote_tokens[look]:
                            matched_seq += 1
                            qi = look + 1
                            break
            score = matched_seq / q_len
            if score > best_score:
                best_score = score
                best_span = (start, end)

    if best_score < 0.75 or best_span is None:
        return []

    start, end = best_span
    selected_words = raw_words[start:end]
    # Group adjacent words on the same line (similar y0/y1) into clean line rects
    line_rects: list[fitz.Rect] = []
    current_rect: Optional[fitz.Rect] = None
    for w in selected_words:
        w_rect = fitz.Rect(w[0], w[1], w[2], w[3])
        if current_rect is None:
            current_rect = w_rect
            continue
        same_line = abs(w_rect.y0 - current_rect.y0) <= max(4.0, current_rect.height * 0.6)
        close_x = (w_rect.x0 - current_rect.x1) <= 40.0
        if same_line and close_x:
            current_rect |= w_rect
        else:
            line_rects.append(current_rect)
            current_rect = w_rect
    if current_rect is not None:
        line_rects.append(current_rect)
    return _dedupe_rects(line_rects)


def _find_highlight_rects(page: fitz.Page, quote: str) -> tuple[list[fitz.Rect], str]:
    """Locate highlight bounding boxes using progressive search fallbacks."""
    if not quote or not quote.strip():
        return [], "none"

    search_flags = fitz.TEXT_DEHYPHENATE | fitz.TEXT_PRESERVE_WHITESPACE

    # Tier 1: Direct exact search via PyMuPDF
    raw_clean = quote.strip()
    rects = page.search_for(raw_clean, flags=search_flags)
    if rects:
        return _dedupe_rects(rects), "exact_search"

    # Tier 2: Normalized quote search (smart quotes, dashes, whitespace)
    normalized = _normalize_search_quote(raw_clean)
    if normalized and normalized != raw_clean:
        rects = page.search_for(normalized, flags=search_flags)
        if rects:
            return _dedupe_rects(rects), "normalized_search"

    # Tier 3: Word-level sequence alignment across wrapped lines / table rows
    # (strip table pipe separators so table-row quotes align cleanly to the exact row)
    cleaned_for_align = re.sub(r"\s*\|\s*", " ", normalized)
    aligned_rects = _search_by_word_alignment(page, cleaned_for_align)
    if aligned_rects:
        return aligned_rects, "word_alignment"

    # Tier 4: Pipe / clause / sentence chunk search (multi-column / complex layout fallback)
    raw_segments = re.split(r"[|;\n]+|\.\s+", normalized)
    segment_rects: list[fitz.Rect] = []
    for seg in raw_segments:
        seg = seg.strip(" -–—.,;:")
        if len(seg) < 6:
            continue
        found = page.search_for(seg, flags=search_flags)
        if found:
            segment_rects.extend(found)
    if segment_rects:
        return _dedupe_rects(segment_rects), "segment_search"

    # Tier 5: Sliding n-gram anchor fallback for partial visual anchoring
    words = normalized.split()
    if len(words) >= 5:
        chunk_rects: list[fitz.Rect] = []
        step = max(3, len(words) // 3)
        for i in range(0, len(words), step):
            chunk = " ".join(words[i : i + 5])
            if len(chunk) < 10:
                continue
            found = page.search_for(chunk, flags=search_flags)
            if found:
                chunk_rects.extend(found)
        if chunk_rects:
            return _dedupe_rects(chunk_rects), "ngram_search"

    # Tier 6: OCR textpage fallback for scanned image-only pages when Tesseract is installed
    if len(re.sub(r"\s+", "", page.get_text("text") or "")) < 15 and is_ocr_available():
        try:
            tp = page.get_textpage_ocr(flags=0, language="eng", dpi=200, full=True)
            rects = page.search_for(normalized or raw_clean, flags=search_flags, textpage=tp)
            if rects:
                return _dedupe_rects(rects), "ocr_search"
        except Exception:
            pass

    return [], "fallback_none"


def _resolve_verdict_color(verdict: Verdict | str | None) -> tuple[float, float, float]:
    if isinstance(verdict, Verdict):
        return VERDICT_HIGHLIGHT_COLORS.get(verdict, (0.96, 0.62, 0.04))
    if isinstance(verdict, str):
        upper = verdict.upper()
        if upper == "OMISSION":
            return OMISSION_HIGHLIGHT_COLOR
        try:
            v = Verdict(upper)
            return VERDICT_HIGHLIGHT_COLORS[v]
        except ValueError:
            pass
    return (0.96, 0.62, 0.04)


def render_highlighted_page(
    pdf_bytes: bytes,
    page_number: int,
    quote: Optional[str] = None,
    verdict: Verdict | str | None = None,
    dpi: Optional[int] = None,
) -> RenderedPageResult:
    """Render a 1-indexed PDF page to crisp PNG with verdict-colored quote highlights."""
    render_dpi = dpi if dpi is not None else settings.render_dpi
    doc = validate_pdf_bytes(pdf_bytes)
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise ValueError(
                f"Page {page_number} out of range for document with {doc.page_count} pages."
            )

        page = doc.load_page(page_number - 1)
        rects: list[fitz.Rect] = []
        method = "none"

        if quote and quote.strip():
            rects, method = _find_highlight_rects(page, quote)
            if rects:
                color = _resolve_verdict_color(verdict)
                for rect in rects:
                    # Slight vertical/horizontal padding for crisp readability
                    padded = fitz.Rect(
                        max(0.0, rect.x0 - 1.5),
                        max(0.0, rect.y0 - 1.0),
                        min(page.rect.width, rect.x1 + 1.5),
                        min(page.rect.height, rect.y1 + 1.0),
                    )
                    annot = page.add_highlight_annot(padded)
                    annot.set_colors(stroke=color)
                    annot.set_opacity(0.45)
                    annot.update()

                    # Subtle colored accent bar on left margin of the highlight for quick scanning
                    bar_rect = fitz.Rect(
                        max(0.0, padded.x0 - 3.0),
                        padded.y0,
                        padded.x0,
                        padded.y1,
                    )
                    page.draw_rect(
                        bar_rect,
                        color=color,
                        fill=color,
                        width=0.5,
                        overlay=True,
                    )

        pix = page.get_pixmap(dpi=render_dpi, alpha=False)
        png_bytes = pix.tobytes("png")
        bboxes = tuple((float(r.x0), float(r.y0), float(r.x1), float(r.y1)) for r in rects)
        return RenderedPageResult(
            png_bytes=png_bytes,
            page_number=page_number,
            width=int(pix.width),
            height=int(pix.height),
            highlight_applied=bool(rects),
            highlight_rect_count=len(rects),
            highlight_method=method,
            matched_bboxes=bboxes,
        )
    finally:
        doc.close()
