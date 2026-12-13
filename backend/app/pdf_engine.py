"""PyMuPDF-based PDF text/table extractor and color-coded highlighted page PNG renderer."""

from __future__ import annotations

import base64
import io
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable, Optional

import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageOps, UnidentifiedImageError
from rapidfuzz import fuzz

# Guard against decompression-bomb images exhausting 1 GiB container RAM (36 MP ceiling)
Image.MAX_IMAGE_PIXELS = 36_000_000

from .config import settings
from .schemas import (
    AuditResponse,
    ExtractedDocument,
    ExtractedPage,
    ExtractedTable,
    Verdict,
)


SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
)
MAX_PHOTO_PAGES: int = 12


class PDFValidationError(ValueError):
    """Raised when an uploaded PDF fails size, page count, or format guardrails."""


# RGB tuples in [0.0, 1.0] for PyMuPDF highlight annotations
VERDICT_HIGHLIGHT_COLORS: dict[Verdict, tuple[float, float, float]] = {
    Verdict.SUPPORTED: (0.13, 0.77, 0.37),      # Emerald green
    Verdict.CONTRADICTED: (0.94, 0.27, 0.27),   # Crimson red
    Verdict.PARTIAL: (0.96, 0.62, 0.04),        # Warm amber
    Verdict.UNSUPPORTED: (0.58, 0.64, 0.72),    # Neutral slate
    Verdict.NEEDS_REVIEW: (0.96, 0.62, 0.04),    # Warm amber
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
            f"PDF has {count} pages, exceeding the MVP limit of {limit_pages} pages. "
            f"Select a page range (e.g. 1-{limit_pages}) to audit a section."
        )
    return doc


def _format_compact_page_range(pages_1based: list[int]) -> str:
    """Format sorted unique 1-based page numbers like [1,2,3,7,9,10] -> '1-3, 7, 9-10'."""
    if not pages_1based:
        return ""
    ranges: list[str] = []
    start = prev = pages_1based[0]
    for p in pages_1based[1:]:
        if p == prev + 1:
            prev = p
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = p
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(ranges)


def parse_page_range(spec: str, total_pages: int, max_pages: int) -> tuple[list[int], str]:
    """Parse a 1-based inclusive page range string (e.g. '1-20', '5-10, 15, 22-25').

    Returns (sorted_unique_1based_pages, normalized_label).
    """
    cleaned = re.sub(r"\s+", "", (spec or "").replace("–", "-").replace("—", "-").replace("，", ","))
    if not cleaned:
        raise PDFValidationError("Page range cannot be empty.")

    selected: set[int] = set()
    for part in cleaned.split(","):
        if not part:
            raise PDFValidationError(
                f"Invalid page range '{spec}'. Use formats like '1-30' or '1-5, 10-15'."
            )
        if "-" in part:
            pieces = part.split("-")
            if len(pieces) != 2 or (not pieces[0] and not pieces[1]):
                raise PDFValidationError(
                    f"Invalid page range segment '{part}'. Use formats like '1-30' or '10-25'."
                )
            try:
                start = int(pieces[0]) if pieces[0] else 1
                end = int(pieces[1]) if pieces[1] else total_pages
            except ValueError as exc:
                raise PDFValidationError(
                    f"Invalid page number in '{part}'. Only positive integers are allowed."
                ) from exc
            if start < 1 or end < 1 or start > end:
                raise PDFValidationError(
                    f"Invalid page range '{part}': start page must be >= 1 and <= end page."
                )
            if start > total_pages:
                raise PDFValidationError(
                    f"Page {start} is out of bounds (PDF has {total_pages} pages)."
                )
            clamped_end = min(end, total_pages)
            if end > total_pages and clamped_end < start:
                raise PDFValidationError(
                    f"Page range '{part}' exceeds PDF length ({total_pages} pages)."
                )
            if (clamped_end - start + 1) > max_pages:
                raise PDFValidationError(
                    f"Selected page range exceeds the maximum of {max_pages} pages per audit."
                )
            selected.update(range(start, clamped_end + 1))
        else:
            try:
                page_num = int(part)
            except ValueError as exc:
                raise PDFValidationError(
                    f"Invalid page number '{part}'. Use formats like '1-30' or '1, 4, 8-12'."
                ) from exc
            if page_num < 1 or page_num > total_pages:
                raise PDFValidationError(
                    f"Page {page_num} is out of bounds (PDF has {total_pages} pages)."
                )
            selected.add(page_num)

        if len(selected) > max_pages:
            raise PDFValidationError(
                f"Selected more than {max_pages} pages. Choose up to {max_pages} pages per audit."
            )

    if not selected:
        raise PDFValidationError("No pages matched the requested range.")
    ordered = sorted(selected)
    return ordered, _format_compact_page_range(ordered)


