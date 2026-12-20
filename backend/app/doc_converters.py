"""Pure-Python converters turning .docx files and public web URLs into highlightable PDFs.

Converting Word documents and web pages into clean PyMuPDF PDFs means every input type
automatically gets exact 150 DPI page rendering, deterministic quote verification,
color-coded bounding-box highlights, Ask & Verify citations, and annotated PDF export
with zero extra third-party dependencies.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import zipfile
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
from typing import Optional
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse
from xml.etree import ElementTree as ET

import httpx
import pymupdf as fitz  # PyMuPDF

from .pdf_engine import PDFValidationError


_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_MAX_URL_HTML_BYTES = 2 * 1024 * 1024  # 2 MB HTML cap for general webpages
_MAX_SEC_HTML_BYTES = 10 * 1024 * 1024  # 10 MB cap for SEC EDGAR iXBRL filings
_MAX_DOCX_XML_BYTES = 15 * 1024 * 1024  # 15 MB decompressed DOCX XML cap
_MAX_CONVERTED_PAGES = 30
_MAX_REDIRECTS = 6
_ALLOWED_PUBLIC_PORTS = frozenset({80, 443})
_SEC_COMPLIANT_USER_AGENT = "ClaimAudit/1.0 (contact@claimaudit-builder.me)"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; ClaimAuditBot/1.0; +https://claimaudit-builder.me)"


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _normalize_block_text(text: str) -> str:
    cleaned = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace("\u2014", "-").replace("\u2013", "-")
    cleaned = cleaned.replace("\u2018", "'").replace("\u2019", "'")
    cleaned = cleaned.replace("\u201c", '"').replace("\u201d", '"')
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Minimal PDF Typesetter (Paragraphs, Headings, Bordered Tables, CJK-safe)
# ---------------------------------------------------------------------------


class _ConvertedPDFBuilder:
    PAGE_W = 612.0
    PAGE_H = 792.0
    MARGIN_X = 48.0
    TOP_Y = 52.0
    BOTTOM_Y = 742.0

    def __init__(self, title: str, subtitle: str = "", max_pages: int = _MAX_CONVERTED_PAGES) -> None:
        self.doc = fitz.open()
        self.doc.set_metadata({"title": title[:160], "creator": "ClaimAudit Converter"})
        self.max_pages = max(1, max_pages)
        self.page: Optional[fitz.Page] = None
        self.y = self.TOP_Y
        self._truncated = False
        self._new_page()
        self.add_heading(title, level=1)
        if subtitle:
            self.add_paragraph(subtitle, fontsize=8.8, color=(0.45, 0.45, 0.48), spacing=10.0)
            if self.page is not None:
                self.page.draw_line(
                    fitz.Point(self.MARGIN_X, self.y - 4.0),
                    fitz.Point(self.PAGE_W - self.MARGIN_X, self.y - 4.0),
                    color=(0.86, 0.86, 0.89),
                    width=0.7,
                )
                self.y += 4.0

    @property
    def content_w(self) -> float:
        return self.PAGE_W - 2 * self.MARGIN_X

    def _new_page(self) -> bool:
        if self.doc.page_count >= self.max_pages:
            self._truncated = True
            return False
        self.page = self.doc.new_page(width=self.PAGE_W, height=self.PAGE_H)
        self.y = self.TOP_Y
        return True

    def _ensure_space(self, needed_h: float) -> bool:
        if self._truncated:
            return False
        if self.page is None or self.y + needed_h > self.BOTTOM_Y:
            return self._new_page()
        return True

    def add_heading(self, text: str, level: int = 2) -> None:
        cleaned = _normalize_block_text(text)
        if not cleaned or self._truncated:
            return
        fontsize = 15.0 if level == 1 else (12.0 if level == 2 else 10.6)
        fontname = "china-s" if _has_cjk(cleaned) else "hebo"
        chars_per_line = max(18, int(self.content_w / (fontsize * (1.02 if _has_cjk(cleaned) else 0.56))))
        est_lines = max(1, (len(cleaned) + chars_per_line - 1) // chars_per_line)
        box_h = est_lines * (fontsize * 1.38) + 12.0
        if not self._ensure_space(min(box_h, 160.0)):
            return
        assert self.page is not None
        rect = fitz.Rect(
            self.MARGIN_X,
            self.y,
            self.PAGE_W - self.MARGIN_X,
            min(self.BOTTOM_Y, self.y + box_h + 10.0),
        )
        rc = self.page.insert_textbox(
            rect,
            cleaned,
            fontsize=fontsize,
            fontname=fontname,
            color=(0.114, 0.114, 0.122),
            lineheight=1.32,
        )
        used = (rect.height - rc) if rc >= 0 else rect.height
        self.y += max(used, fontsize * 1.4) + (8.0 if level == 1 else 5.0)

    def add_paragraph(
        self,
        text: str,
        fontsize: float = 9.8,
        color: tuple[float, float, float] = (0.15, 0.16, 0.18),
        spacing: float = 6.5,
    ) -> None:
        cleaned = _normalize_block_text(text)
        if not cleaned or self._truncated:
            return

        # Split overly long paragraphs into safe chunks so text never overflows a single page
        max_chunk = 900 if _has_cjk(cleaned) else 1500
        chunks: list[str] = []
        remaining = cleaned
        while len(remaining) > max_chunk:
            cut = remaining.rfind(". ", 0, max_chunk)
            if cut < max_chunk // 2:
                cut = remaining.rfind(" ", 0, max_chunk)
            if cut < max_chunk // 2:
                cut = max_chunk
            else:
                cut += 1
            chunks.append(remaining[:cut].strip())
            remaining = remaining[cut:].strip()
        if remaining:
            chunks.append(remaining)

        for chunk in chunks:
            is_cjk = _has_cjk(chunk)
            fontname = "china-s" if is_cjk else "helv"
            cpl = max(20, int(self.content_w / (fontsize * (1.02 if is_cjk else 0.52))))
            est_lines = max(1, (len(chunk) + cpl - 1) // cpl + 1)
            box_h = min(self.BOTTOM_Y - self.TOP_Y, est_lines * (fontsize * 1.42) + 12.0)
            if not self._ensure_space(min(box_h, 120.0)):
                return
            assert self.page is not None
            avail_h = self.BOTTOM_Y - self.y
            if box_h > avail_h and self.y > self.TOP_Y + 40.0:
                if not self._new_page():
                    return
                assert self.page is not None
            rect = fitz.Rect(
                self.MARGIN_X,
                self.y,
                self.PAGE_W - self.MARGIN_X,
                min(self.BOTTOM_Y, self.y + box_h + 16.0),
            )
            rc = self.page.insert_textbox(
                rect,
                chunk,
                fontsize=fontsize,
                fontname=fontname,
                color=color,
                lineheight=1.38,
            )
            used = (rect.height - rc) if rc >= 0 else rect.height
            self.y += max(used, fontsize * 1.4) + spacing

    def add_table(self, rows: list[list[str]]) -> None:
        cleaned_rows = [[_normalize_block_text(c) for c in r] for r in rows]
        cleaned_rows = [r for r in cleaned_rows if any(cell for cell in r)]
        if not cleaned_rows or self._truncated:
            return
        col_count = max(len(r) for r in cleaned_rows)
        if col_count < 1:
            return
        col_count = min(col_count, 8)
        col_w = self.content_w / col_count
        fontsize = 8.4 if col_count >= 5 else 9.0

        for r_idx, row in enumerate(cleaned_rows):
            padded = (row + [""] * col_count)[:col_count]
            max_lines = 1
            for cell in padded:
                if not cell:
                    continue
                is_cjk = _has_cjk(cell)
                cpl = max(6, int((col_w - 10.0) / (fontsize * (1.02 if is_cjk else 0.55))))
                max_lines = max(max_lines, (len(cell) + cpl - 1) // cpl)
            row_h = min(140.0, max(22.0, max_lines * (fontsize * 1.38) + 9.0))
            if not self._ensure_space(row_h + 2.0):
                return
            assert self.page is not None
            y0 = self.y
            y1 = y0 + row_h
            fill = (0.93, 0.94, 0.96) if r_idx == 0 else ((0.98, 0.98, 0.99) if r_idx % 2 == 0 else (1, 1, 1))
            self.page.draw_rect(
                fitz.Rect(self.MARGIN_X, y0, self.PAGE_W - self.MARGIN_X, y1),
                color=(0.76, 0.78, 0.82),
                fill=fill,
                width=0.6,
            )
            for c_idx, cell in enumerate(padded):
                x0 = self.MARGIN_X + c_idx * col_w
                x1 = x0 + col_w
                if c_idx > 0:
                    self.page.draw_line(
                        fitz.Point(x0, y0),
                        fitz.Point(x0, y1),
                        color=(0.76, 0.78, 0.82),
                        width=0.6,
                    )
                if cell:
                    is_cjk = _has_cjk(cell)
                    fontname = "china-s" if is_cjk else ("hebo" if r_idx == 0 else "helv")
                    self.page.insert_textbox(
                        fitz.Rect(x0 + 4.0, y0 + 3.5, x1 - 4.0, y1 - 2.5),
                        cell,
                        fontsize=fontsize,
                        fontname=fontname,
                        color=(0.114, 0.114, 0.122),
                        lineheight=1.3,
                    )
            self.y = y1
        self.y += 8.0

    def finalize_bytes(self) -> bytes:
        try:
            for idx in range(self.doc.page_count):
                pg = self.doc.load_page(idx)
                pg.insert_text(
                    fitz.Point(self.PAGE_W - self.MARGIN_X - 48, self.PAGE_H - 22),
                    f"Page {idx + 1} / {self.doc.page_count}",
                    fontsize=7.6,
                    fontname="helv",
                    color=(0.55, 0.55, 0.58),
                )
            return self.doc.tobytes(deflate=True)
        finally:
            self.doc.close()


# ---------------------------------------------------------------------------
# Word (.docx) -> PDF Converter (Zero External Dependencies)
# ---------------------------------------------------------------------------


def is_docx_filename(filename: str) -> bool:
    return (filename or "").strip().lower().endswith(".docx")


def _extract_docx_paragraph_text(p_elem: ET.Element) -> str:
    parts: list[str] = []
    for node in p_elem.iter():
        tag = node.tag.split("}")[-1]
        if tag == "t" and node.text:
            parts.append(node.text)
        elif tag == "tab":
            parts.append(" ")
        elif tag in ("br", "cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _get_docx_heading_level(p_elem: ET.Element) -> Optional[int]:
    p_pr = p_elem.find(f"{{{_WORD_NS}}}pPr")
    if p_pr is None:
        return None
    p_style = p_pr.find(f"{{{_WORD_NS}}}pStyle")
    if p_style is None:
        return None
    val = (p_style.attrib.get(f"{{{_WORD_NS}}}val") or p_style.attrib.get("val") or "").lower()
    if val in ("title", "heading1", "heading 1"):
        return 1
    if val in ("heading2", "heading 2", "subtitle"):
        return 2
    if val.startswith("heading"):
        return 3
    return None


def docx_to_pdf_bytes(docx_bytes: bytes, fallback_title: Optional[str] = None) -> tuple[bytes, str]:
    """Parse a Word .docx file (paragraphs + bordered tables) and render to a clean PDF."""
    if not docx_bytes:
        raise PDFValidationError("Uploaded .docx file is empty.")
    try:
        with zipfile.ZipFile(BytesIO(docx_bytes)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise PDFValidationError("Uploaded .docx file is missing word/document.xml.")
            # Guard against zip bombs (check header AND enforce real decompressed byte read cap)
            info = zf.getinfo("word/document.xml")
            if info.file_size > _MAX_DOCX_XML_BYTES:
                raise PDFValidationError("Uploaded .docx content is too large to process safely.")
            with zf.open(info, "r") as xml_stream:
                xml_bytes = xml_stream.read(_MAX_DOCX_XML_BYTES + 1)
            if len(xml_bytes) > _MAX_DOCX_XML_BYTES:
                raise PDFValidationError("Uploaded .docx content is too large to process safely.")
    except zipfile.BadZipFile as exc:
        raise PDFValidationError("Uploaded file is not a valid Word (.docx) document.") from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise PDFValidationError(f"Could not parse Word document XML: {exc}") from exc

    body = root.find(f"{{{_WORD_NS}}}body")
    if body is None:
        raise PDFValidationError("Word document body is empty.")

    blocks: list[tuple[str, object]] = []
    derived_title: Optional[str] = None

    for child in list(body):
        tag = child.tag.split("}")[-1]
        if tag == "p":
            txt = _extract_docx_paragraph_text(child)
            if not txt:
                continue
            level = _get_docx_heading_level(child)
            if derived_title is None and 3 <= len(txt) <= 130:
                derived_title = _normalize_block_text(txt)
            blocks.append(("h" if level else "p", (level or 0, txt)))
        elif tag == "tbl":
            rows: list[list[str]] = []
            for tr in child.findall(f"{{{_WORD_NS}}}tr"):
                row_cells: list[str] = []
                for tc in tr.findall(f"{{{_WORD_NS}}}tc"):
                    cell_paras = [
                        _extract_docx_paragraph_text(p)
                        for p in tc.findall(f"{{{_WORD_NS}}}p")
                    ]
                    row_cells.append(" ".join(cp for cp in cell_paras if cp))
                if any(row_cells):
                    rows.append(row_cells)
            if rows:
                blocks.append(("tbl", rows))

    if not blocks:
        raise PDFValidationError("Word document contains no readable text or tables.")

    title = derived_title or fallback_title or "Uploaded Word Document"
    builder = _ConvertedPDFBuilder(title=title, subtitle="Converted from Word (.docx)")
    skipped_first_title = False
    for kind, payload in blocks:
        if kind == "h":
            lvl, txt = payload  # type: ignore[misc]
            if not skipped_first_title and _normalize_block_text(txt) == title:
                skipped_first_title = True
                continue
            builder.add_heading(txt, level=max(2, int(lvl)))
        elif kind == "p":
            _, txt = payload  # type: ignore[misc]
            if not skipped_first_title and _normalize_block_text(txt) == title:
                skipped_first_title = True
                continue
            builder.add_paragraph(txt)
        elif kind == "tbl":
            builder.add_table(payload)  # type: ignore[arg-type]

    return builder.finalize_bytes(), title


# ---------------------------------------------------------------------------
# SSRF-Safe Public Web URL -> PDF Converter
# ---------------------------------------------------------------------------


def is_non_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP (including IPv4-mapped IPv6) is non-public / restricted."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


_ARXIV_ID_CORE = r"(?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[a-z\-]+)?/\d{7})(?:v\d+)?"
_BARE_ARXIV_RE = re.compile(rf"^arxiv:\s*({_ARXIV_ID_CORE})$", re.IGNORECASE)
_ARXIV_PATH_RE = re.compile(
    rf"^/(?:abs|pdf|html|src)/({_ARXIV_ID_CORE})(?:\.pdf)?/?$",
    re.IGNORECASE,
)
_ACL_PAPER_PATH_RE = re.compile(
    r"^/((?:19|20)\d{2}\.[a-z0-9\-]+\.\d+|[A-Z]\d{2}-\d{4})/?$"
)
_GITHUB_BLOB_PDF_RE = re.compile(
    r"^/([^/]+)/([^/]+)/blob/(.+\.pdf)$",
    re.IGNORECASE,
)
_GDRIVE_FILE_RE = re.compile(r"^/file/d/([a-zA-Z0-9_-]{10,})(?:/.*)?$")
_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden)",
    re.IGNORECASE,
)


def _is_sec_gov_host(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower().strip(".")
    return host == "sec.gov" or host.endswith(".sec.gov")


def normalize_document_source_url(url: str) -> tuple[str, str]:
    """Normalize known public document wrappers (arXiv, SEC iXBRL, OpenReview, GitHub, Drive, Dropbox).

    Returns `(normalized_url, source_kind)` BEFORE SSRF validation runs on the normalized URL.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise PDFValidationError("Please enter a webpage or document URL to audit.")

    # Support shorthand arXiv identifiers like "arXiv:1409.4842" or "arXiv:2401.12345v2"
    bare_arxiv = _BARE_ARXIV_RE.match(cleaned)
    if bare_arxiv:
        return f"https://arxiv.org/pdf/{bare_arxiv.group(1)}.pdf", "arxiv"

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower().strip(".")
    path = parsed.path or ""

    # 1. arXiv (/abs/, /html/, /src/, /pdf/ -> direct .pdf)
    if host in ("arxiv.org", "www.arxiv.org", "export.arxiv.org"):
        m = _ARXIV_PATH_RE.match(path)
        if m:
            return f"https://arxiv.org/pdf/{m.group(1)}.pdf", "arxiv"
        return cleaned, "arxiv"

    # 2. SEC EDGAR iXBRL viewer wrapper (/ix?doc=/Archives/... -> direct filing document)
    if host == "sec.gov" or host.endswith(".sec.gov"):
        low_path = path.lower().rstrip("/")
        if low_path in ("/ix", "/ixviewer/ix.html", "/ixviewer-plus/ix.html"):
            qs = parse_qs(parsed.query)
            doc_vals = qs.get("doc") or []
            if doc_vals and doc_vals[0].strip():
                doc_target = doc_vals[0].strip()
                if doc_target.startswith("/Archives/") or doc_target.startswith("Archives/"):
                    return f"https://www.sec.gov/{doc_target.lstrip('/')}", "sec_edgar"
                doc_parsed = urlparse(doc_target)
                doc_host = (doc_parsed.hostname or "").lower().strip(".")
                if doc_parsed.scheme in ("http", "https") and (
                    doc_host == "sec.gov" or doc_host.endswith(".sec.gov")
                ):
                    return doc_target, "sec_edgar"
        return cleaned, "sec_edgar"

    # 3. OpenReview (/forum?id=... -> /pdf?id=...)
    if host in ("openreview.net", "www.openreview.net"):
        if path.rstrip("/") == "/forum":
            qs = parse_qs(parsed.query)
            paper_ids = qs.get("id") or []
            if paper_ids and paper_ids[0].strip():
                return f"https://openreview.net/pdf?id={paper_ids[0].strip()}", "openreview"
        if path.rstrip("/") == "/pdf":
            return cleaned, "openreview"

    # 4. ACL Anthology (/2023.acl-long.1/ -> .pdf)
    if host in ("aclanthology.org", "www.aclanthology.org"):
        m = _ACL_PAPER_PATH_RE.match(path)
        if m:
            return f"https://aclanthology.org/{m.group(1)}.pdf", "acl"

    # 5. GitHub PDF blob viewer -> raw.githubusercontent.com
    if host in ("github.com", "www.github.com"):
        m = _GITHUB_BLOB_PDF_RE.match(path)
        if m:
            owner, repo, rest = m.group(1), m.group(2), m.group(3)
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{rest}", "github_pdf"

    # 6. Google Drive public PDF share link -> direct export download
    if host == "drive.google.com":
        m = _GDRIVE_FILE_RE.match(path)
        if m:
            return f"https://drive.google.com/uc?export=download&id={m.group(1)}", "gdrive"

    # 7. Dropbox public share link -> dl=1 direct download
    if host in ("dropbox.com", "www.dropbox.com"):
        if path.lower().endswith(".pdf") or path.startswith(("/s/", "/scl/fi/")):
            qs = parse_qs(parsed.query, keep_blank_values=True)
            qs["dl"] = ["1"]
            new_query = urlencode(qs, doseq=True)
            rebuilt = urlunparse(parsed._replace(query=new_query))
            return rebuilt, "dropbox"

    if path.lower().endswith(".pdf"):
        return cleaned, "pdf"

    return cleaned, "web"


