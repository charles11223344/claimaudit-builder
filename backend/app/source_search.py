"""Authoritative document discovery for ClaimAudit (SEC EDGAR, arXiv, Serper Google Search, and Keenable).

Resolves natural-language company/paper/article queries into public URLs validated by
ClaimAudit's SSRF guardrails, and extracts focused pages when SEC filings or papers
exceed per-audit page limits.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from difflib import get_close_matches
from typing import Optional
from urllib.parse import quote_plus, urlparse

import httpx
import pymupdf as fitz  # PyMuPDF

from .config import settings
from .doc_converters import (
    _SEC_COMPLIANT_USER_AGENT,
    normalize_document_source_url,
    validate_public_fetch_url,
)
from .pdf_engine import PDFValidationError, _format_compact_page_range, slice_pdf_pages

logger = logging.getLogger(__name__)

_SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SEC_SUBMISSIONS_TMPL = "https://data.sec.gov/submissions/CIK{cik10}.json"
_ARXIV_API_URL = "https://export.arxiv.org/api/query"
_SEARCH_TIMEOUT = httpx.Timeout(connect=8.0, read=15.0, write=8.0, pool=8.0)

# In-memory cache of SEC company tickers JSON (ticker/title -> cik, ticker, title)
_sec_tickers_cache: list[dict[str, str]] = []
_sec_tickers_loaded_at: float = 0.0
_SEC_CACHE_TTL_SECONDS = 86_400.0

_COMMON_COMPANY_ALIASES: dict[str, str] = {
    "microsoft": "MSFT",
    "msft": "MSFT",
    "微软": "MSFT",
    "apple": "AAPL",
    "aapl": "AAPL",
    "苹果": "AAPL",
    "nvidia": "NVDA",
    "nvda": "NVDA",
    "英伟达": "NVDA",
    "alphabet": "GOOGL",
    "google": "GOOGL",
    "googl": "GOOGL",
    "goog": "GOOG",
    "谷歌": "GOOGL",
    "amazon": "AMZN",
    "amzn": "AMZN",
    "亚马逊": "AMZN",
    "tesla": "TSLA",
    "tsla": "TSLA",
    "特斯拉": "TSLA",
    "meta": "META",
    "facebook": "META",
    "脸书": "META",
    "netflix": "NFLX",
    "nflx": "NFLX",
    "奈飞": "NFLX",
    "oracle": "ORCL",
    "orcl": "ORCL",
    "甲骨文": "ORCL",
    "amd": "AMD",
    "intel": "INTC",
    "intc": "INTC",
    "英特尔": "INTC",
    "broadcom": "AVGO",
    "avgo": "AVGO",
    "博通": "AVGO",
    "salesforce": "CRM",
    "crm": "CRM",
    "adobe": "ADBE",
    "adbe": "ADBE",
    "snowflake": "SNOW",
    "snow": "SNOW",
    "palantir": "PLTR",
    "pltr": "PLTR",
    "tsmc": "TSM",
    "tsm": "TSM",
    "台积电": "TSM",
    "walmart": "WMT",
    "wmt": "WMT",
    "沃尔玛": "WMT",
    "costco": "COST",
    "cost": "COST",
    "jpmorgan": "JPM",
    "jpm": "JPM",
    "摩根大通": "JPM",
    "visa": "V",
    "uber": "UBER",
    "airbnb": "ABNB",
    "servicenow": "NOW",
    "crowdstrike": "CRWD",
    "datadog": "DDOG",
    "ibm": "IBM",
    "qualcomm": "QCOM",
    "qcom": "QCOM",
    "高通": "QCOM",
    "eli lilly": "LLY",
    "lilly": "LLY",
    "礼来": "LLY",
    "berkshire": "BRK-B",
    "伯克希尔": "BRK-B",
}


@dataclass(frozen=True)
class SourceSearchCandidate:
    """Resolved public source document candidate returned by SEC, arXiv, or Keenable."""

    title: str
    url: str
    source_kind: str  # sec_edgar | arxiv | web
    search_provider: str  # sec_edgar | arxiv | keenable | mock
    snippet: str = ""
    filing_date: Optional[str] = None
    form_type: Optional[str] = None


def _resolve_alias_ticker(company_or_ticker: str) -> Optional[str]:
    raw = (company_or_ticker or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if low in _COMMON_COMPANY_ALIASES:
        return _COMMON_COMPANY_ALIASES[low]
    for alias, ticker in _COMMON_COMPANY_ALIASES.items():
        if len(alias) >= 2 and alias in low:
            return ticker
    long_aliases = [alias for alias in _COMMON_COMPANY_ALIASES if len(alias) >= 6]
    for tok in re.findall(r"[a-z]{5,}", low):
        close = get_close_matches(tok, long_aliases, n=1, cutoff=0.82)
        if close:
            return _COMMON_COMPANY_ALIASES[close[0]]
    ticker_token = re.fullmatch(r"\$?([A-Za-z]{1,5}(?:\.[AB])?)", raw)
    if ticker_token:
        return ticker_token.group(1).upper()
    return None


async def _load_sec_tickers(client: httpx.AsyncClient) -> list[dict[str, str]]:
    global _sec_tickers_cache, _sec_tickers_loaded_at
    now = time.monotonic()
    if _sec_tickers_cache and (now - _sec_tickers_loaded_at) < _SEC_CACHE_TTL_SECONDS:
        return _sec_tickers_cache

    headers = {
        "User-Agent": _SEC_COMPLIANT_USER_AGENT,
        "Accept": "application/json",
    }
    resp = await client.get(_SEC_TICKERS_URL, headers=headers)
    if not resp.is_success:
        return _sec_tickers_cache
    raw = resp.json()
    entries: list[dict[str, str]] = []
    values = raw.values() if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    for row in values:
        if not isinstance(row, dict):
            continue
        cik_raw = row.get("cik_str")
        ticker = str(row.get("ticker") or "").strip().upper()
        title = str(row.get("title") or "").strip()
        if cik_raw is None or not ticker:
            continue
        try:
            cik_int = int(cik_raw)
        except (TypeError, ValueError):
            continue
        entries.append(
            {
                "cik10": f"{cik_int:010d}",
                "cik_int": str(cik_int),
                "ticker": ticker,
                "title": title,
            }
        )
    if entries:
        _sec_tickers_cache = entries
        _sec_tickers_loaded_at = now
    return entries


def _match_sec_company(
    entries: list[dict[str, str]],
    company_or_ticker: str,
) -> Optional[dict[str, str]]:
    alias_ticker = _resolve_alias_ticker(company_or_ticker)
    if alias_ticker:
        for e in entries:
            if e["ticker"] == alias_ticker:
                return e

    cleaned = re.sub(r"[^a-z0-9\s]", " ", (company_or_ticker or "").lower()).strip()
    if not cleaned:
        return None
    words = [w for w in cleaned.split() if len(w) >= 2]
    if not words:
        return None

    for e in entries:
        t_low = e["title"].lower()
        if cleaned in t_low:
            return e
    for e in entries:
        t_low = e["title"].lower()
        if all(w in t_low for w in words[:3]):
            return e
    return None


async def search_sec_edgar_filing(
    company_or_ticker: str,
    *,
    preferred_forms: tuple[str, ...] = ("10-Q", "10-K", "20-F", "8-K"),
) -> Optional[SourceSearchCandidate]:
    """Look up the latest primary SEC EDGAR filing for a public US/ADR company."""
    target = (company_or_ticker or "").strip()
    if not target:
        return None

    sec_headers = {
        "User-Agent": _SEC_COMPLIANT_USER_AGENT,
        "Accept": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=_SEARCH_TIMEOUT, follow_redirects=False) as client:
            entries = await _load_sec_tickers(client)
            company = _match_sec_company(entries, target)
            if company is None:
                return None

            sub_url = _SEC_SUBMISSIONS_TMPL.format(cik10=company["cik10"])
            sub_resp = await client.get(sub_url, headers=sec_headers)
            if not sub_resp.is_success:
                return None
            payload = sub_resp.json()
    except Exception as exc:
        logger.warning("SEC EDGAR lookup failed for %r: %s", target[:80], exc)
        return None

    recent = ((payload.get("filings") or {}).get("recent") or {})
    forms = recent.get("form") or []
    acc_nums = recent.get("accessionNumber") or []
    primary_docs = recent.get("primaryDocument") or []
    filing_dates = recent.get("filingDate") or []
    descs = recent.get("primaryDocDescription") or []

    n = min(len(forms), len(acc_nums), len(primary_docs))
    # First prefer newest 10-Q/10-K (whichever preferred_forms[0..1] appeared most recently), then fallback
    primary_set = set(preferred_forms[:2]) if len(preferred_forms) >= 2 else set(preferred_forms)
    best_candidate: Optional[SourceSearchCandidate] = None

    def _build_cand(idx: int) -> Optional[SourceSearchCandidate]:
        form_val = str(forms[idx] or "").strip().upper()
        acc = str(acc_nums[idx] or "").strip().replace("-", "")
        doc_name = str(primary_docs[idx] or "").strip()
        if not acc or not doc_name:
            return None
        filing_url = f"https://www.sec.gov/Archives/edgar/data/{company['cik_int']}/{acc}/{doc_name}"
        try:
            validated = validate_public_fetch_url(filing_url)
        except Exception:
            return None
        fdate = str(filing_dates[idx] or "").strip() if idx < len(filing_dates) else None
        desc = str(descs[idx] or "").strip() if idx < len(descs) else ""
        comp_title = str(payload.get("name") or company["title"] or company["ticker"]).strip()
        return SourceSearchCandidate(
            title=f"{comp_title} ({company['ticker']}) — SEC Form {form_val}" + (f" ({fdate})" if fdate else ""),
            url=validated,
            source_kind="sec_edgar",
            search_provider="sec_edgar",
            snippet=desc or f"Official SEC EDGAR {form_val} filing dated {fdate or 'recent'}.",
            filing_date=fdate,
            form_type=form_val,
        )

    for idx in range(n):
        form_val = str(forms[idx] or "").strip().upper()
        if form_val in primary_set:
            cand = _build_cand(idx)
            if cand is not None:
                return cand
        elif best_candidate is None and form_val in preferred_forms:
            best_candidate = _build_cand(idx)

    return best_candidate


async def _fetch_arxiv_feed(client: httpx.AsyncClient, search_query: str, max_results: int) -> list[SourceSearchCandidate]:
    url = (
        f"{_ARXIV_API_URL}?search_query={search_query}"
        f"&start=0&max_results={max_results}&sortBy=relevance&sortOrder=descending"
    )
    try:
        resp = await client.get(url, headers={"User-Agent": _SEC_COMPLIANT_USER_AGENT})
        if not resp.is_success:
            return []
        xml_text = resp.text
    except Exception as exc:
        logger.warning("arXiv API search failed: %s", exc)
        return []

    candidates: list[SourceSearchCandidate] = []
    try:
        root = ET.fromstring(xml_text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("atom:entry", ns):
            id_el = entry.find("atom:id", ns)
            title_el = entry.find("atom:title", ns)
            sum_el = entry.find("atom:summary", ns)
            pub_el = entry.find("atom:published", ns)
            raw_id = (id_el.text or "").strip() if id_el is not None and id_el.text else ""
            if not raw_id:
                continue
            norm_url, _ = normalize_document_source_url(raw_id)
            try:
                validated = validate_public_fetch_url(norm_url)
            except Exception:
                continue
            title = re.sub(r"\s+", " ", (title_el.text or "arXiv Paper")).strip() if title_el is not None else "arXiv Paper"
            summary = re.sub(r"\s+", " ", (sum_el.text or "")).strip()[:260] if sum_el is not None else ""
            pub = (pub_el.text or "")[:10] if pub_el is not None and pub_el.text else None
            candidates.append(
                SourceSearchCandidate(
                    title=title[:180],
                    url=validated,
                    source_kind="arxiv",
                    search_provider="arxiv",
                    snippet=summary,
                    filing_date=pub,
                    form_type="arXiv",
                )
            )
    except ET.ParseError:
        return []
    return candidates


async def search_arxiv_paper(query: str, *, max_results: int = 4) -> list[SourceSearchCandidate]:
    """Query the official public arXiv API for papers matching `query`."""
    cleaned = (query or "").strip()
    if not cleaned:
        return []
    fetch_limit = min(12, max(max_results * 2, 8))

    def _norm_words(value: str) -> list[str]:
        return "".join(ch if ch.isalnum() else " " for ch in (value or "").lower()).split()

    query_words = _norm_words(cleaned)
    query_phrase = " ".join(query_words)
    query_tokens = {tok for tok in query_words if len(tok) >= 2}

    seen_urls: set[str] = set()
    candidates: list[SourceSearchCandidate] = []

    def _merge(items: list[SourceSearchCandidate]) -> None:
        for item in items:
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                candidates.append(item)

    async with httpx.AsyncClient(timeout=_SEARCH_TIMEOUT, follow_redirects=True) as client:
        # 1. Exact title-phrase lookup catches iconic papers like "Attention Is All You Need" cleanly.
        if 2 <= len(query_words) <= 12:
            phrase_query = f"ti:{quote_plus(chr(34) + cleaned[:140].replace(chr(34), '') + chr(34))}"
            _merge(await _fetch_arxiv_feed(client, phrase_query, fetch_limit))

        has_exact = any(query_phrase and " ".join(_norm_words(c.title)) == query_phrase for c in candidates)
        if not has_exact and len(candidates) < max_results:
            # 2. Strict boolean AND across meaningful tokens beats arXiv's implicit OR expansion.
            content_tokens = [w for w in query_words[:8] if len(w) >= 3] or query_words[:8]
            if len(content_tokens) >= 2:
                and_expr = "+AND+".join(f"all:{quote_plus(tok)}" for tok in content_tokens)
                _merge(await _fetch_arxiv_feed(client, and_expr, fetch_limit))

        if not candidates:
            _merge(await _fetch_arxiv_feed(client, f"all:{quote_plus(cleaned[:180])}", fetch_limit))

    def _rank_score(item_with_idx: tuple[int, SourceSearchCandidate]) -> tuple[int, int, int, int]:
        idx, cand = item_with_idx
        title_words = _norm_words(cand.title)
        title_phrase = " ".join(title_words)
        title_tokens = set(title_words)
        exact_title = 1 if (query_phrase and title_phrase == query_phrase) else 0
        phrase_hit = 1 if (query_phrase and query_phrase in title_phrase) else 0
        overlap = len(query_tokens & title_tokens) if query_tokens else 0
        return (exact_title, phrase_hit, overlap, -idx)

    ranked = [cand for _, cand in sorted(enumerate(candidates), key=_rank_score, reverse=True)]
    return ranked[:max_results]


def _candidate_authority_score(cand: SourceSearchCandidate) -> float:
    host = (urlparse(cand.url).hostname or "").lower()
    path = (urlparse(cand.url).path or "").lower()
    score = 0.0
    if host == "sec.gov" or host.endswith(".sec.gov"):
        score += 5.0
    elif host in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        score += 4.5
    elif host.startswith(("investors.", "ir.", "investor.")) or ".gov" in host or ".edu" in host:
        score += 3.0
    if path.endswith(".pdf"):
        score += 1.5
    if any(noisy in host for noisy in ("reddit.com", "quora.com", "pinterest.", "tiktok.com", "instagram.com")):
        score -= 4.0
    return score


def _normalize_web_candidates(
    raw_items: object,
    *,
    search_provider: str,
) -> list[SourceSearchCandidate]:
    """Validate, deduplicate, and authority-rank raw web search hits through SSRF checks."""
    if not isinstance(raw_items, list):
        return []
    candidates: list[SourceSearchCandidate] = []
    seen_urls: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_url = str(item.get("url") or item.get("link") or "").strip()
        if not raw_url:
            continue
        norm_url, kind = normalize_document_source_url(raw_url)
        try:
            validated = validate_public_fetch_url(norm_url)
        except Exception:
            continue
        if validated in seen_urls:
            continue
        seen_urls.add(validated)
        title = re.sub(r"\s+", " ", str(item.get("title") or urlparse(validated).netloc)).strip()[:180]
        snippet = re.sub(
            r"\s+",
            " ",
            str(item.get("snippet") or item.get("description") or ""),
        ).strip()[:280]
        pub = str(item.get("published_at") or item.get("date") or "")[:10] or None
        candidates.append(
            SourceSearchCandidate(
                title=title,
                url=validated,
                source_kind=kind,
                search_provider=search_provider,
                snippet=snippet,
                filing_date=pub,
            )
        )
    candidates.sort(key=_candidate_authority_score, reverse=True)
    return candidates


async def search_serper_web(
    query: str,
    *,
    max_results: int = 5,
) -> list[SourceSearchCandidate]:
    """Query Serper Google Search API when SERPER_API_KEY is configured."""
    cleaned = (query or "").strip()
    api_key = (settings.serper_api_key or "").strip()
    if not cleaned or not api_key:
        return []

    base_url = (settings.serper_base_url or "https://google.serper.dev").rstrip("/")
    endpoint = f"{base_url}/search"
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json", "Accept": "application/json"}
    payload: dict[str, object] = {
        "q": cleaned[:400],
        "num": max(1, min(max_results, 10)),
    }
    if cleaned.isascii():
        payload["gl"] = "us"
    try:
        async with httpx.AsyncClient(timeout=_SEARCH_TIMEOUT, follow_redirects=False) as client:
            resp = await client.post(endpoint, json=payload, headers=headers)
            if not resp.is_success:
                logger.warning("Serper search returned HTTP %s.", resp.status_code)
                return []
            data = resp.json()
    except Exception as exc:
        logger.warning("Serper search request failed: %s", exc)
        return []

    raw_results = data.get("organic") if isinstance(data, dict) else []
    return _normalize_web_candidates(raw_results, search_provider="serper")


async def search_keenable_web(
    query: str,
    *,
    objective: Optional[str] = None,
    site: Optional[str] = None,
    max_results: int = 5,
) -> list[SourceSearchCandidate]:
    """Query Keenable AI Web Search REST API (or keyless public tier) safely."""
    cleaned = (query or "").strip()
    if not cleaned:
        return []

    base_url = (settings.keenable_base_url or "https://api.keenable.ai").rstrip("/")
    api_key = (settings.keenable_api_key or "").strip()

    endpoint = f"{base_url}/v1/search" if api_key else f"{base_url}/v1/search/public"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    else:
        headers["X-Keenable-Title"] = "ClaimAudit"

    payload: dict = {
        "query": cleaned[:400],
        "max_results": max(1, min(max_results, 10)),
    }
    if objective:
        payload["objective"] = objective[:400]
    if site:
        payload["site"] = site[:120]

    try:
        async with httpx.AsyncClient(timeout=_SEARCH_TIMEOUT, follow_redirects=False) as client:
            resp = await client.post(endpoint, json=payload, headers=headers)
            if not resp.is_success:
                logger.warning("Keenable search returned HTTP %s.", resp.status_code)
                return []
            data = resp.json()
    except Exception as exc:
        logger.warning("Keenable search request failed: %s", exc)
        return []

    raw_results = data.get("results") if isinstance(data, dict) else []
    return _normalize_web_candidates(raw_results, search_provider="keenable")


async def search_web_sources(
    query: str,
    *,
    objective: Optional[str] = None,
    max_results: int = 5,
) -> list[SourceSearchCandidate]:
    """Query Serper (when configured) and Keenable in parallel and authority-rank results."""
    tasks = [search_keenable_web(query, objective=objective, max_results=max_results)]
    if (settings.serper_api_key or "").strip():
        tasks.insert(0, search_serper_web(query, max_results=max_results))
    batches = await asyncio.gather(*tasks, return_exceptions=True)

    merged: list[SourceSearchCandidate] = []
    seen_urls: set[str] = set()
    for batch in batches:
        if not isinstance(batch, list):
            continue
        for cand in batch:
            if cand.url not in seen_urls:
                seen_urls.add(cand.url)
                merged.append(cand)
    merged.sort(key=_candidate_authority_score, reverse=True)
    return merged[: max_results * 2]


async def resolve_source_candidates(
    *,
    source_hint: str,
    company_or_topic: str,
    search_query: str,
    preferred_forms: tuple[str, ...] = ("10-Q", "10-K", "20-F", "8-K"),
    objective: Optional[str] = None,
) -> list[SourceSearchCandidate]:
    """Resolve ranked authoritative public document candidates across SEC, arXiv, Serper, and Keenable."""
    hint = (source_hint or "auto").strip().lower()
    ordered: list[SourceSearchCandidate] = []
    seen_urls: set[str] = set()

    def _add(cand: Optional[SourceSearchCandidate]) -> None:
        if cand is None or cand.url in seen_urls:
            return
        seen_urls.add(cand.url)
        ordered.append(cand)

    if hint in {"sec_edgar", "sec", "financial", "earnings"}:
        sec_cand = await search_sec_edgar_filing(
            company_or_topic or search_query,
            preferred_forms=preferred_forms,
        )
        _add(sec_cand)
        if not sec_cand:
            for c in await search_web_sources(
                f"{search_query} investor relations SEC 10-Q 10-K",
                objective=objective,
                max_results=5,
            ):
                _add(c)
        else:
            for c in await search_web_sources(
                search_query,
                objective=objective,
                max_results=3,
            ):
                _add(c)
    elif hint in {"arxiv", "paper", "research"}:
        for c in await search_arxiv_paper(company_or_topic or search_query):
            _add(c)
        for c in await search_web_sources(search_query, objective=objective, max_results=3):
            _add(c)
    else:
        # Auto / web: check SEC first if an unambiguous company alias or filing keyword appears
        if _resolve_alias_ticker(company_or_topic) or any(
            k in search_query.lower()
            for k in ("10-k", "10-q", "earnings", "sec filing", "fiscal", "quarter")
        ):
            sec_cand = await search_sec_edgar_filing(
                company_or_topic or search_query,
                preferred_forms=preferred_forms,
            )
            _add(sec_cand)

        for c in await search_web_sources(search_query, objective=objective, max_results=5):
            _add(c)

        if not ordered and any(
            k in search_query.lower() for k in ("paper", "study", "arxiv", "benchmark", "bleu")
        ):
            for c in await search_arxiv_paper(company_or_topic or search_query):
                _add(c)

    return ordered


def select_focused_pdf_pages(
    pdf_bytes: bytes,
    *,
    focus_query: Optional[str],
    max_pages: int = 15,
    max_file_bytes: int = 30 * 1024 * 1024,
) -> tuple[bytes, Optional[int], Optional[str]]:
    """Slice oversized PDFs (e.g. 120-page 10-K filings) down to the most relevant pages."""
    cap_pages = min(max(1, max_pages), settings.max_pages)
    if len(pdf_bytes) > max_file_bytes:
        raise PDFValidationError(
            f"PDF exceeds maximum allowed size of {max_file_bytes / (1024 * 1024):.0f} MB."
        )

    try:
        src = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PDFValidationError(f"Could not parse PDF file: {exc}") from exc

    try:
        total_pages = src.page_count
        if total_pages <= settings.max_pages:
            return pdf_bytes, None, None

        terms = {
            t
            for t in re.findall(
                r"[a-z0-9\u00c0-\u024f]{2,}|[\u4e00-\u9fff]{2}|[\u3040-\u30ff\uac00-\ud7af]{2,}",
                (focus_query or "").lower(),
            )
            if t not in {"the", "and", "for", "with", "that", "this", "from", "are", "was", "did", "true", "false"}
        }
        chosen: set[int] = {1}
        if total_pages >= 2:
            chosen.add(2)

        scored: list[tuple[float, int]] = []
        scan_limit = min(total_pages, 240)
        for p_idx in range(2, scan_limit):
            text = (src.load_page(p_idx).get_text("text") or "").lower()
            if not text.strip():
                continue
            hits = sum(text.count(t) for t in terms) if terms else 0
            distinct_hits = sum(1 for t in terms if t in text) if terms else 0
            score = distinct_hits * 3.0 + min(hits, 8) * 0.5
            if "%" in text or "$" in text:
                score += 0.6
            if score > 0:
                scored.append((score, p_idx + 1))

        scored.sort(key=lambda item: (-item[0], item[1]))
        for _, page_no in scored:
            if len(chosen) >= cap_pages:
                break
            chosen.add(page_no)

        page_num = 3
        while len(chosen) < min(cap_pages, total_pages) and page_num <= total_pages:
            chosen.add(page_num)
            page_num += 1

        range_spec = _format_compact_page_range(sorted(chosen))
    finally:
        src.close()

    return slice_pdf_pages(
        pdf_bytes,
        range_spec,
        max_pages=settings.max_pages,
        max_file_bytes=max_file_bytes,
    )