def slice_pdf_pages(
    pdf_bytes: bytes,
    page_range: Optional[str],
    max_pages: Optional[int] = None,
    max_file_bytes: Optional[int] = None,
) -> tuple[bytes, Optional[int], Optional[str]]:
    """Optionally slice a PDF to the requested 1-based page_range.

    Returns (resulting_pdf_bytes, original_page_count_if_sliced, normalized_range_label).
    """
    spec = (page_range or "").strip()
    if not spec:
        return pdf_bytes, None, None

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
        src = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PDFValidationError(f"Could not parse PDF file: {exc}") from exc

    try:
        total_pages = src.page_count
        if total_pages < 1:
            raise PDFValidationError("PDF contains zero pages.")
        ordered, label = parse_page_range(spec, total_pages=total_pages, max_pages=limit_pages)
        if len(ordered) == total_pages and ordered == list(range(1, total_pages + 1)):
            return pdf_bytes, None, None

        out = fitz.open()
        try:
            meta = src.metadata or {}
            if meta:
                out.set_metadata(meta)
            # Group contiguous pages for efficient lossless insertion
            run_start = run_prev = ordered[0]
            for p in ordered[1:]:
                if p == run_prev + 1:
                    run_prev = p
                else:
                    out.insert_pdf(src, from_page=run_start - 1, to_page=run_prev - 1)
                    run_start = run_prev = p
            out.insert_pdf(src, from_page=run_start - 1, to_page=run_prev - 1)
            sliced_bytes = out.tobytes(deflate=True)
        finally:
            out.close()
        return sliced_bytes, total_pages, label
    finally:
        src.close()


def is_supported_image_filename(filename: str) -> bool:
    """Return True if filename has a supported camera/photo image extension."""
    cleaned = (filename or "").strip().lower()
    return any(cleaned.endswith(ext) for ext in SUPPORTED_IMAGE_EXTENSIONS)


def images_to_pdf_bytes(
    image_payloads: list[bytes],
    max_pages: int = MAX_PHOTO_PAGES,
    max_dimension: int = 2000,
    jpeg_quality: int = 86,
) -> bytes:
    """Normalize (EXIF rotate + flatten + resize) 1+ phone photos into a multi-page PDF."""
    if not image_payloads:
        raise PDFValidationError("No image files were provided.")
    if len(image_payloads) > max_pages:
        raise PDFValidationError(
            f"Too many photos ({len(image_payloads)}). Maximum allowed is {max_pages} photo pages per audit."
        )

    out_doc = fitz.open()
    try:
        for idx, raw_bytes in enumerate(image_payloads, start=1):
            if not raw_bytes:
                raise PDFValidationError(f"Photo page {idx} is empty.")
            try:
                with Image.open(io.BytesIO(raw_bytes)) as img:
                    img = ImageOps.exif_transpose(img)
                    if img.mode in ("RGBA", "LA") or (
                        img.mode == "P" and "transparency" in img.info
                    ):
                        rgba = img.convert("RGBA")
                        canvas = Image.new("RGB", rgba.size, (255, 255, 255))
                        canvas.paste(rgba, mask=rgba.split()[-1])
                        rgb = canvas
                    elif img.mode != "RGB":
                        rgb = img.convert("RGB")
                    else:
                        rgb = img.copy()
            except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
                if isinstance(exc, Image.DecompressionBombError):
                    raise PDFValidationError(
                        f"Photo page {idx} resolution is too large to process safely (max 36 megapixels)."
                    ) from exc
                raise PDFValidationError(
                    f"Photo page {idx} is not a valid JPG, PNG, or WebP image."
                ) from exc

            width, height = rgb.size
            if width < 16 or height < 16:
                raise PDFValidationError(
                    f"Photo page {idx} is too small ({width}x{height}px)."
                )

            longest = max(width, height)
            if longest > max_dimension:
                scale = max_dimension / float(longest)
                new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
                rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)
                width, height = rgb.size

            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
            jpeg_bytes = buf.getvalue()

            # Fit into US-Letter-scaled PDF points while preserving exact aspect ratio
            page_w = 612.0
            page_h = round(page_w * (height / float(width)), 2)
            # Cap extreme panoramic aspect ratios smoothly
            if page_h > 1400.0:
                page_h = 1400.0
                page_w = round(page_h * (width / float(height)), 2)

            page = out_doc.new_page(width=page_w, height=page_h)
            page.insert_image(page.rect, stream=jpeg_bytes)

        return out_doc.tobytes(deflate=True)
    finally:
        out_doc.close()


