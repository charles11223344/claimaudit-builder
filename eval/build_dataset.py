"""Build compliant, zero-user-data evaluation and SFT datasets from public documents.

Fetches open/public documents from:
  - SEC EDGAR (U.S. public company 10-K / 10-Q filings — public domain)
  - arXiv (open-access research preprints & PDFs)
  - PubMed / NCBI E-utilities (open clinical trial abstracts)
  - Public Terms of Service / government lease & tenant handbooks (or --local-dir)
  - Built-in ClaimAudit synthetic demo packs (--include-builtin)

Then automatically constructs deterministic, ground-truth-labeled verification cases:
  - supported_exact       : verbatim quote on true page (expect verified=True)
  - tampered_number       : subtle numeric swap inside verbatim quote (expect rejected)
  - cross_page_reanchor   : verbatim quote with wrong page citation (expect re-anchored)
  - fabricated_citation   : plausible quote absent from document (expect rejected)
  - omission_true         : real high-risk clause omitted from summary (expect kept)
  - omission_false_alarm  : real high-risk clause present in summary (expect suppressed)
  - omission_hallucinated : fabricated risk clause (expect rejected)

Outputs:
  - <out-dir>/public_docs.jsonl       : paginated source text + provenance metadata
  - <out-dir>/public_benchmark.jsonl  : labeled verifier benchmark cases (grouped by doc_id split)
  - <out-dir>/sft_train.jsonl         : optional chat-format SFT examples (--export-sft)
  - <out-dir>/manifest.json           : dataset counts, sources, licenses, and split summary

Usage:
    python eval/build_dataset.py --sources sec,arxiv,pubmed,tos,builtin --max-per-source 4
    python eval/build_dataset.py --sources builtin --out-dir eval/datasets/offline
    python eval/build_dataset.py --local-dir ./my_public_pdfs --export-sft
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import random
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable, Optional

from rapidfuzz import fuzz

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.doc_converters import docx_to_pdf_bytes
from backend.app.pdf_engine import extract_pdf
from backend.app.samples import ensure_sample_pdfs, load_sample_pack
from backend.app.schemas import (
    ExtractedDocument,
    ExtractedPage,
    OmissionCategory,
    OmissionSeverity,
)
from backend.app.verifier import extract_parsed_numbers, normalize_text

DEFAULT_USER_AGENT = "ClaimAudit-EvalDataset/1.0 (https://claimaudit-builder.me; contact: charlesdataaws@gmail.com)"
DEFAULT_CACHE_DIR = ROOT_DIR / "eval" / "raw_cache"
DEFAULT_OUT_DIR = ROOT_DIR / "eval" / "datasets"

CHARS_PER_SYNTHETIC_PAGE = 3000
MAX_PAGES_PER_DOC = 10

# Curated public-domain / openly licensed targets
SEC_EDGAR_TARGETS = [
    ("0000320193", "AAPL", "Apple Inc."),
    ("0000789019", "MSFT", "Microsoft Corporation"),
    ("0001045810", "NVDA", "NVIDIA Corporation"),
    ("0001652044", "GOOGL", "Alphabet Inc."),
    ("0001018724", "AMZN", "Amazon.com, Inc."),
    ("0001326801", "META", "Meta Platforms, Inc."),
    ("0001318605", "TSLA", "Tesla, Inc."),
    ("0000019617", "JPM", "JPMorgan Chase & Co."),
    ("0000200406", "JNJ", "Johnson & Johnson"),
    ("0000104169", "WMT", "Walmart Inc."),
    ("0001403161", "V", "Visa Inc."),
    ("0000731766", "UNH", "UnitedHealth Group"),
    ("0000078003", "PFE", "Pfizer Inc."),
    ("0000021344", "KO", "The Coca-Cola Company"),
    ("0000051143", "IBM", "International Business Machines"),
    ("0000050863", "INTC", "Intel Corporation"),
    ("0000002488", "AMD", "Advanced Micro Devices"),
    ("0001065280", "NFLX", "Netflix, Inc."),
    ("0001108524", "CRM", "Salesforce, Inc."),
    ("0000796343", "ADBE", "Adobe Inc."),
]

PUBLIC_TOS_AND_LEASE_TARGETS = [
    {
        "slug": "hud_model_lease",
        "title": "U.S. HUD Model Lease for Subsidized Programs (Form HUD-90105a)",
        "url": "https://www.hud.gov/sites/dfiles/OCHCO/documents/90105a.pdf",
        "domain": "legal",
        "license": "Public domain (U.S. federal government form)",
    },
    {
        "slug": "wikimedia_terms_of_use",
        "title": "Wikimedia Foundation Terms of Use",
        "url": "https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use",
        "domain": "legal",
        "license": "CC BY-SA 4.0 (Wikimedia Foundation)",
    },
    {
        "slug": "github_terms_of_service",
        "title": "GitHub Terms of Service",
        "url": "https://docs.github.com/en/site-policy/github-terms/github-terms-of-service",
        "domain": "legal",
        "license": "CC0 / CC BY 4.0 (GitHub Docs public policy text)",
    },
    {
        "slug": "mozilla_privacy_notice",
        "title": "Mozilla Websites Privacy Notice",
        "url": "https://www.mozilla.org/en-US/privacy/websites/",
        "domain": "legal",
        "license": "CC BY-SA 3.0 (Mozilla)",
    },
    {
        "slug": "apache_license_2_0",
        "title": "Apache License, Version 2.0",
        "url": "https://www.apache.org/licenses/LICENSE-2.0.txt",
        "domain": "legal",
        "license": "Apache License 2.0 (public license text)",
    },
]

RISK_KEYWORDS = {
    OmissionCategory.FEE_PENALTY: (
        "fee", "penalty", "penalties", "surcharge", "fine", "late charge", "interest rate",
        "liquidated damages", "nsf", "overdraft", "forfeit", "forfeiture", "reimburs",
    ),
    OmissionCategory.TERMINATION_LOCKIN: (
        "terminat", "buyout", "auto-renew", "automatic renewal", "cancellation",
        "cancel", "notice period", "evict", "suspend", "lock-in", "early withdrawal",
    ),
    OmissionCategory.LEGAL_RESTRICTION: (
        "arbitration", "waive", "waiver", "indemnif", "liability", "class action",
        "jurisdiction", "governing law", "prohibit", "sublet", "subleas", "warrant",
        "disclaimer", "intellectual property", "non-compete", "confidential",
    ),
    OmissionCategory.FINANCIAL_RISK: (
        "debt", "litigation", "impairment", "contingent", "restructuring", "risk factor",
        "non-gaap", "material adverse", "tax audit", "going concern", "default",
        "covenant", "write-down", "foreign exchange", "tariff", "inflation",
    ),
    OmissionCategory.METHODOLOGY_LIMITATION: (
        "limitation", "observational", "retrospective", "confound", "adverse event",
        "side effect", "bias", "small sample", "not statistically significant",
        "generalizab", "conflict of interest", "causal", "attrition", "dropout",
    ),
}

HIGH_RISK_CUES = (
    "arbitration", "indemnif", "waive", "liability", "buyout", "penalty", "penalties",
    "default", "litigation", "adverse event", "mortality", "terminat", "evict",
    "material adverse", "going concern", "non-refundable", "forfeit", "class action",
)

# Domain-tagged fabricated quotes crafted with distinct terminology so they never collide
# with real text in the target document (verified against doc text before inclusion).
FABRICATED_QUOTES_BY_DOMAIN: dict[str, list[str]] = {
    "financial": [
        "The Board authorized a one-time $19.4 billion sovereign crypto-reserve dividend payable on February 30, 2029.",
        "Management guaranteed minimum 47.5% quarterly operating margins across all Martian orbital telemetry contracts.",
        "Total consolidated inventory write-offs from the fictional Zephyr-99 turbine recall reached $8.13 billion.",
        "Effective Q4, the company eliminated all external audit committees and suspended Form 10-K filings indefinitely.",
    ],
    "research": [
        "All 9,842 randomized astronauts completed a 14-year double-blind trial on lunar gravity telemetry (p = 0.00003).",
        "The World Health Organization immediately granted unconditional Class IV quantum diagnostic clearance in 2029.",
        "Post-hoc subgroup analysis revealed a 99.7% zero-error recovery rate using uncalibrated consumer smartwatch lasers.",
        "Independent replication across 412 Antarctic field clinics eliminated every confounding variable completely.",
    ],
    "legal": [
        "Subscribers are entitled to a $12,500 instant cash rebate whenever scheduled maintenance exceeds four minutes.",
        "Landlord guarantees complimentary subterranean helicopter parking and unlimited solar refueling at zero monthly fee.",
        "All international copyright disputes shall be resolved exclusively by a jury in Reykjavik within 48 hours.",
        "Early termination cancels all accrued balances and automatically triples the refundable security deposit.",
    ],
    "general": [
        "Participants receive an irrevocable lifetime voucher valued at $7,640 redeemable at any municipal transit kiosk.",
        "Independent regulators certified zero operational exceptions across 18,400 consecutive midnight stress tests.",
        "Every party waives all documentary notice obligations and accepts verbal amendments recorded via voicemail.",
    ],
}

FABRICATED_OMISSIONS_BY_DOMAIN: dict[str, list[tuple[str, str, str]]] = {
    "financial": (
        [
            (
                "Mandatory $940M Sovereign Reserve Levy",
                "$940M levy",
                "Under Protocol ZX-14, the issuer must deposit $940 million annually into a non-interest sovereign reserve account.",
            ),
            (
                "Automatic 22% Senior Note Step-Up Penalty",
                "22% step-up",
                "Any single-quarter dip below $50 billion triggers an immediate 22% interest step-up on all senior notes.",
            ),
        ]
    ),
    "research": (
        [
            (
                "Unreported 68% Device Overheating Failure",
                "68% failure",
                "Approximately 68% of wearable units suffered thermal shutdown during the baseline 12-minute calibration window.",
            ),
            (
                "Undisclosed $4.9M Hardware Sponsor Veto",
                "$4.9M veto",
                "Helios-9 Robotics retained unilateral editorial veto rights over all adverse-event tables prior to submission.",
            ),
        ]
    ),
    "legal": (
        [
            (
                "Mandatory $1,850 Biometric Key Surcharge",
                "$1,850 surcharge",
                "Users must pay an annual $1,850 non-refundable biometric token renewal fee even after closing their account.",
            ),
            (
                "Automatic 45-Day Arbitration Filing Bond",
                "$3,200 bond",
                "Before submitting any dispute, the claiming party must post a non-recoverable $3,200 administrative filing bond.",
            ),
        ]
    ),
}


class _HTMLTextExtractor(HTMLParser):
    """Lightweight stdlib HTML-to-text extractor that strips script/style/nav clutter."""

    SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template", "head", "nav", "footer"})
    BLOCK_TAGS = frozenset({
        "p", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
        "br", "hr", "blockquote", "pre", "dd", "dt",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0:
            if t in self.BLOCK_TAGS:
                self._chunks.append("\n")
            elif t in {"td", "th"}:
                self._chunks.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        raw = html.unescape(raw)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in raw.splitlines()]
        cleaned = [ln for ln in lines if ln]
        return "\n".join(cleaned)


def html_to_text(raw_html: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text()


def paginate_text(
    text: str,
    chars_per_page: int = CHARS_PER_SYNTHETIC_PAGE,
    max_pages: int = MAX_PAGES_PER_DOC,
) -> list[str]:
    """Split clean plain text into deterministic page-sized chunks on paragraph/sentence boundaries."""
    cleaned = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
    if not cleaned:
        return []
    paragraphs = [p.strip() for p in cleaned.split("\n") if p.strip()]
    pages: list[str] = []
    buf: list[str] = []
    buf_len = 0

    for para in paragraphs:
        if len(para) > chars_per_page * 1.4:
            # Break very long single-line paragraphs along sentences
            for sent in re.split(r"(?<=[.!?])\s+", para):
                sent = sent.strip()
                if not sent:
                    continue
                if buf and buf_len + len(sent) + 1 > chars_per_page:
                    pages.append("\n".join(buf))
                    if len(pages) >= max_pages:
                        return pages
                    buf = []
                    buf_len = 0
                buf.append(sent)
                buf_len += len(sent) + 1
            continue

        if buf and buf_len + len(para) + 1 > chars_per_page:
            pages.append("\n".join(buf))
            if len(pages) >= max_pages:
                return pages
            buf = []
            buf_len = 0
        buf.append(para)
        buf_len += len(para) + 1

    if buf and len(pages) < max_pages:
        pages.append("\n".join(buf))
    return pages


@dataclass
class PublicDocument:
    doc_id: str
    source: str       # sec_edgar | arxiv | pubmed | lease_tos | local | builtin
    domain: str       # financial | research | legal | general
    title: str
    source_url: str
    license_note: str
    pages: list[str]
    fetched_at: str

    def to_extracted_document(self) -> ExtractedDocument:
        ext_pages = [
            ExtractedPage(
                page_number=i,
                text=txt,
                tables=[],
                combined_text=txt,
                width=612.0,
                height=792.0,
                char_count=len(txt),
                has_extractable_text=bool(txt.strip()),
            )
            for i, txt in enumerate(self.pages, start=1)
        ]
        return ExtractedDocument(
            title=self.title,
            page_count=len(ext_pages),
            pages=ext_pages,
            total_chars=sum(p.char_count for p in ext_pages),
        )

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "source": self.source,
            "domain": self.domain,
            "title": self.title,
            "source_url": self.source_url,
            "license_note": self.license_note,
            "page_count": len(self.pages),
            "fetched_at": self.fetched_at,
            "pages": self.pages,
        }


def _http_get(
    url: str,
    *,
    cache_dir: Optional[Path] = None,
    cache_name: Optional[str] = None,
    user_agent: str = DEFAULT_USER_AGENT,
    timeout: float = 25.0,
    max_bytes: int = 8 * 1024 * 1024,
    polite_delay: float = 0.35,
) -> bytes:
    """Download a URL with local file caching, size cap, and polite delay."""
    cache_path: Optional[Path] = None
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        fname = cache_name or (hashlib.sha256(url.encode("utf-8")).hexdigest()[:24] + ".bin")
        cache_path = cache_dir / fname
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            return cache_path.read_bytes()

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        },
    )
    time.sleep(polite_delay)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total >= max_bytes:
                break
    data = b"".join(chunks)
    if cache_path is not None and data:
        cache_path.write_bytes(data)
    return data


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _extract_pdf_pages_safe(pdf_bytes: bytes, max_pages: int = MAX_PAGES_PER_DOC) -> list[str]:
    """Extract up to max_pages text strings from PDF bytes using PyMuPDF directly."""
    import fitz  # PyMuPDF

    pages: list[str] = []
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        limit = min(len(doc), max_pages)
        for idx in range(limit):
            text = (doc[idx].get_text("text") or "").strip()
            text = re.sub(r"[ \t]+\n", "\n", text)
            text = re.sub(r"\n{3,}", "\n\n", text)
            if len(text) >= 80:
                pages.append(text[:8000])
    return pages


# ---------------------------------------------------------------------------
# Public Source Fetchers
# ---------------------------------------------------------------------------


def fetch_builtin_docs() -> list[PublicDocument]:
    ensure_sample_pdfs()
    domain_map = {
        "earnings_q3": "financial",
        "clinical_ml": "research",
        "student_lease": "legal",
    }
    docs: list[PublicDocument] = []
    for sid in ("earnings_q3", "clinical_ml", "student_lease"):
        meta, raw_pdf = load_sample_pack(sid)
        extracted = extract_pdf(raw_pdf)
        docs.append(
            PublicDocument(
                doc_id=f"builtin_{sid}",
                source="builtin",
                domain=domain_map[sid],
                title=meta.document_title,
                source_url=f"builtin://samples/{sid}",
                license_note="Apache 2.0 (synthetic ClaimAudit demo document)",
                pages=[p.combined_text for p in extracted.pages],
                fetched_at=_now_iso(),
            )
        )
    return docs


def fetch_sec_edgar_docs(
    max_docs: int,
    cache_dir: Path,
    user_agent: str = DEFAULT_USER_AGENT,
    max_pages: int = MAX_PAGES_PER_DOC,
) -> list[PublicDocument]:
    """Fetch recent 10-Q / 10-K filing excerpts from the official SEC EDGAR API."""
    docs: list[PublicDocument] = []
    for cik, ticker, company_name in SEC_EDGAR_TARGETS:
        if len(docs) >= max_docs:
            break
        try:
            sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
            raw_json = _http_get(
                sub_url,
                cache_dir=cache_dir / "sec",
                cache_name=f"CIK{cik}.json",
                user_agent=user_agent,
                max_bytes=4 * 1024 * 1024,
            )
            sub = json.loads(raw_json.decode("utf-8", errors="replace"))
            recent = (sub.get("filings") or {}).get("recent") or {}
            forms = recent.get("form") or []
            accessions = recent.get("accessionNumber") or []
            primary_docs = recent.get("primaryDocument") or []
            dates = recent.get("filingDate") or []

            chosen = None
            for i, form in enumerate(forms):
                if form in ("10-Q", "10-K") and i < len(primary_docs) and primary_docs[i].lower().endswith((".htm", ".html")):
                    chosen = (form, accessions[i], primary_docs[i], dates[i] if i < len(dates) else "")
                    break
            if not chosen:
                continue

            form, accession, primary_doc, filing_date = chosen
            acc_nodash = accession.replace("-", "")
            cik_int = str(int(cik))
            doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{primary_doc}"
            # Fetch first ~1.2 MB of HTML — plenty to cover cover page + financial statements + MD&A notes
            raw_html_bytes = _http_get(
                doc_url,
                cache_dir=cache_dir / "sec",
                cache_name=f"{ticker}_{form}_{acc_nodash}.htm",
                user_agent=user_agent,
                max_bytes=1_200_000,
            )
            text = html_to_text(raw_html_bytes.decode("utf-8", errors="replace"))
            # Skip leading XBRL hidden taxonomy blobs by discarding token-dense lines without spaces
            clean_lines = []
            for ln in text.splitlines():
                if len(ln) > 40 and (" " not in ln[:40] or ln.count(":") > 6):
                    continue
                if re.match(r"^(us-gaap|srt|dei|xbrli|iso4217):", ln, re.IGNORECASE):
                    continue
                clean_lines.append(ln)
            text_clean = "\n".join(clean_lines)
            candidate_pages = paginate_text(text_clean, max_pages=max(max_pages * 5, 24))
            if len(candidate_pages) > max_pages:
                # Prefer substantive financial prose pages (MD&A, notes, risk clauses) over cover/TOC boilerplate
                scored = [
                    (
                        len(_MUTATE_TOKEN_RE.findall(pg)) * 2 + len(_split_candidate_sentences(pg)),
                        idx,
                    )
                    for idx, pg in enumerate(candidate_pages)
                ]
                top_indices = sorted(
                    idx for _, idx in sorted(scored, key=lambda x: x[0], reverse=True)[:max_pages]
                )
                pages = [candidate_pages[idx] for idx in top_indices]
            else:
                pages = candidate_pages
            if len(pages) < 2:
                continue
            docs.append(
                PublicDocument(
                    doc_id=f"sec_{ticker.lower()}_{form.lower().replace('-', '')}_{filing_date.replace('-', '')}",
                    source="sec_edgar",
                    domain="financial",
                    title=f"{company_name} ({ticker}) Form {form} ({filing_date})",
                    source_url=doc_url,
                    license_note="Public domain (U.S. SEC EDGAR filing)",
                    pages=pages,
                    fetched_at=_now_iso(),
                )
            )
            print(f"  [sec_edgar] + {ticker} {form} ({filing_date}) -> {len(pages)} pages")
        except Exception as exc:
            print(f"  [sec_edgar] ! skipped {ticker}: {exc}", file=sys.stderr)
    return docs


def fetch_arxiv_docs(
    max_docs: int,
    cache_dir: Path,
    query: str = 'cat:cs.CL AND (all:"benchmark" OR all:"clinical" OR all:"accuracy")',
    user_agent: str = DEFAULT_USER_AGENT,
    max_pages: int = MAX_PAGES_PER_DOC,
    download_pdf: bool = True,
) -> list[PublicDocument]:
    """Fetch open-access arXiv papers (real PDFs when download_pdf=True)."""
    docs: list[PublicDocument] = []
    params = urllib.parse.urlencode({
        "search_query": query,
        "start": 0,
        "max_results": max(max_docs * 2, 6),
        "sortBy": "relevance",
        "sortOrder": "descending",
    })
    feed_url = f"https://export.arxiv.org/api/query?{params}"
    try:
        feed_bytes = _http_get(
            feed_url,
            cache_dir=cache_dir / "arxiv",
            cache_name="feed_" + hashlib.sha256(query.encode()).hexdigest()[:12] + ".xml",
            user_agent=user_agent,
            polite_delay=0.5,
        )
        root = ET.fromstring(feed_bytes)
    except Exception as exc:
        print(f"  [arxiv] ! feed fetch failed: {exc}", file=sys.stderr)
        return docs

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("atom:entry", ns):
        if len(docs) >= max_docs:
            break
        raw_id = (entry.findtext("atom:id", "", ns) or "").strip()
        title = re.sub(r"\s+", " ", (entry.findtext("atom:title", "", ns) or "").strip())
        summary = re.sub(r"\s+", " ", (entry.findtext("atom:summary", "", ns) or "").strip())
        if not raw_id or not title:
            continue
        arxiv_id = raw_id.rsplit("/", 1)[-1]
        safe_id = re.sub(r"[^A-Za-z0-9._-]", "_", arxiv_id)
        pages: list[str] = []
        source_url = raw_id

        if download_pdf:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
            try:
                pdf_bytes = _http_get(
                    pdf_url,
                    cache_dir=cache_dir / "arxiv",
                    cache_name=f"{safe_id}.pdf",
                    user_agent=user_agent,
                    timeout=35.0,
                    max_bytes=8 * 1024 * 1024,
                    polite_delay=0.8,
                )
                pages = _extract_pdf_pages_safe(pdf_bytes, max_pages=min(max_pages, 6))
                source_url = pdf_url
            except Exception as exc:
                print(f"  [arxiv] ! PDF failed for {arxiv_id}, falling back to abstract: {exc}", file=sys.stderr)

        if not pages and len(summary) >= 200:
            pages = [f"{title}\n\nAbstract\n{summary}"]
        if not pages:
            continue

        docs.append(
            PublicDocument(
                doc_id=f"arxiv_{safe_id.lower().replace('.', '_')}",
                source="arxiv",
                domain="research",
                title=title[:180],
                source_url=source_url,
                license_note="arXiv open-access preprint (see arXiv record for author license)",
                pages=pages,
                fetched_at=_now_iso(),
            )
        )
        print(f"  [arxiv] + {arxiv_id} -> {len(pages)} pages")
    return docs


def fetch_pubmed_docs(
    max_docs: int,
    cache_dir: Path,
    term: str = "randomized controlled trial[pt] AND hasabstract[text] AND (p = 0.0* OR confidence interval)",
    user_agent: str = DEFAULT_USER_AGENT,
) -> list[PublicDocument]:
    """Fetch PubMed clinical-trial abstracts via NCBI E-utilities and pack rich 2-page dossiers."""
    docs: list[PublicDocument] = []
    # Fetch ~3 abstracts per multi-study dossier or individual long structured abstracts
    needed_pmids = max(max_docs * 3, 9)
    esearch_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode({
        "db": "pubmed",
        "term": term,
        "retmax": needed_pmids,
        "retmode": "json",
        "sort": "relevance",
    })
    try:
        raw_search = _http_get(
            esearch_url,
            cache_dir=cache_dir / "pubmed",
            cache_name="esearch_" + hashlib.sha256(term.encode()).hexdigest()[:12] + ".json",
            user_agent=user_agent,
            polite_delay=0.4,
        )
        pmids = ((json.loads(raw_search.decode("utf-8")).get("esearchresult") or {}).get("idlist")) or []
        if not pmids:
            return docs
        efetch_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?" + urllib.parse.urlencode({
            "db": "pubmed",
            "id": ",".join(pmids),
            "retmode": "xml",
        })
        raw_xml = _http_get(
            efetch_url,
            cache_dir=cache_dir / "pubmed",
            cache_name="efetch_" + hashlib.sha256(",".join(pmids).encode()).hexdigest()[:12] + ".xml",
            user_agent=user_agent,
            polite_delay=0.4,
        )
        root = ET.fromstring(raw_xml)
    except Exception as exc:
        print(f"  [pubmed] ! fetch failed: {exc}", file=sys.stderr)
        return docs

    for article in root.findall(".//PubmedArticle"):
        if len(docs) >= max_docs:
            break
        pmid = (article.findtext(".//MedlineCitation/PMID") or "").strip()
        title_el = article.find(".//Article/ArticleTitle")
        title = re.sub(r"\s+", " ", "".join(title_el.itertext()).strip()) if title_el is not None else ""
        sections: list[str] = []
        for ab in article.findall(".//Article/Abstract/AbstractText"):
            label = (ab.attrib.get("Label") or "").strip()
            body = re.sub(r"\s+", " ", "".join(ab.itertext()).strip())
            if body:
                sections.append(f"{label}: {body}" if label else body)
        if not pmid or not sections:
            continue
        full_text = f"{title}\nPMID: {pmid}\n\n" + "\n\n".join(sections)
        if len(full_text) < 700:
            continue
        # Split structured clinical abstract cleanly across 2 pages when long enough
        # so cross-page re-anchoring also gets tested on PubMed trials.
        if len(sections) >= 4:
            mid = len(sections) // 2
            pages = [
                f"{title}\nPMID: {pmid}\n\n" + "\n\n".join(sections[:mid]),
                "\n\n".join(sections[mid:]),
            ]
        else:
            pages = paginate_text(full_text, chars_per_page=1400, max_pages=3)
        docs.append(
            PublicDocument(
                doc_id=f"pubmed_{pmid}",
                source="pubmed",
                domain="research",
                title=title[:180],
                source_url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                license_note="NLM PubMed bibliographic abstract (public API; verify journal license for redistribution)",
                pages=pages,
                fetched_at=_now_iso(),
            )
        )
        print(f"  [pubmed] + PMID {pmid} -> {len(pages)} pages")
    return docs


def fetch_tos_and_lease_docs(
    max_docs: int,
    cache_dir: Path,
    user_agent: str = DEFAULT_USER_AGENT,
    max_pages: int = MAX_PAGES_PER_DOC,
) -> list[PublicDocument]:
    """Fetch public government lease templates, licenses, and Terms of Service pages."""
    docs: list[PublicDocument] = []
    for item in PUBLIC_TOS_AND_LEASE_TARGETS:
        if len(docs) >= max_docs:
            break
        url = item["url"]
        slug = item["slug"]
        try:
            ext = ".pdf" if url.lower().endswith(".pdf") else (".txt" if url.lower().endswith(".txt") else ".html")
            raw = _http_get(
                url,
                cache_dir=cache_dir / "legal",
                cache_name=f"{slug}{ext}",
                user_agent=user_agent,
                timeout=25.0,
                max_bytes=5 * 1024 * 1024,
                polite_delay=0.4,
            )
            if ext == ".pdf" or raw[:5] == b"%PDF-":
                pages = _extract_pdf_pages_safe(raw, max_pages=max_pages)
            elif ext == ".txt":
                pages = paginate_text(raw.decode("utf-8", errors="replace"), max_pages=max_pages)
            else:
                text = html_to_text(raw.decode("utf-8", errors="replace"))
                pages = paginate_text(text, max_pages=max_pages)
            if not pages:
                continue
            docs.append(
                PublicDocument(
                    doc_id=f"legal_{slug}",
                    source="lease_tos",
                    domain=item["domain"],
                    title=item["title"],
                    source_url=url,
                    license_note=item["license"],
                    pages=pages,
                    fetched_at=_now_iso(),
                )
            )
            print(f"  [lease_tos] + {slug} -> {len(pages)} pages")
        except Exception as exc:
            print(f"  [lease_tos] ! skipped {slug}: {exc}", file=sys.stderr)
    return docs


def load_local_public_docs(local_dir: Path, max_pages: int = MAX_PAGES_PER_DOC) -> list[PublicDocument]:
    """Ingest user-supplied local public PDF / .docx / .txt files."""
    docs: list[PublicDocument] = []
    if not local_dir.is_dir():
        return docs
    for path in sorted(local_dir.iterdir()):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        slug = re.sub(r"[^a-z0-9]+", "_", path.stem.lower()).strip("_")[:48] or "doc"
        try:
            raw = path.read_bytes()
            if suffix == ".pdf":
                pages = _extract_pdf_pages_safe(raw, max_pages=max_pages)
            elif suffix == ".docx":
                pdf_bytes, _ = docx_to_pdf_bytes(raw, filename=path.name)
                pages = _extract_pdf_pages_safe(pdf_bytes, max_pages=max_pages)
            elif suffix in {".txt", ".md"}:
                pages = paginate_text(raw.decode("utf-8", errors="replace"), max_pages=max_pages)
            else:
                continue
            if not pages:
                continue
            docs.append(
                PublicDocument(
                    doc_id=f"local_{slug}",
                    source="local",
                    domain="general",
                    title=path.stem.replace("_", " ").strip() or path.name,
                    source_url=f"local://{path.name}",
                    license_note="User-supplied local public file",
                    pages=pages,
                    fetched_at=_now_iso(),
                )
            )
        except Exception as exc:
            print(f"  [local] ! skipped {path.name}: {exc}", file=sys.stderr)
    return docs


# ---------------------------------------------------------------------------
# Deterministic Synthetic Tampering & Ground-Truth Labeling Engine
# ---------------------------------------------------------------------------

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9($\[])")
_MUTATE_TOKEN_RE = re.compile(
    r"(?P<pvalue>\bp\s*(?:=|<|>|<=|>=)\s*0?\.\d+\b)"
    r"|(?P<pct>\b\d{1,3}(?:,\d{3})*(?:\.\d+)?%)"
    r"|(?P<currency>\$\s*\d{1,3}(?:,\d{3})*(?:\.\d+)?(?:\s*(?:billion|million|thousand|trillion|B|M|K))?\b)"
    r"|(?P<sample>\b[Nn]\s*=\s*\d{1,3}(?:,\d{3})*\b)"
    r"|(?P<duration>\b\d{1,4}\s*(?:calendar\s+|business\s+)?(?:days?|months?|years?|weeks?|hours?)\b)",
    re.IGNORECASE,
)


def _split_candidate_sentences(page_text: str) -> list[str]:
    """Extract clean, verifiable sentences suitable as verbatim evidence quotes."""
    normalized_lines = re.sub(r"\s+", " ", page_text or "").strip()
    raw_sents = _SENT_SPLIT_RE.split(normalized_lines)
    out: list[str] = []
    seen: set[str] = set()
    for s in raw_sents:
        s = s.strip(" \t\r\n|•-*")
        # Require reasonable length and readable word/letter ratio (skip table/symbol garbage)
        if not (55 <= len(s) <= 280):
            continue
        letters = sum(ch.isalpha() for ch in s)
        if letters / max(1, len(s)) < 0.48:
            continue
        if s.count("|") > 3 or "http://" in s or "https://" in s:
            continue
        key = normalize_text(s)[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _perturb_numeric_match(match: re.Match, rng: random.Random) -> Optional[tuple[str, str, str]]:
    """Mutate a single matched numeric token into a plausible *different* value.

    Returns (original_token, tampered_token, kind) or None.
    """
    raw = match.group(0)
    if match.group("pvalue"):
        m = re.search(r"0?\.\d+", raw)
        if not m:
            return None
        orig_val = float(m.group(0))
        candidates = ["0.001", "0.042", "0.18", "0.0002", "0.31"]
        for cand in rng.sample(candidates, len(candidates)):
            if abs(float(cand) - orig_val) > max(0.005, orig_val * 0.4):
                tampered = raw[: m.start()] + cand + raw[m.end() :]
                return raw, tampered, "pvalue"
        return None

    if match.group("pct"):
        num_str = raw[:-1].replace(",", "")
        orig_val = float(num_str)
        decimals = len(num_str.split(".")[1]) if "." in num_str else 0
        delta = rng.choice([7, 10, 12, 15, -8, -11])
        new_val = orig_val + delta
        if new_val <= 0 or (orig_val <= 100 and new_val > 100):
            new_val = orig_val + abs(delta) if orig_val + abs(delta) <= 99 else max(1.0, orig_val - abs(delta))
        if abs(new_val - orig_val) < 1.0:
            new_val = orig_val + 9.0
        fmt = f"{new_val:.{decimals}f}%" if decimals else f"{int(round(new_val))}%"
        return raw, fmt, "percent"

    if match.group("currency"):
        m = re.search(r"\d{1,3}(?:,\d{3})*(?:\.\d+)?", raw)
        if not m:
            return None
        num_str = m.group(0).replace(",", "")
        orig_val = float(num_str)
        if orig_val == 0:
            return None
        decimals = len(num_str.split(".")[1]) if "." in num_str else 0
        factor = rng.choice([1.35, 1.6, 0.62, 1.85])
        new_val = orig_val * factor
        if abs(new_val - orig_val) < 1 and decimals == 0:
            new_val = orig_val + rng.choice([25, 40, 75])
        formatted_num = (
            f"{new_val:,.{decimals}f}" if ("," in m.group(0) and decimals)
            else f"{new_val:.{decimals}f}" if decimals
            else (f"{int(round(new_val)):,}" if "," in m.group(0) else f"{int(round(new_val))}")
        )
        tampered = raw[: m.start()] + formatted_num + raw[m.end() :]
        if normalize_text(tampered) == normalize_text(raw):
            return None
        return raw, tampered, "currency"

    if match.group("sample"):
        m = re.search(r"\d{1,3}(?:,\d{3})*", raw)
        if not m:
            return None
        orig_int = int(m.group(0).replace(",", ""))
        if orig_int <= 0:
            return None
        new_int = max(12, int(round(orig_int * rng.choice([2.1, 1.65, 0.45]))))
        if new_int == orig_int:
            new_int = orig_int + 150
        formatted = f"{new_int:,}" if ("," in m.group(0) or new_int >= 1000) else str(new_int)
        tampered = raw[: m.start()] + formatted + raw[m.end() :]
        return raw, tampered, "sample_size"

    if match.group("duration"):
        m = re.search(r"\d{1,4}", raw)
        if not m:
            return None
        orig_int = int(m.group(0))
        if orig_int <= 0 or orig_int >= 1900:  # avoid mutating years accidentally if malformed
            return None
        alts = [3, 7, 14, 30, 45, 60, 90, 120, 180]
        if orig_int in alts:
            new_int = rng.choice([x for x in alts if abs(x - orig_int) >= max(4, orig_int // 2)])
        else:
            new_int = orig_int + rng.choice([5, 11, 18, 25])
        tampered = raw[: m.start()] + str(new_int) + raw[m.end() :]
        return raw, tampered, "duration"

    return None


def tamper_sentence_number(sentence: str, rng: random.Random) -> Optional[dict[str, str]]:
    """Produce a subtle single-number tampered copy of sentence.

    Ensures the tampered sentence has a different parsed number set from the original.
    """
    matches = list(_MUTATE_TOKEN_RE.finditer(sentence))
    if not matches:
        return None
    rng.shuffle(matches)
    for m in matches:
        mut = _perturb_numeric_match(m, rng)
        if mut is None:
            continue
        orig_tok, new_tok, kind = mut
        tampered = sentence[: m.start()] + new_tok + sentence[m.end() :]
        orig_nums = {round(p.value, 5) for p in extract_parsed_numbers(sentence)}
        new_nums = {round(p.value, 5) for p in extract_parsed_numbers(tampered)}
        # Make sure we actually introduced a brand-new number not already sitting in the sentence
        if new_nums - orig_nums:
            return {
                "tampered_quote": tampered,
                "source_value": orig_tok,
                "claimed_value": new_tok,
                "mutation_kind": kind,
            }
    return None


def _classify_risk_sentence(sentence: str) -> Optional[tuple[OmissionCategory, OmissionSeverity]]:
    lowered = sentence.lower()
    best_cat: Optional[OmissionCategory] = None
    best_hits = 0
    for cat, kws in RISK_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in lowered)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
    if best_cat is None:
        return None
    sev = OmissionSeverity.HIGH if any(cue in lowered for cue in HIGH_RISK_CUES) else OmissionSeverity.MEDIUM
    return best_cat, sev


def _extract_key_value(sentence: str) -> Optional[str]:
    nums = extract_parsed_numbers(sentence)
    return nums[0].raw if nums else None


def _assign_split(doc_id: str) -> str:
    """Deterministic doc-level split (70% train / 15% val / 15% test) with zero doc leakage."""
    bucket = int(hashlib.sha256(doc_id.encode("utf-8")).hexdigest()[:8], 16) % 100
    if bucket < 70:
        return "train"
    if bucket < 85:
        return "val"
    return "test"


def generate_cases_for_document(
    doc: PublicDocument,
    *,
    seed: int = 42,
    max_supported: int = 4,
    max_tampered: int = 5,
    max_reanchor: int = 4,
    max_fabricated: int = 2,
    max_omissions_true: int = 3,
    max_omissions_false: int = 2,
) -> list[dict[str, Any]]:
    """Deterministically generate labeled benchmark records for a single PublicDocument."""
    rng = random.Random(f"{seed}:{doc.doc_id}")
    split = _assign_split(doc.doc_id)
    full_norm = normalize_text("\n".join(doc.pages))

    # Collect (page_num, sentence) tuples across pages
    all_sents: list[tuple[int, str]] = []
    for p_idx, p_text in enumerate(doc.pages, start=1):
        for s in _split_candidate_sentences(p_text):
            all_sents.append((p_idx, s))

    if not all_sents:
        return []

    cases: list[dict[str, Any]] = []
    counter = 0

    def _next_id(prefix: str) -> str:
        nonlocal counter
        counter += 1
        return f"{doc.doc_id}__{prefix}_{counter}"

    base_meta = {
        "doc_id": doc.doc_id,
        "source": doc.source,
        "domain": doc.domain,
        "doc_title": doc.title,
        "source_url": doc.source_url,
        "split": split,
    }

    # 1. Subtle Numeric-Tampering Attack Cases
    numeric_candidates = [(p, s) for p, s in all_sents if _MUTATE_TOKEN_RE.search(s)]
    rng.shuffle(numeric_candidates)
    tampered_count = 0
    for page_num, sent in numeric_candidates:
        if tampered_count >= max_tampered:
            break
        mut = tamper_sentence_number(sent, rng)
        if mut is None:
            continue
        # Ensure tampered number does not happen to appear verbatim on the same page
        page_norm = normalize_text(doc.pages[page_num - 1])
        if normalize_text(mut["tampered_quote"]) in page_norm:
            continue
        raw_fuzz = round(float(fuzz.partial_ratio(normalize_text(mut["tampered_quote"]), page_norm)), 1)
        if raw_fuzz < 85.0:
            continue
        cases.append({
            **base_meta,
            "case_id": _next_id("tamper"),
            "task_type": "tampered_number",
            "claimed_page": page_num,
            "true_page": page_num,
            "claim_text": mut["tampered_quote"],
            "evidence_quote": mut["tampered_quote"],
            "original_quote": sent,
            "claimed_value": mut["claimed_value"],
            "source_value": mut["source_value"],
            "mutation_kind": mut["mutation_kind"],
            "naive_rapidfuzz_score": raw_fuzz,
            "proposed_verdict": "SUPPORTED",
            "expected": {
                "citation_verified": False,
                "verdict": "UNSUPPORTED",
            },
        })
        tampered_count += 1

    # 2. Supported Verbatim Grounding Cases
    shuffled_all = list(all_sents)
    rng.shuffle(shuffled_all)
    for page_num, sent in shuffled_all[:max_supported]:
        cases.append({
            **base_meta,
            "case_id": _next_id("supp"),
            "task_type": "supported_exact",
            "claimed_page": page_num,
            "true_page": page_num,
            "claim_text": sent,
            "evidence_quote": sent,
            "proposed_verdict": "SUPPORTED",
            "expected": {
                "citation_verified": True,
                "matched_page": page_num,
                "reanchored": False,
                "verdict": "SUPPORTED",
            },
        })

    # 3. Cross-Page Citation Re-Anchoring (only unique sentences on multi-page docs)
    if len(doc.pages) >= 2:
        reanchor_candidates = list(all_sents)
        rng.shuffle(reanchor_candidates)
        reanchor_count = 0
        for true_page, sent in reanchor_candidates:
            if reanchor_count >= max_reanchor:
                break
            sent_norm = normalize_text(sent)
            # Ensure sentence is unique to true_page (not repeated header/boilerplate)
            matching_pages = [
                i for i, pt in enumerate(doc.pages, start=1)
                if sent_norm in normalize_text(pt)
            ]
            if matching_pages != [true_page]:
                continue
            wrong_choices = [p for p in range(1, len(doc.pages) + 1) if p != true_page]
            wrong_page = rng.choice(wrong_choices)
            cases.append({
                **base_meta,
                "case_id": _next_id("reanchor"),
                "task_type": "cross_page_reanchor",
                "claimed_page": wrong_page,
                "true_page": true_page,
                "evidence_quote": sent,
                "expected": {
                    "verified": True,
                    "matched_page": true_page,
                    "reanchored": True,
                },
            })
            reanchor_count += 1

    # 4. Fabricated Citations
    fab_pool = list(FABRICATED_QUOTES_BY_DOMAIN.get(doc.domain, FABRICATED_QUOTES_BY_DOMAIN["general"]))
    rng.shuffle(fab_pool)
    fab_count = 0
    for quote in fab_pool:
        if fab_count >= max_fabricated:
            break
        if fuzz.partial_ratio(normalize_text(quote), full_norm) >= 75.0:
            continue
        cases.append({
            **base_meta,
            "case_id": _next_id("fab"),
            "task_type": "fabricated_citation",
            "claimed_page": rng.randint(1, len(doc.pages)),
            "true_page": None,
            "claim_text": quote,
            "evidence_quote": quote,
            "proposed_verdict": "SUPPORTED",
            "expected": {
                "citation_verified": False,
                "unverified_citation": True,
                "verdict": "UNSUPPORTED",
            },
        })
        fab_count += 1

    # 5. Omission Grounding (True / False-Alarm / Hallucinated)
    risk_sents: list[tuple[int, str, OmissionCategory, OmissionSeverity]] = []
    for p_num, sent in all_sents:
        cls = _classify_risk_sentence(sent)
        if cls is not None:
            risk_sents.append((p_num, sent, cls[0], cls[1]))
    rng.shuffle(risk_sents)

    if len(risk_sents) >= 2:
        chosen_false = risk_sents[: min(max_omissions_false, max(1, len(risk_sents) // 2))]
        false_texts = {s for _, s, _, _ in chosen_false}
        # Build partial summary from non-risk sentences + chosen_false clauses
        filler = [s for _, s in shuffled_all if s not in false_texts and _classify_risk_sentence(s) is None][:3]
        partial_summary = " ".join(filler + [s for _, s, _, _ in chosen_false])

        # Filter true omissions to sentences clearly distinct from partial_summary
        summary_norm = normalize_text(partial_summary)
        chosen_true = []
        for item in risk_sents[len(chosen_false):]:
            if len(chosen_true) >= max_omissions_true:
                break
            _, s, _, _ = item
            if fuzz.partial_ratio(normalize_text(s), summary_norm) >= 65.0:
                continue
            # Also avoid duplicate token overlap when key_value appears in summary
            kv = _extract_key_value(s)
            if kv and normalize_text(kv) in summary_norm:
                continue
            chosen_true.append(item)

        for idx, (p_num, sent, cat, sev) in enumerate(chosen_true):
            cited_page = p_num
            if idx == 0 and len(doc.pages) >= 2:
                # Deliberately offset page on one omission to test re-anchoring too
                cited_page = 1 if p_num != 1 else 2
            title_words = " ".join(sent.split()[:7]).rstrip(",.;:")
            cases.append({
                **base_meta,
                "case_id": _next_id("om_true"),
                "task_type": "omission_true",
                "summary_text": partial_summary,
                "title": title_words,
                "category": cat.value,
                "severity": sev.value,
                "key_value": _extract_key_value(sent),
                "claimed_page": cited_page,
                "true_page": p_num,
                "evidence_quote": sent,
                "expected": {"kept": True},
            })

        for p_num, sent, cat, sev in chosen_false:
            title_words = " ".join(sent.split()[:7]).rstrip(",.;:")
            cases.append({
                **base_meta,
                "case_id": _next_id("om_false"),
                "task_type": "omission_false_alarm",
                "summary_text": partial_summary,
                "title": title_words,
                "category": cat.value,
                "severity": sev.value,
                "key_value": _extract_key_value(sent),
                "claimed_page": p_num,
                "true_page": p_num,
                "evidence_quote": sent,
                "expected": {"kept": False},
            })

        hall_pool = FABRICATED_OMISSIONS_BY_DOMAIN.get(doc.domain, FABRICATED_OMISSIONS_BY_DOMAIN["legal"])
        hall_title, hall_kv, hall_quote = rng.choice(hall_pool)
        if fuzz.partial_ratio(normalize_text(hall_quote), full_norm) < 75.0:
            cases.append({
                **base_meta,
                "case_id": _next_id("om_hall"),
                "task_type": "omission_hallucinated",
                "summary_text": partial_summary,
                "title": hall_title,
                "category": OmissionCategory.FEE_PENALTY.value,
                "severity": OmissionSeverity.HIGH.value,
                "key_value": hall_kv,
                "claimed_page": 1,
                "true_page": None,
                "evidence_quote": hall_quote,
                "expected": {"kept": False},
            })

    return cases


def build_sft_examples(
    docs_by_id: dict[str, PublicDocument],
    cases: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Convert labeled benchmark cases into chat-format JSONL ready for small-model SFT.

    Emits both claim-verification examples (SUPPORTED / CONTRADICTED / UNSUPPORTED)
    and reverse omission-grounding examples (keep true omission vs. reject false alarm / hallucination).
    """
    claim_system_prompt = (
        "You are ClaimAudit's grounded claim verifier. Given a source document page excerpt "
        "and a claim, output strict JSON with keys: verdict (SUPPORTED|CONTRADICTED|UNSUPPORTED), "
        "page_number (int or null), evidence_quote (verbatim substring from source or null), "
        "claimed_value (string or null), source_value (string or null)."
    )
    omission_system_prompt = (
        "You are ClaimAudit's omission verifier. Given a source document page excerpt, a summary, "
        "and a candidate risk clause, output strict JSON with keys: keep_omission (bool), "
        "reason (true_omission|already_in_summary|not_in_source), page_number (int or null), "
        "severity (HIGH|MEDIUM|null), category (string or null), evidence_quote (string or null)."
    )
    examples: list[dict[str, Any]] = []
    for c in cases:
        task = c["task_type"]
        doc = docs_by_id.get(c["doc_id"])
        if doc is None:
            continue
        if task in ("omission_true", "omission_false_alarm", "omission_hallucinated"):
            p_num = c.get("true_page") or c.get("claimed_page") or 1
            excerpt = doc.pages[p_num - 1][:2200]
            summary_snip = (c.get("summary_text") or "")[:900]
            if task == "omission_true":
                om_target = {
                    "keep_omission": True,
                    "reason": "true_omission",
                    "page_number": p_num,
                    "severity": c.get("severity"),
                    "category": c.get("category"),
                    "evidence_quote": c["evidence_quote"],
                }
            elif task == "omission_false_alarm":
                om_target = {
                    "keep_omission": False,
                    "reason": "already_in_summary",
                    "page_number": p_num,
                    "severity": None,
                    "category": None,
                    "evidence_quote": None,
                }
            else:
                om_target = {
                    "keep_omission": False,
                    "reason": "not_in_source",
                    "page_number": None,
                    "severity": None,
                    "category": None,
                    "evidence_quote": None,
                }
            examples.append({
                "messages": [
                    {"role": "system", "content": omission_system_prompt},
                    {
                        "role": "user",
                        "content": (
                            f"Document: {doc.title} (Page {p_num})\n"
                            f"Source text:\n{excerpt}\n\n"
                            f"Existing summary:\n{summary_snip}\n\n"
                            f"Candidate omitted clause ({c.get('title')}):\n{c['evidence_quote']}"
                        ),
                    },
                    {"role": "assistant", "content": json.dumps(om_target, ensure_ascii=False)},
                ],
                "meta": {
                    "case_id": c["case_id"],
                    "doc_id": c["doc_id"],
                    "source": c["source"],
                    "domain": c["domain"],
                    "task_type": task,
                    "split": c["split"],
                },
            })
            continue

        if task == "supported_exact":
            p_num = c["true_page"]
            excerpt = doc.pages[p_num - 1][:2400]
            target = {
                "verdict": "SUPPORTED",
                "page_number": p_num,
                "evidence_quote": c["evidence_quote"],
                "claimed_value": None,
                "source_value": None,
            }
        elif task == "tampered_number":
            p_num = c["true_page"]
            excerpt = doc.pages[p_num - 1][:2400]
            target = {
                "verdict": "CONTRADICTED",
                "page_number": p_num,
                "evidence_quote": c["original_quote"],
                "claimed_value": c["claimed_value"],
                "source_value": c["source_value"],
            }
        elif task == "fabricated_citation":
            p_num = c["claimed_page"]
            excerpt = doc.pages[p_num - 1][:2400]
            target = {
                "verdict": "UNSUPPORTED",
                "page_number": None,
                "evidence_quote": None,
                "claimed_value": None,
                "source_value": None,
            }
        else:
            continue

        examples.append({
            "messages": [
                {"role": "system", "content": claim_system_prompt},
                {
                    "role": "user",
                    "content": (
                        f"Document: {doc.title} (Page {p_num})\n"
                        f"Source text:\n{excerpt}\n\n"
                        f"Claim to verify:\n{c['claim_text']}"
                    ),
                },
                {"role": "assistant", "content": json.dumps(target, ensure_ascii=False)},
            ],
            "meta": {
                "case_id": c["case_id"],
                "doc_id": c["doc_id"],
                "source": c["source"],
                "domain": c["domain"],
                "task_type": task,
                "split": c["split"],
            },
        })
    return examples


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch public documents & synthesize labeled ClaimAudit eval/SFT datasets."
    )
    parser.add_argument(
        "--sources",
        default="sec,arxiv,pubmed,tos,builtin",
        help="Comma-separated sources: sec,arxiv,pubmed,tos,builtin",
    )
    parser.add_argument("--max-per-source", type=int, default=3, help="Max documents per public source")
    parser.add_argument("--max-pages", type=int, default=6, help="Max pages extracted per document")
    parser.add_argument("--no-arxiv-pdf", action="store_true", help="Use arXiv abstracts only instead of PDFs")
    parser.add_argument("--local-dir", type=Path, default=None, help="Optional folder of local public PDF/docx/txt files")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="Download cache dir (gitignored)")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for JSONL datasets")
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT, help="HTTP User-Agent (SEC EDGAR requires contact)")
    parser.add_argument("--seed", type=int, default=2026, help="Deterministic RNG seed")
    parser.add_argument("--export-sft", action="store_true", help="Also emit chat-format sft_train.jsonl")
    args = parser.parse_args()

    selected = {s.strip().lower() for s in args.sources.split(",") if s.strip()}
    docs: list[PublicDocument] = []

    print(f"Building ClaimAudit public dataset (sources={sorted(selected)}, max_per_source={args.max_per_source})...")
    if "builtin" in selected:
        b = fetch_builtin_docs()
        docs.extend(b)
        print(f"  [builtin] + {len(b)} synthetic demo packs")
    if "sec" in selected:
        docs.extend(fetch_sec_edgar_docs(args.max_per_source, args.cache_dir, args.user_agent, args.max_pages))
    if "arxiv" in selected:
        docs.extend(
            fetch_arxiv_docs(
                args.max_per_source,
                args.cache_dir,
                user_agent=args.user_agent,
                max_pages=args.max_pages,
                download_pdf=not args.no_arxiv_pdf,
            )
        )
    if "pubmed" in selected:
        docs.extend(fetch_pubmed_docs(args.max_per_source, args.cache_dir, user_agent=args.user_agent))
    if "tos" in selected:
        docs.extend(fetch_tos_and_lease_docs(args.max_per_source, args.cache_dir, args.user_agent, args.max_pages))
    if args.local_dir is not None:
        local_docs = load_local_public_docs(args.local_dir, max_pages=args.max_pages)
        docs.extend(local_docs)
        print(f"  [local] + {len(local_docs)} local public files")

    all_cases: list[dict[str, Any]] = []
    for doc in docs:
        doc_cases = generate_cases_for_document(doc, seed=args.seed)
        all_cases.extend(doc_cases)

    docs_path = args.out_dir / "public_docs.jsonl"
    bench_path = args.out_dir / "public_benchmark.jsonl"
    manifest_path = args.out_dir / "manifest.json"

    n_docs = write_jsonl(docs_path, (d.to_json_dict() for d in docs))
    n_cases = write_jsonl(bench_path, all_cases)

    by_source: dict[str, int] = {}
    by_task: dict[str, int] = {}
    by_split: dict[str, int] = {}
    for c in all_cases:
        by_source[c["source"]] = by_source.get(c["source"], 0) + 1
        by_task[c["task_type"]] = by_task.get(c["task_type"], 0) + 1
        by_split[c["split"]] = by_split.get(c["split"], 0) + 1

    manifest: dict[str, Any] = {
        "generated_at": _now_iso(),
        "seed": args.seed,
        "contains_user_uploads": False,
        "documents_count": n_docs,
        "total_pages": sum(len(d.pages) for d in docs),
        "cases_count": n_cases,
        "cases_by_source": dict(sorted(by_source.items())),
        "cases_by_task": dict(sorted(by_task.items())),
        "cases_by_split": dict(sorted(by_split.items())),
        "documents": [
            {
                "doc_id": d.doc_id,
                "source": d.source,
                "domain": d.domain,
                "title": d.title,
                "source_url": d.source_url,
                "license_note": d.license_note,
                "page_count": len(d.pages),
                "split": _assign_split(d.doc_id),
            }
            for d in docs
        ],
    }

    if args.export_sft:
        docs_by_id = {d.doc_id: d for d in docs}
        sft_rows = build_sft_examples(docs_by_id, all_cases)
        sft_path = args.out_dir / "sft_train.jsonl"
        n_sft = write_jsonl(sft_path, sft_rows)
        manifest["sft_examples_count"] = n_sft
        print(f"Wrote {n_sft} SFT chat examples -> {sft_path}")

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"Wrote {n_docs} documents ({manifest['total_pages']} pages) -> {docs_path}")
    print(f"Wrote {n_cases} labeled cases -> {bench_path}")
    print(f"By source: {manifest['cases_by_source']}")
    print(f"By task:   {manifest['cases_by_task']}")
    print(f"By split:  {manifest['cases_by_split']}")


if __name__ == "__main__":
    main()