def validate_public_fetch_url(url: str) -> str:
    """Validate http(s) URL and block loopback, private, link-local, metadata, or non-standard port targets (SSRF guard)."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise PDFValidationError("Please enter a webpage URL to audit.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise PDFValidationError("URL must start with https:// or http:// and include a valid domain.")
    if parsed.username or parsed.password:
        raise PDFValidationError("URLs containing embedded credentials are not allowed.")
    if parsed.port is not None and parsed.port not in _ALLOWED_PUBLIC_PORTS:
        raise PDFValidationError("Only standard HTTP (80) and HTTPS (443) ports are allowed.")

    host = parsed.hostname.lower().strip(".")
    blocked_hosts = {
        "localhost",
        "metadata.google.internal",
        "metadata",
        "169.254.169.254",
        "100.100.100.200",
    }
    if (
        host in blocked_hosts
        or host.endswith(".local")
        or host.endswith(".internal")
        or host.endswith(".localhost")
        or host.endswith(".home.arpa")
    ):
        raise PDFValidationError("Private or internal hostnames are not allowed.")

    # Direct IP literal check before DNS lookup
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None and is_non_public_ip(literal_ip):
        raise PDFValidationError("URL resolves to a restricted private or local IP address.")

    # Resolve all IP addresses and reject non-public targets
    try:
        addr_infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise PDFValidationError(f"Could not resolve hostname '{host}'.") from exc

    for info in addr_infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if is_non_public_ip(ip_obj):
            raise PDFValidationError("URL resolves to a restricted private or local IP address.")

    return cleaned


class _ReadableHTMLParser(HTMLParser):
    """Lightweight HTML/iXBRL extractor capturing title, headings, paragraphs, SEC <div> blocks, and tables."""

    _SKIP_TAGS = {
        "script",
        "style",
        "noscript",
        "svg",
        "iframe",
        "nav",
        "footer",
        "aside",
        "form",
        "ix:header",
        "ix:hidden",
        "ix:references",
        "ix:resources",
        "xbrli:context",
        "xbrli:unit",
        "link:schemaref",
    }
    _VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }
    _HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 3}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str = ""
        self.blocks: list[tuple[str, object]] = []
        self._skip_depth = 0
        self._in_title = False
        self._buf: list[str] = []
        self._current_block: Optional[tuple[str, int]] = None
        self._div_buf: list[str] = []
        self._in_table = False
        self._table_rows: list[list[str]] = []
        self._current_row: list[str] = []
        self._in_cell = False
        self._cell_buf: list[str] = []

    def _flush_block(self) -> None:
        if not self._current_block:
            self._buf.clear()
            return
        text = _normalize_block_text(unescape("".join(self._buf)))
        kind, level = self._current_block
        self._buf.clear()
        self._current_block = None
        if len(text) >= 2:
            self.blocks.append((kind, (level, text)))

    def _flush_div(self) -> None:
        if not self._div_buf:
            return
        text = _normalize_block_text(unescape("".join(self._div_buf)))
        self._div_buf.clear()
        if len(text) >= 12 or (len(text) >= 4 and any(ch.isdigit() for ch in text)):
            self.blocks.append(("p", (0, text)))

    @staticmethod
    def _is_hidden_attrs(attrs: list[tuple[str, Optional[str]]]) -> bool:
        for k, v in attrs:
            key = (k or "").lower()
            if key == "hidden":
                return True
            if key == "style" and v and _HIDDEN_STYLE_RE.search(v):
                return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if self._skip_depth > 0:
            if t not in self._VOID_TAGS:
                self._skip_depth += 1
            return
        if t in self._SKIP_TAGS or self._is_hidden_attrs(attrs):
            if t not in self._VOID_TAGS:
                self._skip_depth = 1
            return
        if t == "title":
            self._in_title = True
            return
        if t == "table":
            self._flush_div()
            self._flush_block()
            self._in_table = True
            self._table_rows = []
            return
        if self._in_table:
            if t == "tr":
                self._current_row = []
            elif t in ("td", "th"):
                self._in_cell = True
                self._cell_buf = []
            elif t == "br" and self._in_cell:
                self._cell_buf.append(" ")
            return
        if t in self._HEADING_TAGS:
            self._flush_div()
            self._flush_block()
            self._current_block = ("h", self._HEADING_TAGS[t])
        elif t in ("p", "li", "blockquote", "pre"):
            self._flush_div()
            self._flush_block()
            self._current_block = ("p", 0)
            if t == "li":
                self._buf.append("- ")
        elif t in ("div", "section", "article"):
            self._flush_div()
        elif t == "br":
            if self._current_block is not None:
                self._buf.append("\n")
            elif self._div_buf:
                self._div_buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._skip_depth > 0:
            if t not in self._VOID_TAGS:
                self._skip_depth -= 1
            return
        if t == "title":
            self._in_title = False
            return
        if self._in_table:
            if t in ("td", "th") and self._in_cell:
                self._in_cell = False
                self._current_row.append(_normalize_block_text(unescape("".join(self._cell_buf))))
                self._cell_buf.clear()
            elif t == "tr" and self._current_row:
                if any(self._current_row):
                    self._table_rows.append(self._current_row)
                self._current_row = []
            elif t == "table":
                self._in_table = False
                if self._table_rows:
                    self.blocks.append(("tbl", self._table_rows))
                self._table_rows = []
            return
        if t in self._HEADING_TAGS or t in ("p", "li", "blockquote", "pre"):
            self._flush_block()
        elif t in ("div", "section", "article"):
            self._flush_div()

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title += data
            return
        if self._in_cell:
            self._cell_buf.append(data)
            return
        if self._current_block is not None:
            self._buf.append(data)
        elif data.strip():
            self._div_buf.append(data)


def _select_focused_html_blocks(
    blocks: list[tuple[str, Any]],
    focus_query: Optional[str],
    limit: int = 600,
) -> list[tuple[str, Any]]:
    """Keep header blocks plus the highest-scoring blocks/tables for long filings."""
    if len(blocks) <= limit or not (focus_query or "").strip():
        return blocks[:limit]

    raw_terms = {
        tok
        for tok in re.findall(r"[a-z0-9]{2,}", focus_query.lower())
        if tok not in {"the", "and", "for", "with", "that", "this", "from", "are", "was", "did", "true", "false"}
    }
    if not raw_terms:
        return blocks[:limit]

    lead_count = min(60, limit // 6)
    selected_indices: set[int] = set(range(lead_count))
    scored: list[tuple[float, int]] = []

    def _block_text(item: tuple[str, Any]) -> str:
        kind, payload = item
        if kind in ("h", "p"):
            return str(payload[1])
        if kind == "tbl":
            return " ".join(" ".join(str(c) for c in row) for row in payload)
        return ""

    for idx in range(lead_count, len(blocks)):
        txt = _block_text(blocks[idx]).lower()
        if not txt:
            continue
        hits = sum(1 for t in raw_terms if t in txt)
        if hits == 0:
            continue
        score = float(hits) * 2.0
        if blocks[idx][0] == "tbl":
            score += 1.5
        if "%" in txt or "$" in txt:
            score += 0.6
        scored.append((score, idx))

    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    budget = limit - len(selected_indices)
    for _, idx in scored:
        if len(selected_indices) >= limit:
            break
        # Include immediately preceding heading & adjacent row context for coherent quotes
        for neighbor in (idx - 1, idx, idx + 1):
            if lead_count <= neighbor < len(blocks) and len(selected_indices) < limit:
                selected_indices.add(neighbor)
        if budget <= 0:
            break

    return [blocks[i] for i in sorted(selected_indices)]


def html_to_pdf_bytes(
    html_text: str,
    source_url: str,
    *,
    focus_query: Optional[str] = None,
) -> tuple[bytes, str]:
    """Convert raw HTML / SEC iXBRL text into a clean multi-page PDF with headings, text, and tables."""
    parser = _ReadableHTMLParser()
    parser.feed(html_text)
    parser._flush_div()
    parser._flush_block()

    blocks = parser.blocks
    if not blocks:
        # Plain text fallback when page uses bare wrappers without standard block tags
        stripped = re.sub(
            r"<script.*?</script>|<style.*?</style>|<ix:header.*?</ix:header>",
            " ",
            html_text,
            flags=re.S | re.I,
        )
        stripped = re.sub(r"<[^>]+>", "\n", stripped)
        lines = [_normalize_block_text(unescape(ln)) for ln in stripped.splitlines()]
        lines = [ln for ln in lines if len(ln) >= 20]
        blocks = [("p", (0, ln)) for ln in lines[:350]]

    if not blocks:
        raise PDFValidationError("Could not extract readable text from that webpage.")

    parsed_url = urlparse(source_url)
    raw_title = _normalize_block_text(unescape(parser.title))
    if not raw_title and _is_sec_gov_host(source_url):
        fname = parsed_url.path.rsplit("/", 1)[-1]
        raw_title = f"SEC EDGAR — {fname}" if fname else "SEC EDGAR Filing"
    title = raw_title or parsed_url.netloc or "Web Document"
    builder = _ConvertedPDFBuilder(
        title=title[:130],
        subtitle=f"Source URL: {source_url[:140]}",
        max_pages=_MAX_CONVERTED_PAGES,
    )
    selected_blocks = _select_focused_html_blocks(blocks, focus_query, limit=600)
    for kind, payload in selected_blocks:
        if kind == "h":
            lvl, txt = payload  # type: ignore[misc]
            builder.add_heading(txt, level=max(2, int(lvl)))
        elif kind == "p":
            _, txt = payload  # type: ignore[misc]
            builder.add_paragraph(txt)
        elif kind == "tbl":
            builder.add_table(payload)  # type: ignore[arg-type]

    return builder.finalize_bytes(), title[:130]


def _build_fetch_headers(target_url: str) -> dict[str, str]:
    """Use SEC Fair Access compliant User-Agent for *.sec.gov and standard headers elsewhere."""
    if _is_sec_gov_host(target_url):
        return {
            "User-Agent": _SEC_COMPLIANT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,text/plain;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        }
    return {
        "User-Agent": _DEFAULT_USER_AGENT,
        "Accept": "application/pdf,text/html,application/xhtml+xml;q=0.9,text/plain;q=0.8",
    }


def _derive_pdf_title(url: str, source_kind: str) -> str:
    parsed = urlparse(url)
    tail = parsed.path.rsplit("/", 1)[-1].replace(".pdf", "").replace("_", " ").strip()
    if source_kind == "arxiv" and tail:
        return f"arXiv:{tail}"
    if source_kind == "openreview":
        qs = parse_qs(parsed.query)
        pid = (qs.get("id") or [""])[0].strip()
        if pid:
            return f"OpenReview {pid}"
    if source_kind == "sec_edgar" and tail:
        return f"SEC EDGAR — {tail}"
    return tail or parsed.netloc or "Remote PDF"


async def fetch_url_as_pdf_bytes(
    url: str,
    max_pdf_bytes: int = 30 * 1024 * 1024,
    *,
    focus_query: Optional[str] = None,
) -> tuple[bytes, str]:
    """Fetch a public webpage, arXiv paper, SEC EDGAR filing, or direct remote .pdf safely via bounded streaming."""
    normalized_url, source_kind = normalize_document_source_url(url)
    current_url = validate_public_fetch_url(normalized_url)

    raw = b""
    ctype = ""
    encoding: Optional[str] = None
    status_code = 0

    timeout = httpx.Timeout(connect=10.0, read=25.0, write=10.0, pool=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for _ in range(_MAX_REDIRECTS + 1):
            headers = _build_fetch_headers(current_url)
            html_cap = _MAX_SEC_HTML_BYTES if _is_sec_gov_host(current_url) else _MAX_URL_HTML_BYTES
            try:
                async with client.stream("GET", current_url, headers=headers) as response:
                    status_code = response.status_code
                    if status_code in (301, 302, 303, 307, 308):
                        loc = response.headers.get("location")
                        if not loc:
                            break
                        next_url = urljoin(current_url, loc.strip())
                        current_url = validate_public_fetch_url(next_url)
                        continue

                    if status_code >= 400:
                        if _is_sec_gov_host(current_url) and status_code == 403:
                            raise PDFValidationError(
                                "SEC EDGAR returned HTTP 403. Try pasting the direct /Archives/edgar/data/... filing link or download as PDF."
                            )
                        raise PDFValidationError(
                            f"Webpage returned HTTP {status_code}. The site may block automated access—save it as PDF and upload directly."
                        )

                    ctype = (response.headers.get("content-type") or "").lower()
                    encoding = response.encoding
                    is_pdf_header = (
                        "application/pdf" in ctype
                        or urlparse(current_url).path.lower().endswith(".pdf")
                        or source_kind in ("arxiv", "openreview", "acl", "github_pdf")
                    )

                    # Fail fast before buffering if Content-Length exceeds PDF ceiling
                    cl_header = (response.headers.get("content-length") or "").strip()
                    if is_pdf_header and cl_header.isdigit() and int(cl_header) > max_pdf_bytes:
                        raise PDFValidationError("Remote PDF exceeds the maximum allowed file size.")

                    buf = bytearray()
                    is_pdf_body = "application/pdf" in ctype or urlparse(current_url).path.lower().endswith(".pdf")
                    checked_magic = False
                    async for chunk in response.aiter_bytes(65536):
                        if not chunk:
                            continue
                        buf.extend(chunk)
                        if not checked_magic and len(buf) >= 16:
                            checked_magic = True
                            if bytes(buf).lstrip().startswith(b"%PDF-"):
                                is_pdf_body = True
                            elif "text/html" in ctype:
                                is_pdf_body = False
                        if is_pdf_body:
                            if len(buf) > max_pdf_bytes:
                                raise PDFValidationError("Remote PDF exceeds the maximum allowed file size.")
                        else:
                            if len(buf) >= html_cap:
                                del buf[html_cap:]
                                break
                    raw = bytes(buf)
                    break
            except PDFValidationError:
                raise
            except httpx.HTTPError as exc:
                raise PDFValidationError(f"Could not fetch URL ({type(exc).__name__}).") from exc

    if status_code == 0:
        raise PDFValidationError("Failed to retrieve the webpage.")
    if status_code in (301, 302, 303, 307, 308):
        raise PDFValidationError("URL redirected too many times without returning content.")

    if "application/pdf" in ctype or raw.lstrip().startswith(b"%PDF-"):
        if len(raw) > max_pdf_bytes:
            raise PDFValidationError("Remote PDF exceeds the maximum allowed file size.")
        return raw, _derive_pdf_title(current_url, source_kind)

    if source_kind == "gdrive" and b"%PDF-" not in raw[:32]:
        raise PDFValidationError(
            "Google Drive returned a preview or sign-in page instead of a PDF. Make sure sharing is set to 'Anyone with the link' or upload the PDF directly."
        )

    html_cap = _MAX_SEC_HTML_BYTES if _is_sec_gov_host(current_url) else _MAX_URL_HTML_BYTES
    if len(raw) > html_cap:
        raw = raw[:html_cap]

    decoded = raw.decode(encoding or "utf-8", errors="replace")
    if "text/plain" in ctype:
        lines = [ln.strip() for ln in decoded.splitlines() if ln.strip()]
        if not lines:
            raise PDFValidationError("Remote text document is empty.")
        title = _derive_pdf_title(current_url, source_kind)
        builder = _ConvertedPDFBuilder(
            title=title,
            subtitle=f"Source URL: {current_url[:140]}",
            max_pages=_MAX_CONVERTED_PAGES,
        )
        for ln in lines[:400]:
            builder.add_paragraph(ln)
        return builder.finalize_bytes(), title

    return html_to_pdf_bytes(decoded, current_url, focus_query=focus_query)


# ---------------------------------------------------------------------------
# Built-in 1-Click Sample Renewal Lease (v2) for Instant Contract Diff Demo
# ---------------------------------------------------------------------------


def build_sample_lease_v2_pdf() -> bytes:
    """Create a synthetic 2027 Renewal Lease with subtle fee hikes & tighter notice periods."""
    builder = _ConvertedPDFBuilder(
        title="Cedar Grove Student Residences - 2027 Renewal Lease (v2)",
        subtitle="Effective August 15, 2027 to August 14, 2028  |  Synthetic renewal comparison pack",
    )
    builder.add_heading("1. Key Lease Terms & Rent", level=2)
    builder.add_paragraph(
        "This residential lease runs for 12 months starting August 15, 2027. "
        "Monthly base rent increases to $1,485 due on the 1st of each month (plus a mandatory $45 monthly amenity fee). "
        "The refundable security deposit increases to $1,600 and is returned within 45 days after move-out."
    )
    builder.add_paragraph(
        "Parking: On-site surface parking permits are leased separately at $125 per month subject to availability. "
        "Electricity, water, trash, and internet are billed separately to Tenant."
    )
    builder.add_heading("2. Updated Schedule of Fees, Penalties & Notice Periods", level=2)
    builder.add_table(
        [
            ["Lease Provision", "2027 Renewal Term", "Required Notice / Grace"],
            ["Late Rent Penalty", "$100 initial fee + $25/day thereafter (max $350/mo)", "2-day grace period (fee starts on 3rd)"],
            ["Subletting / Assignment", "$400 administrative transfer fee + approval", "90 days advance written notice"],
            ["Early Lease Termination", "Buyout equal to 3 months' rent ($4,455)", "60 days advance written notice"],
            ["Pet Authorization", "$50/month pet rent + $350 non-refundable fee", "Written approval prior to move-in"],
            ["Auto-Renewal Clause", "Automatically renews for 12 months unless opted out", "90 days prior written opt-out notice"],
        ]
    )
    builder.add_heading("3. Mandatory Arbitration & Auto-Renewal", level=2)
    builder.add_paragraph(
        "This lease automatically renews for an additional 12-month term at prevailing market rent unless "
        "Tenant delivers written non-renewal notice at least 90 days before expiration. "
        "All disputes arising under this agreement shall be resolved exclusively by binding individual arbitration, "
        "waiving jury trial and class-action rights."
    )
    return builder.finalize_bytes()


MAX_PASTED_SOURCE_CHARS = 200_000


def plain_text_to_pdf_bytes(
    raw_text: str,
    title: Optional[str] = None,
    max_pages: int = _MAX_CONVERTED_PAGES,
) -> tuple[bytes, str]:
    """Convert pasted plain text (email, policy, clause excerpt) into a clean searchable PDF."""
    cleaned = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) < 20:
        raise PDFValidationError(
            "Pasted source text is too short. Please paste at least 20 characters."
        )
    if len(cleaned) > MAX_PASTED_SOURCE_CHARS:
        raise PDFValidationError(
            f"Pasted source text exceeds the {MAX_PASTED_SOURCE_CHARS:,}-character limit."
        )

    lines = cleaned.splitlines()
    derived_title = (title or "").strip()
    if not derived_title:
        first_non_empty = next((ln.strip().lstrip("# ").strip() for ln in lines if ln.strip()), "")
        if 4 <= len(first_non_empty) <= 90:
            derived_title = first_non_empty
        else:
            derived_title = "Pasted Source Text"

    builder = _ConvertedPDFBuilder(
        title=derived_title[:120],
        subtitle=f"Pasted plain-text source  |  {len(cleaned):,} characters",
        max_pages=max_pages,
    )

    para_buf: list[str] = []

    def _flush_para() -> None:
        if not para_buf:
            return
        text_block = " ".join(para_buf).strip()
        para_buf.clear()
        if text_block:
            builder.add_paragraph(text_block)

    for raw_line in lines:
        ln = raw_line.strip()
        if not ln:
            _flush_para()
            continue
        if ln.startswith("### "):
            _flush_para()
            builder.add_heading(ln[4:].strip(), level=3)
        elif ln.startswith("## "):
            _flush_para()
            builder.add_heading(ln[3:].strip(), level=2)
        elif ln.startswith("# "):
            _flush_para()
            builder.add_heading(ln[2:].strip(), level=2)
        elif re.match(r"^([-*•]|\d+[.)])\s+", ln):
            _flush_para()
            builder.add_paragraph(ln, spacing=4.2)
        else:
            para_buf.append(ln)
    _flush_para()

    return builder.finalize_bytes(), derived_title[:120]


def export_compare_pdf(compare: object) -> bytes:
    """Render a CJK-safe executive PDF diff report for a DocumentCompareResponse."""
    v1_title = str(getattr(compare, "v1_title", "Version 1"))
    v2_title = str(getattr(compare, "v2_title", "Version 2"))
    v1_pages = int(getattr(compare, "v1_page_count", 0))
    v2_pages = int(getattr(compare, "v2_page_count", 0))
    summary = str(getattr(compare, "summary", ""))
    changes = list(getattr(compare, "changes", []) or [])

    builder = _ConvertedPDFBuilder(
        title="ClaimAudit — Version Diff Report",
        subtitle=f"{v1_title} ({v1_pages}p)  ->  {v2_title} ({v2_pages}p)",
        max_pages=30,
    )
    if summary:
        builder.add_heading("Executive Summary", level=2)
        builder.add_paragraph(summary, fontsize=9.8, spacing=8.0)

    builder.add_table(
        [
            ["Total Changes", "High Risk", "Numeric", "Added", "Removed", "Modified"],
            [
                str(len(changes)),
                str(getattr(compare, "high_risk_count", 0)),
                str(getattr(compare, "numeric_change_count", 0)),
                str(getattr(compare, "added_count", 0)),
                str(getattr(compare, "removed_count", 0)),
                str(getattr(compare, "modified_count", 0)),
            ],
        ]
    )

    builder.add_heading(f"Verified Material Changes ({len(changes)})", level=2)
    if not changes:
        builder.add_paragraph("No material differences were detected between v1 and v2.")
        return builder.finalize_bytes()

    type_labels = {
        "numeric_change": "NUMERIC",
        "added": "ADDED",
        "removed": "REMOVED",
        "modified": "MODIFIED",
    }
    for idx, ch in enumerate(changes, start=1):
        ch_type = type_labels.get(str(getattr(ch, "change_type", "modified")), "MODIFIED")
        sev_raw = getattr(ch, "severity", "MEDIUM")
        sev = sev_raw.value if hasattr(sev_raw, "value") else str(sev_raw)
        ch_title = str(getattr(ch, "title", f"Change {idx}"))
        builder.add_heading(f"{idx}. [{ch_type} · {sev}] {ch_title}", level=3)

        v1_val = getattr(ch, "v1_value", None)
        v2_val = getattr(ch, "v2_value", None)
        if v1_val or v2_val:
            builder.add_paragraph(
                f"Value change: {v1_val or 'None'}  ->  {v2_val or 'Removed'}",
                fontsize=9.2,
                color=(0.55, 0.12, 0.12) if sev == "HIGH" else (0.12, 0.32, 0.55),
                spacing=3.5,
            )

        impact = str(getattr(ch, "impact", "") or "").strip()
        if impact:
            builder.add_paragraph(f"Impact: {impact}", fontsize=9.3, spacing=3.5)

        v1_q = getattr(ch, "v1_quote", None)
        v1_p = getattr(ch, "v1_page", None)
        if v1_q:
            tag = f"v1 (p.{v1_p})" if v1_p else "v1"
            v_mark = " [verified]" if getattr(ch, "v1_verified", False) else ""
            builder.add_paragraph(
                f'{tag}{v_mark}: "{v1_q}"',
                fontsize=8.6,
                color=(0.35, 0.35, 0.38),
                spacing=2.8,
            )

        v2_q = getattr(ch, "v2_quote", None)
        v2_p = getattr(ch, "v2_page", None)
        if v2_q:
            tag = f"v2 (p.{v2_p})" if v2_p else "v2"
            v_mark = " [verified]" if getattr(ch, "v2_verified", False) else ""
            builder.add_paragraph(
                f'{tag}{v_mark}: "{v2_q}"',
                fontsize=8.6,
                color=(0.2, 0.38, 0.25),
                spacing=6.5,
            )

    builder.add_paragraph(
        "Generated by ClaimAudit. Cited excerpts are checked deterministically against v1 and v2 source pages.",
        fontsize=8.0,
        color=(0.5, 0.5, 0.54),
        spacing=4.0,
    )
    return builder.finalize_bytes()