def is_ocr_text_low_quality(text: str) -> bool:
    """Heuristic detecting sparse, blurry, garbled, or non-Latin Tesseract output."""
    cleaned = (text or "").strip()
    non_ws = re.sub(r"\s+", "", cleaned)
    if len(non_ws) < 60:
        return True

    # Count normal alphanumeric, CJK characters, and common document punctuation
    good_chars = sum(
        1
        for ch in non_ws
        if ch.isalnum() or ch in ".,;:$€£¥%()/-+#@&'\"!?|[]"
    )
    if (good_chars / len(non_ws)) < 0.72:
        return True

    # Strong alphanumeric + CJK core ratio catches symbol soup (e.g. `| ~ ^ ; _ !`)
    alnum_chars = sum(1 for ch in non_ws if ch.isalnum())
    if (alnum_chars / len(non_ws)) < 0.58:
        return True

    tokens = [t for t in re.split(r"\s+", cleaned) if t]
    if len(tokens) >= 12:
        single_char_ratio = sum(1 for t in tokens if len(t) == 1 and not t.isdigit()) / len(tokens)
        if single_char_ratio > 0.35:
            return True

    return False


def render_page_jpeg_base64(
    pdf_bytes: bytes,
    page_number: int,
    max_dim: int = 1600,
    quality: int = 84,
) -> str:
    """Render a 1-indexed PDF page to a compact base64 JPEG string for Vision OCR."""
    doc = validate_pdf_bytes(pdf_bytes)
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise ValueError(f"Page {page_number} out of range.")
        page = doc.load_page(page_number - 1)
        rect = page.rect
        longest_pt = max(rect.width, rect.height, 1.0)
        zoom = min(2.4, max(1.0, max_dim / longest_pt))
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if max(img.size) > max_dim:
            scale = max_dim / float(max(img.size))
            img = img.resize(
                (max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                Image.Resampling.LANCZOS,
            )
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    finally:
        doc.close()


def is_ocr_available() -> bool:
    """Return True if Tesseract OCR binary is installed for PyMuPDF OCR fallback."""
    if not hasattr(fitz.Page, "get_textpage_ocr"):
        return False
    return bool(shutil.which("tesseract") or os.environ.get("TESSDATA_PREFIX"))


@lru_cache(maxsize=1)
def get_ocr_language_string() -> str:
    """Return installed Tesseract language string (prefers chi_sim+eng when available)."""
    tess = shutil.which("tesseract")
    if tess:
        try:
            proc = subprocess.run(
                [tess, "--list-langs"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            langs = {line.strip() for line in (proc.stdout + "\n" + proc.stderr).splitlines()}
            if "chi_sim" in langs and "eng" in langs:
                return "eng+chi_sim"
            if "chi_sim" in langs:
                return "chi_sim"
        except Exception:
            pass
    return "eng"


def _ocr_page_text(page: fitz.Page, dpi: int = 200) -> str:
    """Run PyMuPDF's built-in Tesseract OCR on a scanned page if available."""
    if not is_ocr_available():
        return ""
    lang = get_ocr_language_string()
    try:
        tp = page.get_textpage_ocr(flags=0, language=lang, dpi=dpi, full=True)
        return (page.get_text("text", textpage=tp) or "").replace("\r\n", "\n").strip()
    except Exception:
        if lang != "eng":
            try:
                tp = page.get_textpage_ocr(flags=0, language="eng", dpi=dpi, full=True)
                return (page.get_text("text", textpage=tp) or "").replace("\r\n", "\n").strip()
            except Exception:
                return ""
        return ""


def extract_pdf(
    pdf_bytes: bytes,
    fallback_title: Optional[str] = None,
    max_file_bytes: Optional[int] = None,
    max_pages: Optional[int] = None,
    enable_ocr: bool = True,
    max_ocr_pages: int = MAX_PHOTO_PAGES,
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
        ocr_pages_run = 0

        for idx in range(doc.page_count):
            page = doc.load_page(idx)
            page_num = idx + 1
            raw_text = page.get_text("text") or ""
            raw_text = raw_text.replace("\r\n", "\n").strip()

            tables = _extract_tables_from_page(page, page_num)
            char_count = len(re.sub(r"\s+", "", raw_text))
            page_ocr_applied = False

            # Automatic OCR fallback for scanned / image-only pages when Tesseract is available
            # Capped at max_ocr_pages to prevent CPU DoS on crafted multi-page blank-image PDFs
            if enable_ocr and char_count < 15 and not tables and ocr_pages_run < max_ocr_pages:
                ocr_pages_run += 1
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


def _tokens_match(wt: str, qt: str, allow_fuzzy: bool = False) -> bool:
    if wt == qt:
        return True
    if not allow_fuzzy or not wt or not qt:
        return False
    if len(wt) < 3 or len(qt) < 3:
        return False
    return fuzz.ratio(wt, qt) >= 78.0


def _search_by_word_alignment(
    page: fitz.Page,
    quote: str,
    textpage: Any = None,
    min_score: float = 0.75,
    allow_fuzzy: bool = False,
) -> list[fitz.Rect]:
    """Fallback alignment against page word boxes when quotes wrap lines, tables, or OCR."""
    quote_tokens = [
        _normalize_word_token(tok)
        for tok in quote.split()
        if _normalize_word_token(tok)
    ]
    if len(quote_tokens) < 2:
        return []

    raw_words = (
        page.get_text("words", textpage=textpage)
        if textpage is not None
        else page.get_text("words")
    ) or []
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
    anchor_tokens = quote_tokens[: min(3, q_len)]
    anchor_set = set(anchor_tokens)
    candidate_starts = [
        i
        for i, tok in enumerate(page_tokens)
        if tok in anchor_set
        or (allow_fuzzy and any(_tokens_match(tok, at, True) for at in anchor_tokens))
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
                if qi < q_len and _tokens_match(wt, quote_tokens[qi], allow_fuzzy):
                    matched_seq += 1
                    qi += 1
                elif wt in quote_set or allow_fuzzy:
                    # Look ahead slightly in quote_tokens
                    for look in range(qi + 1, min(q_len, qi + 4)):
                        if _tokens_match(wt, quote_tokens[look], allow_fuzzy):
                            matched_seq += 1
                            qi = look + 1
                            break
            score = matched_seq / q_len
            if score > best_score:
                best_score = score
                best_span = (start, end)

    if best_score < min_score or best_span is None:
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

    # Tier 6: OCR textpage fallback for scanned / photographed pages when Tesseract is installed
    if len(re.sub(r"\s+", "", page.get_text("text") or "")) < 15 and is_ocr_available():
        try:
            ocr_lang = get_ocr_language_string()
            tp = page.get_textpage_ocr(flags=0, language=ocr_lang, dpi=200, full=True)
            rects = page.search_for(normalized or raw_clean, flags=search_flags, textpage=tp)
            if rects:
                return _dedupe_rects(rects), "ocr_search"

            # Fuzzy word alignment bridges minor OCR typos between Vision OCR quotes and Tesseract boxes
            ocr_aligned = _search_by_word_alignment(
                page,
                cleaned_for_align,
                textpage=tp,
                min_score=0.60,
                allow_fuzzy=True,
            )
            if ocr_aligned:
                return ocr_aligned, "ocr_word_alignment"

            # Shorter clause/segment fallback on OCR textpage
            ocr_seg_rects: list[fitz.Rect] = []
            for seg in raw_segments:
                seg = seg.strip(" -–—.,;:")
                if len(seg) < 6:
                    continue
                found = page.search_for(seg, flags=search_flags, textpage=tp)
                if found:
                    ocr_seg_rects.extend(found)
            if ocr_seg_rects:
                return _dedupe_rects(ocr_seg_rects), "ocr_segment_search"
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
        if upper == "ASK":
            return (0.0, 0.44, 0.89)  # Apple Blue for Ask & Verify citations
        if upper == "DIFF_V1":
            return (0.94, 0.27, 0.27)  # Crimson for v1 original / removed clauses
        if upper == "DIFF_V2":
            return (0.13, 0.77, 0.37)  # Emerald for v2 revised / added clauses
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


def _safe_ascii_line(text: str, max_len: int = 180) -> str:
    """Keep PDF cover text clean for Base-14 fonts while stripping control chars."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    cleaned = cleaned.replace("\u2014", "-").replace("\u2013", "-").replace("\u2192", "->")
    cleaned = cleaned.replace("\u2018", "'").replace("\u2019", "'")
    cleaned = cleaned.replace("\u201c", '"').replace("\u201d", '"')
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def export_annotated_pdf(pdf_bytes: bytes, audit: AuditResponse) -> bytes:
    """Build a downloadable PDF with an executive Trust Score cover page + native highlight/comment annotations."""
    src_doc = validate_pdf_bytes(pdf_bytes)
    try:
        # 1. Add native PDF highlight annotations + hover popup notes on every verified claim & omission
        for claim in audit.claims:
            if (
                not claim.citation_verified
                or not claim.evidence_quote
                or claim.page_number is None
                or claim.page_number < 1
                or claim.page_number > src_doc.page_count
            ):
                continue
            page = src_doc.load_page(claim.page_number - 1)
            rects, _ = _find_highlight_rects(page, claim.evidence_quote)
            if not rects:
                continue
            color = _resolve_verdict_color(claim.verdict)
            note_lines = [f"[{claim.id.upper()}] {claim.verdict.value}: {claim.claim_text}"]
            if claim.claimed_value and claim.source_value and claim.verdict != Verdict.SUPPORTED:
                note_lines.append(f"Claimed: {claim.claimed_value} -> Source: {claim.source_value}")
            if claim.explanation:
                note_lines.append(claim.explanation)
            comment_body = "\n".join(note_lines)

            for idx, rect in enumerate(rects):
                padded = fitz.Rect(
                    max(0.0, rect.x0 - 1.5),
                    max(0.0, rect.y0 - 1.0),
                    min(page.rect.width, rect.x1 + 1.5),
                    min(page.rect.height, rect.y1 + 1.0),
                )
                annot = page.add_highlight_annot(padded)
                annot.set_colors(stroke=color)
                annot.set_opacity(0.42)
                if idx == 0:
                    annot.set_info(
                        title=f"ClaimAudit · {claim.verdict.value}",
                        subject=claim.id.upper(),
                        content=comment_body,
                    )
                annot.update()

        for omission in audit.omissions:
            if (
                not omission.citation_verified
                or not omission.evidence_quote
                or omission.page_number < 1
                or omission.page_number > src_doc.page_count
            ):
                continue
            page = src_doc.load_page(omission.page_number - 1)
            rects, _ = _find_highlight_rects(page, omission.evidence_quote)
            if not rects:
                continue
            note_lines = [
                f"[{omission.id.upper()}] OMITTED ({omission.severity.value}): {omission.title}"
            ]
            if omission.key_value:
                note_lines.append(f"Key term: {omission.key_value}")
            if omission.why_it_matters:
                note_lines.append(omission.why_it_matters)
            comment_body = "\n".join(note_lines)

            for idx, rect in enumerate(rects):
                padded = fitz.Rect(
                    max(0.0, rect.x0 - 1.5),
                    max(0.0, rect.y0 - 1.0),
                    min(page.rect.width, rect.x1 + 1.5),
                    min(page.rect.height, rect.y1 + 1.0),
                )
                annot = page.add_highlight_annot(padded)
                annot.set_colors(stroke=OMISSION_HIGHLIGHT_COLOR)
                annot.set_opacity(0.42)
                if idx == 0:
                    annot.set_info(
                        title=f"ClaimAudit · OMITTED ({omission.severity.value})",
                        subject=omission.id.upper(),
                        content=comment_body,
                    )
                annot.update()

        # 2. Prepend a crisp Apple-style cover page summarizing Trust Score, counts, and key findings
        cover = src_doc.new_page(pno=0, width=612, height=792)
        cover.draw_rect(fitz.Rect(0, 0, 612, 792), color=None, fill=(0.961, 0.961, 0.969))
        # Header card
        cover.draw_rect(
            fitz.Rect(42, 42, 570, 178),
            color=(0.88, 0.88, 0.90),
            fill=(1, 1, 1),
            width=0.8,
            radius=0.04,
        )
        cover.insert_text(
            fitz.Point(64, 74),
            "CLAIMAUDIT VERIFICATION REPORT",
            fontsize=9.5,
            fontname="hebo",
            color=(0.43, 0.43, 0.45),
        )
        title_text = _safe_ascii_line(audit.document_title, 90)
        cover_font = "china-s" if _has_cjk(title_text) else "hebo"
        cover.insert_textbox(
            fitz.Rect(64, 84, 445, 136),
            title_text,
            fontsize=17,
            fontname=cover_font,
            color=(0.114, 0.114, 0.122),
            lineheight=1.22,
        )
        meta_line = (
            f"Pages: {audit.page_count}  |  Lens: {audit.lens.title()}  |  "
            f"Verifiable claims: {audit.counts.total_verifiable}  |  "
            f"Omitted risks: {len(audit.omissions)}"
        )
        cover.insert_text(
            fitz.Point(64, 156),
            meta_line,
            fontsize=9.2,
            fontname="helv",
            color=(0.43, 0.43, 0.45),
        )

        # Score pill badge on right
        score_color = (
            (0.08, 0.50, 0.24)
            if audit.trust_score >= 80
            else ((0.71, 0.33, 0.04) if audit.trust_score >= 50 else (0.78, 0.12, 0.12))
        )
        score_bg = (
            (0.89, 0.98, 0.92)
            if audit.trust_score >= 80
            else ((0.996, 0.95, 0.87) if audit.trust_score >= 50 else (0.996, 0.90, 0.90))
        )
        cover.draw_rect(
            fitz.Rect(464, 68, 548, 150),
            color=score_color,
            fill=score_bg,
            width=1.2,
            radius=0.12,
        )
        cover.insert_textbox(
            fitz.Rect(460, 76, 552, 124),
            f"{audit.trust_score}",
            fontsize=26,
            fontname="hebo",
            color=score_color,
            align=fitz.TEXT_ALIGN_CENTER,
        )
        cover.insert_textbox(
            fitz.Rect(460, 122, 552, 146),
            "TRUST / 100",
            fontsize=7.5,
            fontname="hebo",
            color=score_color,
            align=fitz.TEXT_ALIGN_CENTER,
        )

        # Color Legend strip
        legend_items = [
            ("Supported", audit.counts.supported, VERDICT_HIGHLIGHT_COLORS[Verdict.SUPPORTED]),
            ("Contradicted", audit.counts.contradicted, VERDICT_HIGHLIGHT_COLORS[Verdict.CONTRADICTED]),
            ("Partial", audit.counts.partial, VERDICT_HIGHLIGHT_COLORS[Verdict.PARTIAL]),
            ("Unsupported", audit.counts.unsupported, VERDICT_HIGHLIGHT_COLORS[Verdict.UNSUPPORTED]),
            ("Needs review", audit.counts.needs_review, VERDICT_HIGHLIGHT_COLORS[Verdict.NEEDS_REVIEW]),
            ("Omitted", len(audit.omissions), OMISSION_HIGHLIGHT_COLOR),
        ]
        lx = 42.0
        card_w = (528.0 - 5 * 8.0) / 6.0
        for label, count, rgb in legend_items:
            cover.draw_rect(
                fitz.Rect(lx, 194, lx + card_w, 244),
                color=(0.88, 0.88, 0.90),
                fill=(1, 1, 1),
                width=0.7,
                radius=0.08,
            )
            cover.draw_circle(fitz.Point(lx + 14, 211), 3.6, color=rgb, fill=rgb)
            cover.insert_text(
                fitz.Point(lx + 23, 214),
                label,
                fontsize=8.2,
                fontname="helv",
                color=(0.35, 0.35, 0.38),
            )
            cover.insert_text(
                fitz.Point(lx + 12, 235),
                str(count),
                fontsize=15,
                fontname="hebo",
                color=(0.114, 0.114, 0.122),
            )
            lx += card_w + 8.0

        # Findings list (key contradictions, omissions, then other claims)
        y = 266.0
        cover.draw_rect(
            fitz.Rect(42, 258, 570, 738),
            color=(0.88, 0.88, 0.90),
            fill=(1, 1, 1),
            width=0.7,
            radius=0.02,
        )
        cover.insert_text(
            fitz.Point(62, y + 18),
            "KEY FINDINGS (OPEN FOLLOWING PAGES FOR NATIVE HIGHLIGHTS & POPUP NOTES)",
            fontsize=8.3,
            fontname="hebo",
            color=(0.43, 0.43, 0.45),
        )
        y += 32.0

        entries: list[tuple[str, tuple[float, float, float], str, str]] = []
        for c in audit.claims:
            if c.verdict in (
                Verdict.CONTRADICTED,
                Verdict.PARTIAL,
                Verdict.UNSUPPORTED,
                Verdict.NEEDS_REVIEW,
            ):
                pg = f"p.{c.page_number}" if c.page_number else "-"
                diff_note = (
                    f"  [{c.claimed_value} -> {c.source_value}]"
                    if (c.claimed_value and c.source_value and c.verdict != Verdict.SUPPORTED)
                    else ""
                )
                entries.append(
                    (
                        f"{c.verdict.value} ({pg})",
                        _resolve_verdict_color(c.verdict),
                        _safe_ascii_line(f"{c.claim_text}{diff_note}", 115),
                        _safe_ascii_line(c.explanation, 125),
                    )
                )
        for o in audit.omissions:
            kv = f"  [{o.key_value}]" if o.key_value else ""
            entries.append(
                (
                    f"OMITTED · {o.severity.value} (p.{o.page_number})",
                    OMISSION_HIGHLIGHT_COLOR,
                    _safe_ascii_line(f"{o.title}{kv}", 115),
                    _safe_ascii_line(o.why_it_matters, 125),
                )
            )
        for c in audit.claims:
            if c.verdict == Verdict.SUPPORTED:
                pg = f"p.{c.page_number}" if c.page_number else "-"
                entries.append(
                    (
                        f"SUPPORTED ({pg})",
                        VERDICT_HIGHLIGHT_COLORS[Verdict.SUPPORTED],
                        _safe_ascii_line(c.claim_text, 115),
                        "",
                    )
                )

        shown = 0
        for badge, rgb, heading, detail in entries:
            block_h = 40.0 if detail else 26.0
            if y + block_h > 722.0:
                remaining = len(entries) - shown
                cover.insert_text(
                    fitz.Point(62, y + 10),
                    f"+ {remaining} more item(s) annotated inside the document pages.",
                    fontsize=8.5,
                    fontname="helv",
                    color=(0.45, 0.45, 0.48),
                )
                break
            cover.draw_rect(
                fitz.Rect(60, y + 2, 63, y + block_h - 6),
                color=rgb,
                fill=rgb,
                radius=0.5,
            )
            cover.insert_text(
                fitz.Point(72, y + 10),
                badge,
                fontsize=7.6,
                fontname="hebo",
                color=rgb,
            )
            body_font = "china-s" if _has_cjk(heading + detail) else "helv"
            cover.insert_text(
                fitz.Point(72, y + 21),
                heading,
                fontsize=8.8,
                fontname=body_font,
                color=(0.114, 0.114, 0.122),
            )
            if detail:
                cover.insert_text(
                    fitz.Point(72, y + 32),
                    detail,
                    fontsize=7.9,
                    fontname=body_font,
                    color=(0.43, 0.43, 0.45),
                )
            y += block_h + 4.0
            shown += 1

        cover.insert_text(
            fitz.Point(42, 762),
            "Generated by ClaimAudit  |  Deterministic quote verification & Trust Score  |  Note: original pages begin on Page 2.",
            fontsize=8.0,
            fontname="helv",
            color=(0.52, 0.52, 0.55),
        )

        return src_doc.tobytes(deflate=True)
    finally:
        src_doc.close()
