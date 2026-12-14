"""Deterministic anti-hallucination quote verification, numeric diffing, and Trust Score."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from rapidfuzz import fuzz

from .config import settings
from .schemas import (
    TRUST_SCORE_FORMULA_NOTE,
    AuditedClaim,
    AuditResponse,
    ClaimCounts,
    ClaimType,
    ExtractedDocument,
    ExtractedPage,
    InferenceMetadata,
    NumericDiff,
    QuoteAnchorResult,
    RawLLMOmission,
    RawLLMVerification,
    Verdict,
    VerifiedOmission,
)


MIN_QUOTE_NORMALIZED_CHARS = 6


# ---------------------------------------------------------------------------
# Text normalization & index-mapped verbatim lookup
# ---------------------------------------------------------------------------


_CHAR_REPLACEMENTS: dict[str, str] = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2212": "-",
    "\u00d7": "x",
    "\u00a0": " ",
    "|": " ",
}

_HYPHEN_LINEBREAK_RE = re.compile(r"(?<=\w)[-\u00ad\u2010\u2011]\s*\r?\n\s*(?=\w)")


def normalize_text(text: str) -> str:
    """Normalize text for deterministic quote verification while preserving numbers."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    # Join hyphenated line breaks (common in 2-column academic PDFs) and strip soft hyphens
    s = _HYPHEN_LINEBREAK_RE.sub("", s)
    s = s.replace("\u00ad", "")
    for src, dst in _CHAR_REPLACEMENTS.items():
        s = s.replace(src, dst)
    s = s.lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _normalize_with_char_map(text: str) -> tuple[str, list[int]]:
    """Normalize text while retaining a mapping from each normalized char to raw index."""
    if not text:
        return "", []

    # Skip hyphen + newline spans so 2-column PDF line-break hyphens match clean quotes
    skip_indices: set[int] = set()
    for m in _HYPHEN_LINEBREAK_RE.finditer(text):
        skip_indices.update(range(m.start(), m.end()))

    out_chars: list[str] = []
    index_map: list[int] = []
    prev_was_space = True  # strips leading whitespace

    for idx, ch in enumerate(text):
        if idx in skip_indices or ch == "\u00ad":
            continue
        norm_ch = unicodedata.normalize("NFKC", ch)
        for piece in norm_ch:
            piece = _CHAR_REPLACEMENTS.get(piece, piece)
            if piece.isspace():
                if not prev_was_space:
                    out_chars.append(" ")
                    index_map.append(idx)
                    prev_was_space = True
            else:
                out_chars.append(piece.lower())
                index_map.append(idx)
                prev_was_space = False

    if out_chars and out_chars[-1] == " ":
        out_chars.pop()
        index_map.pop()

    return "".join(out_chars), index_map


# ---------------------------------------------------------------------------
# Numeric extraction & normalization (used for integrity guard + UI diff)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedNumber:
    raw: str
    value: float
    kind: str  # currency, percent, sample_size, pvalue, duration, multiplier, date, generic
    precision_step: Optional[float] = None
    unit_kind: Optional[str] = None  # hour, day, week, month, year, bps, %
    is_bps: bool = False
    approximate: bool = False
    is_identifier: bool = False
    trailing_zero_step: Optional[float] = None


_SCALE_MULTIPLIERS: dict[str, float] = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "mm": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
    "t": 1e12,
    "trillion": 1e12,
}

_WORD_UNITS: dict[str, int] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}

_WORD_TENS: dict[str, int] = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_WORD_NUM_CORE = (
    r"(?:(?:one|two|three|four|five|six|seven|eight|nine)\s+hundred(?:\s+(?:and\s+)?)?)?"
    r"(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
)

_LEGAL_PAREN_NUM_RE = re.compile(
    rf"\b(?:{_WORD_NUM_CORE})\s*\(\s*(\d+(?:,\d{{3}})*(?:\.\d+)?)\s*\)",
    re.IGNORECASE,
)

_APPROX_PREFIX_RE = re.compile(
    r"(?:~|≈|\b(?:approx\.?|approximately|about|around|nearly|roughly|almost|circa)\s*)$",
    re.IGNORECASE,
)

_IDENTIFIER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:section|sec\.?|article|art\.?|clause|paragraph|para\.?|subparagraph|subsection|"
        r"item|part|schedule|exhibit|appendix|annex|addendum|rule|regulation|reg\.?|form|"
        r"table|figure|fig\.?|equation|eq\.?|chapter|ch\.?|page|pp?\.?|step|phase|stage|"
        r"tier|level|version|ver\.?|class|grade|layer|block|module|branch|fold|run)\s*#?\s*"
        r"\d+[a-z]?(?:[.\-]\d+[a-z]?)*(?:\([a-z0-9]+\))*",
        re.IGNORECASE,
    ),
    re.compile(r"\btop[\s-]+\d+\b", re.IGNORECASE),
    re.compile(r"\b\d+\s*[x×]\s*\d+(?:\s*[x×]\s*\d+)?\b", re.IGNORECASE),
    re.compile(r"\b(?:401\s*\(k\)|409a|280g|162\s*\(m\)|501\s*\(c\)(?:\(\d+\))?|10b-5)\b", re.IGNORECASE),
    re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.IGNORECASE),
    re.compile(r"\bv\d+(?:\.\d+)*\b", re.IGNORECASE),
    re.compile(r"\b(?:ilsvrc|cifar|mnist|resnet|vgg|gpt|llama|inception)[\s-]?\d+[a-z]?\b", re.IGNORECASE),
)

_NUM_CORE = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"

_NUMERIC_PATTERN = re.compile(
    rf"""
    (?P<pvalue>\bp\s*(?:<=|>=|<|>|=)\s*0?\.\d+(?:e-?\d+)?)
    | (?P<sample_size>\bn\s*=\s*{_NUM_CORE})
    | (?P<currency>[$€£]\s*{_NUM_CORE}(?:\s*(?:trillion|billion|million|thousand|bn|mn|mm|t|b|m|k)\b)?)
    | (?P<percent>(?:(?<!\w)[+-])?{_NUM_CORE}\s*(?:%|percent\b|percentage\s+points?\b|basis\s+points?\b|bps\b))
    | (?P<duration>\b{_NUM_CORE}(?:\s*|-)(?:business\s+days?|calendar\s+days?|days?|weeks?|months?|years?|hours?)\b)
    | (?P<word_duration>\b(?P<wd_num>{_WORD_NUM_CORE})(?:\s+|-)(?P<wd_unit>business\s+days?|calendar\s+days?|days?|weeks?|months?|years?|hours?)\b)
    | (?P<word_percent>\b(?P<wp_num>{_WORD_NUM_CORE})\s*(?:percent\b|percentage\s+points?\b))
    | (?P<multiplier>\b(?:{_NUM_CORE}\s*(?:x\b|times\b)|twice\b|(?:one|two|three|four|five|six|seven|eight|nine|ten)\s+times\b))
    | (?P<quarter>\bQ[1-4]\s*(?:20\d{{2}}|19\d{{2}})\b)
    | (?P<date_iso>\b(?:19|20)\d{{2}}-\d{{2}}-\d{{2}}\b)
    | (?P<date_named>\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{{1,2}}(?:,\s*(?:19|20)\d{{2}})?\b)
    | (?P<date_dmy>\b\d{{1,2}}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?,?\s*(?:19|20)\d{{2}}\b)
    | (?P<generic>(?:(?<!\w)[+-])?\b{_NUM_CORE}(?:\s*(?:trillion|billion|million|thousand|bn|mn|mm)\b|(?-i:[KMBT])\b|k\b)?)
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _word_number_to_float(phrase: str) -> Optional[float]:
    """Convert common English number words (zero..nine hundred ninety-nine) to float."""
    cleaned = re.sub(r"[-]+", " ", phrase.lower()).strip()
    if cleaned == "twice":
        return 2.0
    tokens = [t for t in cleaned.split() if t != "and"]
    if not tokens:
        return None
    total = 0
    current = 0
    for tok in tokens:
        if tok in _WORD_UNITS:
            current += _WORD_UNITS[tok]
        elif tok in _WORD_TENS:
            current += _WORD_TENS[tok]
        elif tok == "hundred":
            current = max(1, current) * 100
        else:
            return None
    total += current
    return float(total)


def _canonical_duration_unit(raw_unit: str) -> str:
    u = raw_unit.lower().strip()
    if "hour" in u:
        return "hour"
    if "day" in u:
        return "day"
    if "week" in u:
        return "week"
    if "month" in u:
        return "month"
    return "year"


def _compute_precision_step(
    num_str: str,
    scale: Optional[str] = None,
    is_bps: bool = False,
) -> tuple[float, Optional[float]]:
    """Return (display_ulp_step, optional_trailing_zero_step) in normalized value space."""
    cleaned = num_str.replace(",", "").lstrip("+-").strip()
    mult = _SCALE_MULTIPLIERS.get(scale.lower().strip(), 1.0) if scale else 1.0
    trailing_step: Optional[float] = None
    if "." in cleaned:
        decimals = len(cleaned.split(".", 1)[1])
        step = (10.0 ** (-decimals)) * mult
    else:
        step = 1.0 * mult
        if not scale and len(cleaned) >= 5:
            stripped = cleaned.rstrip("0")
            tz = len(cleaned) - len(stripped)
            if tz >= 3 and stripped:
                trailing_step = 10.0 ** tz
    if is_bps:
        step /= 100.0
        if trailing_step is not None:
            trailing_step /= 100.0
    return step, trailing_step


def _parse_number_float(num_str: str, scale: Optional[str] = None) -> Optional[float]:
    cleaned = num_str.replace(",", "").strip()
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if scale:
        mult = _SCALE_MULTIPLIERS.get(scale.lower().strip())
        if mult:
            val *= mult
    return val


def _collapse_word_parenthetical_numbers(text: str) -> str:
    """Collapse legal patterns like 'thirty (30) days' -> '30 days' before numeric extraction."""
    return _LEGAL_PAREN_NUM_RE.sub(lambda m: m.group(1), text)


def _find_identifier_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for pat in _IDENTIFIER_PATTERNS:
        for m in pat.finditer(text):
            spans.append((m.start(), m.end()))
    return spans


def _is_inside_any_span(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(s <= start and end <= e for s, e in spans)


def _is_bare_year(num: ParsedNumber) -> bool:
    """True for standalone 4-digit calendar years like '2026' or '2029' parsed as generic."""
    return num.kind == "generic" and bool(re.fullmatch(r"(?:19|20)\d{2}", num.raw.strip()))


def _canonical_date_tuple(raw: str) -> Optional[tuple[str, ...]]:
    """Normalize ISO, named, DMY, and quarter date tokens for format-agnostic comparison."""
    s = re.sub(r"\s+", " ", raw.strip().lower()).replace(",", "").replace(".", "")
    m_q = re.fullmatch(r"q([1-4])\s*((?:19|20)\d{2})", s)
    if m_q:
        return ("quarter", m_q.group(2), m_q.group(1))
    m_iso = re.fullmatch(r"((?:19|20)\d{2})-(\d{2})-(\d{2})", s)
    if m_iso:
        return ("ymd", m_iso.group(1), str(int(m_iso.group(2))), str(int(m_iso.group(3))))
    m_mdy = re.fullmatch(r"([a-z]+)\s+(\d{1,2})(?:\s+((?:19|20)\d{2}))?", s)
    if m_mdy and m_mdy.group(1) in _MONTH_MAP:
        month = str(_MONTH_MAP[m_mdy.group(1)])
        day = str(int(m_mdy.group(2)))
        if m_mdy.group(3):
            return ("ymd", m_mdy.group(3), month, day)
        return ("md", month, day)
    m_dmy = re.fullmatch(r"(\d{1,2})\s+([a-z]+)\s+((?:19|20)\d{2})", s)
    if m_dmy and m_dmy.group(2) in _MONTH_MAP:
        return ("ymd", m_dmy.group(3), str(_MONTH_MAP[m_dmy.group(2)]), str(int(m_dmy.group(1))))
    if re.fullmatch(r"(?:19|20)\d{2}", s):
        return ("year", s)
    return None


def extract_parsed_numbers(text: str) -> list[ParsedNumber]:
    """Extract normalized numeric tokens (currencies, %, bps, p-values, N=, durations, dates)."""
    if not text:
        return []
    prepared = _collapse_word_parenthetical_numbers(text)
    id_spans = _find_identifier_spans(prepared)
    results: list[ParsedNumber] = []
    for match in _NUMERIC_PATTERN.finditer(prepared):
        raw = re.sub(r"\s+", " ", match.group(0)).strip()
        prefix = prepared[max(0, match.start() - 18) : match.start()]
        is_approx = bool(_APPROX_PREFIX_RE.search(prefix))
        is_ident = _is_inside_any_span(match.start(), match.end(), id_spans)

        if match.group("pvalue"):
            num_m = re.search(r"0?\.\d+(?:e-?\d+)?", raw, re.IGNORECASE)
            val = float(num_m.group(0)) if num_m else 0.0
            results.append(
                ParsedNumber(
                    raw=raw,
                    value=val,
                    kind="pvalue",
                    precision_step=None,
                    approximate=is_approx,
                    is_identifier=False,
                )
            )
        elif match.group("sample_size"):
            num_m = re.search(_NUM_CORE, raw)
            if num_m:
                val = _parse_number_float(num_m.group(0))
                step, tz_step = _compute_precision_step(num_m.group(0))
                if val is not None:
                    results.append(
                        ParsedNumber(
                            raw=raw,
                            value=val,
                            kind="sample_size",
                            precision_step=step,
                            approximate=is_approx,
                            is_identifier=False,
                            trailing_zero_step=tz_step,
                        )
                    )
        elif match.group("currency"):
            m = re.search(
                rf"({_NUM_CORE})(?:\s*(trillion|billion|million|thousand|bn|mn|mm|t|b|m|k))?",
                raw,
                re.IGNORECASE,
            )
            if m:
                val = _parse_number_float(m.group(1), m.group(2))
                step, tz_step = _compute_precision_step(m.group(1), m.group(2))
                if val is not None:
                    results.append(
                        ParsedNumber(
                            raw=raw,
                            value=val,
                            kind="currency",
                            precision_step=step,
                            approximate=is_approx,
                            is_identifier=False,
                            trailing_zero_step=tz_step,
                        )
                    )
        elif match.group("percent"):
            m = re.search(rf"([+-]?{_NUM_CORE})", raw)
            if m:
                is_bps = bool(re.search(r"\b(?:bps|basis\s+points?)\b", raw, re.IGNORECASE))
                val = _parse_number_float(m.group(1))
                step, tz_step = _compute_precision_step(m.group(1), is_bps=is_bps)
                if val is not None:
                    if is_bps:
                        val /= 100.0
                    results.append(
                        ParsedNumber(
                            raw=raw,
                            value=val,
                            kind="percent",
                            precision_step=step,
                            unit_kind="bps" if is_bps else "%",
                            is_bps=is_bps,
                            approximate=is_approx,
                            is_identifier=False,
                            trailing_zero_step=tz_step,
                        )
                    )
        elif match.group("word_percent"):
            wp_val = _word_number_to_float(match.group("wp_num") or "")
            if wp_val is not None:
                results.append(
                    ParsedNumber(
                        raw=raw,
                        value=wp_val,
                        kind="percent",
                        precision_step=1.0,
                        unit_kind="%",
                        approximate=is_approx,
                        is_identifier=False,
                    )
                )
        elif match.group("duration"):
            m = re.search(rf"({_NUM_CORE})(?:\s*|-)([a-z\s]+)", raw, re.IGNORECASE)
            if m:
                val = _parse_number_float(m.group(1))
                step, tz_step = _compute_precision_step(m.group(1))
                if val is not None:
                    results.append(
                        ParsedNumber(
                            raw=raw,
                            value=val,
                            kind="duration",
                            precision_step=step,
                            unit_kind=_canonical_duration_unit(m.group(2)),
                            approximate=is_approx,
                            is_identifier=False,
                            trailing_zero_step=tz_step,
                        )
                    )
        elif match.group("word_duration"):
            wd_val = _word_number_to_float(match.group("wd_num") or "")
            if wd_val is not None:
                results.append(
                    ParsedNumber(
                        raw=raw,
                        value=wd_val,
                        kind="duration",
                        precision_step=1.0,
                        unit_kind=_canonical_duration_unit(match.group("wd_unit") or "day"),
                        approximate=is_approx,
                        is_identifier=False,
                    )
                )
        elif match.group("multiplier"):
            num_m = re.search(_NUM_CORE, raw)
            if num_m:
                val = _parse_number_float(num_m.group(0))
                step, _ = _compute_precision_step(num_m.group(0))
            else:
                word_part = re.sub(r"\s+times$", "", raw, flags=re.IGNORECASE).strip()
                val = _word_number_to_float(word_part)
                step = 1.0
            if val is not None:
                results.append(
                    ParsedNumber(
                        raw=raw,
                        value=val,
                        kind="multiplier",
                        precision_step=step,
                        approximate=is_approx,
                        is_identifier=is_ident,
                    )
                )
        elif (
            match.group("quarter")
            or match.group("date_iso")
            or match.group("date_named")
            or match.group("date_dmy")
        ):
            nums = re.findall(r"\d+", raw)
            val = float(nums[-1]) if nums else 0.0
            results.append(
                ParsedNumber(
                    raw=raw,
                    value=val,
                    kind="date",
                    approximate=is_approx,
                    is_identifier=False,
                )
            )
        elif match.group("generic"):
            m = re.search(
                rf"([+-]?{_NUM_CORE})(?:\s*(trillion|billion|million|thousand|bn|mn|mm)|(?-i:([KMBT]))|(k))?",
                raw,
                re.IGNORECASE,
            )
            if m:
                scale = m.group(2) or m.group(3) or m.group(4)
                val = _parse_number_float(m.group(1), scale)
                step, tz_step = _compute_precision_step(m.group(1), scale)
                if val is not None:
                    results.append(
                        ParsedNumber(
                            raw=raw,
                            value=val,
                            kind="generic",
                            precision_step=step,
                            approximate=is_approx,
                            is_identifier=is_ident,
                            trailing_zero_step=tz_step,
                        )
                    )
    return results


def _kinds_comparable(a: ParsedNumber, b: ParsedNumber) -> bool:
    """Return True if two parsed tokens belong to compatible quantitative domains."""
    a_is_date = a.kind == "date" or _is_bare_year(a)
    b_is_date = b.kind == "date" or _is_bare_year(b)
    if a_is_date or b_is_date:
        return a_is_date and b_is_date
    if a.kind == b.kind:
        return True
    if a.kind == "generic" or b.kind == "generic":
        return True
    return False


def _durations_match(a: ParsedNumber, b: ParsedNumber, allow_rounding: bool = False) -> bool:
    """Compare two duration tokens with exact same-unit and calendar cross-unit equivalence."""
    ua = a.unit_kind or "day"
    ub = b.unit_kind or "day"
    va, vb = abs(a.value), abs(b.value)

    if ua == ub:
        if math.isclose(va, vb, rel_tol=1e-4, abs_tol=1e-6):
            return True
        if allow_rounding:
            return _rounding_values_match(a, b)
        return False

    # Order pair canonically as (smaller_unit, larger_unit)
    order = {"hour": 0, "day": 1, "week": 2, "month": 3, "year": 4}
    if order.get(ua, 1) > order.get(ub, 1):
        ua, ub = ub, ua
        va, vb = vb, va

    # Exact calendar conversions
    if (ua, ub) == ("hour", "day"):
        return math.isclose(va, vb * 24.0, rel_tol=1e-3, abs_tol=1e-4)
    if (ua, ub) == ("day", "week"):
        return math.isclose(va, vb * 7.0, rel_tol=1e-3, abs_tol=1e-4)
    if (ua, ub) == ("month", "year"):
        return math.isclose(va, vb * 12.0, rel_tol=1e-3, abs_tol=1e-4)
    if (ua, ub) == ("hour", "week"):
        return math.isclose(va, vb * 168.0, rel_tol=1e-3, abs_tol=1e-4)

    # Calendar month/year-to-day/week ranges (e.g., 1 month = 28..31 days, 6 months = 180..184 days, 1 year = 360..366 days)
    if (ua, ub) == ("day", "month"):
        return (28.0 * vb - 0.5) <= va <= (31.0 * vb + 0.5)
    if (ua, ub) == ("day", "year"):
        return (360.0 * vb - 0.5) <= va <= (366.0 * vb + 0.5)
    if (ua, ub) == ("week", "year"):
        return (51.5 * vb) <= va <= (52.5 * vb)
    if (ua, ub) == ("week", "month"):
        return (3.9 * vb) <= va <= (4.45 * vb)
    if (ua, ub) == ("hour", "month"):
        return (28.0 * 24.0 * vb) <= va <= (31.0 * 24.0 * vb)
    if (ua, ub) == ("hour", "year"):
        return (360.0 * 24.0 * vb) <= va <= (366.0 * 24.0 * vb)

    return False


def _rounding_values_match(a: ParsedNumber, b: ParsedNumber) -> bool:
    """Return True if the coarser-precision number is a valid standard rounding of the finer number."""
    if a.kind == "pvalue" or b.kind == "pvalue":
        return False
    if a.precision_step is None or b.precision_step is None:
        return False

    diff = abs(a.value - b.value)
    max_mag = max(abs(a.value), abs(b.value), 1e-9)

    # 1. Explicit decimal / scale rounding (e.g., 18% vs 18.3%, 3.5M vs 3,484,053, 6.7% vs 6.67%)
    coarser = max(a.precision_step, b.precision_step)
    finer = min(a.precision_step, b.precision_step)
    if coarser > finer * 1.5:
        if diff <= 0.5 * coarser + 1e-6:
            return True
        if (a.approximate or b.approximate) and diff <= coarser + 1e-6:
            return True

    # 2. Large rounded integers with >=3 trailing zeros (e.g., 3,500,000 vs 3,484,053)
    tz_steps = [s for s in (a.trailing_zero_step, b.trailing_zero_step) if s is not None]
    if tz_steps:
        tz_coarser = max(tz_steps)
        if tz_coarser > finer * 1.5 and diff <= 0.5 * tz_coarser + 1e-6 and (diff / max_mag) <= 0.02:
            return True

    # 3. Explicit approximation words (~, about, nearly, roughly) with small relative delta
    if (a.approximate or b.approximate) and (diff / max_mag) <= 0.015:
        return True

    return False


def _dates_match(a: ParsedNumber, b: ParsedNumber) -> bool:
    """Compare date tokens cleanly across formatting variations (e.g. Jan 15, 2026 == 2026-01-15)."""
    ca = _canonical_date_tuple(a.raw)
    cb = _canonical_date_tuple(b.raw)
    if ca is None or cb is None:
        return normalize_text(a.raw) == normalize_text(b.raw)
    if ca == cb:
        return True
    # Bare year matches a more specific date in the same year (e.g. "2026" matches "Q3 2026" or "Jan 15, 2026")
    if ca[0] == "year" and len(cb) >= 2 and cb[0] in ("ymd", "quarter"):
        return ca[1] == cb[1]
    if cb[0] == "year" and len(ca) >= 2 and ca[0] in ("ymd", "quarter"):
        return cb[1] == ca[1]
    # Month+day matches full ymd with same month & day
    if ca[0] == "md" and cb[0] == "ymd":
        return ca[1] == cb[2] and ca[2] == cb[3]
    if cb[0] == "md" and ca[0] == "ymd":
        return cb[1] == ca[2] and cb[2] == ca[3]
    return False


def _numbers_numerically_match(
    a: ParsedNumber,
    b: ParsedNumber,
    *,
    allow_rounding: bool = False,
) -> bool:
    """Return True if two parsed numeric tokens represent the same value."""
    a_is_date = a.kind == "date" or _is_bare_year(a)
    b_is_date = b.kind == "date" or _is_bare_year(b)
    if a_is_date or b_is_date:
        if not (a_is_date and b_is_date):
            return False
        return _dates_match(a, b)

    if not _kinds_comparable(a, b):
        return False

    # Sign mismatch check (except near zero)
    if (a.value < 0) != (b.value < 0) and max(abs(a.value), abs(b.value)) > 1e-6:
        return False

    # Duration unit normalization (e.g., 1 year == 12 months, 6 months == 180 days)
    if a.kind == "duration" and b.kind == "duration":
        return _durations_match(a, b, allow_rounding=allow_rounding)

    # Basis-points table cell fallback (e.g., "+140 bps" vs generic table cell "+140")
    if (a.is_bps and b.kind == "generic") or (b.is_bps and a.kind == "generic"):
        bps_val = a.value * 100.0 if a.is_bps else b.value * 100.0
        gen_val = b.value if a.is_bps else a.value
        if math.isclose(abs(bps_val), abs(gen_val), rel_tol=1e-4, abs_tol=1e-6):
            return True

    # Exact or tiny float tolerance (e.g., 18.0% == 18%, $4.2B == $4.2 billion, 1.4% == 140 bps)
    if math.isclose(abs(a.value), abs(b.value), rel_tol=1e-4, abs_tol=1e-6):
        return True

    # Precision-aware rounding tolerance (enabled for claim-vs-source, disabled for verbatim quote integrity)
    if allow_rounding:
        return _rounding_values_match(a, b)

    return False


def _quote_numeric_integrity_ok(quote_text: str, matched_source_text: str) -> bool:
    """Reject fuzzy matches where the LLM altered a number inside an otherwise verbatim quote."""
    quote_nums = extract_parsed_numbers(quote_text)
    if not quote_nums:
        return True
    source_nums = extract_parsed_numbers(matched_source_text)
    if not source_nums:
        return False

    for qn in quote_nums:
        if not any(_numbers_numerically_match(qn, sn, allow_rounding=False) for sn in source_nums):
            return False
    return True


# ---------------------------------------------------------------------------
# Deterministic Quote Verification & Cross-Page Re-Anchoring
# ---------------------------------------------------------------------------


def _extract_snippet(raw_text: str, start_idx: int, end_idx: int, window: int = 160) -> str:
    """Extract a readable verbatim snippet surrounding [start_idx:end_idx]."""
    if not raw_text:
        return ""
    s = max(0, start_idx - window)
    e = min(len(raw_text), end_idx + window)

    # Snap outward slightly to word boundaries
    while s > 0 and not raw_text[s - 1].isspace():
        s -= 1
    while e < len(raw_text) and not raw_text[e].isspace():
        e += 1

    prefix = "..." if s > 0 else ""
    suffix = "..." if e < len(raw_text) else ""
    snippet = re.sub(r"\s+", " ", raw_text[s:e]).strip()
    return f"{prefix}{snippet}{suffix}"


def _match_quote_on_text(
    quote: str,
    candidate_text: str,
    threshold: float,
) -> tuple[bool, float, Optional[str], Optional[str], str]:
    """Match a quote deterministically against a page's raw or combined text.

    Returns (verified, score_0_to_100, verbatim_matched_text, snippet, method).
    """
    norm_quote = normalize_text(quote).strip('"\' .…')
    if len(norm_quote) < MIN_QUOTE_NORMALIZED_CHARS or not candidate_text:
        return False, 0.0, None, None, "quote_too_short"

    norm_page, index_map = _normalize_with_char_map(candidate_text)
    if not norm_page:
        return False, 0.0, None, None, "empty_page"

    # 1. Exact normalized substring match
    exact_pos = norm_page.find(norm_quote)
    if exact_pos != -1:
        end_pos = exact_pos + len(norm_quote) - 1
        raw_start = index_map[exact_pos]
        raw_end = index_map[min(end_pos, len(index_map) - 1)] + 1
        verbatim = candidate_text[raw_start:raw_end].strip()
        snippet = _extract_snippet(candidate_text, raw_start, raw_end)
        return True, 100.0, verbatim, snippet, "exact_normalized"

    # 2. RapidFuzz normalized substring alignment (>= threshold, default 85%)
    alignment = fuzz.partial_ratio_alignment(norm_quote, norm_page)
    if alignment is None:
        return False, 0.0, None, None, "no_alignment"

    score = float(alignment.score)
    if score < threshold:
        return False, score, None, None, "below_threshold"

    dest_start = max(0, min(alignment.dest_start, len(index_map) - 1))
    dest_end = max(dest_start, min(alignment.dest_end - 1, len(index_map) - 1))
    raw_start = index_map[dest_start]
    raw_end = index_map[dest_end] + 1
    # Snap outward to token boundaries so leading '$' or trailing '%' are never clipped
    while raw_start > 0 and not candidate_text[raw_start - 1].isspace():
        raw_start -= 1
    while raw_end < len(candidate_text) and not candidate_text[raw_end].isspace():
        raw_end += 1
    verbatim = candidate_text[raw_start:raw_end].strip()

    # Guard against mutated numbers inside a high-similarity quote
    if not _quote_numeric_integrity_ok(norm_quote, verbatim):
        return False, min(score, threshold - 1.0), None, None, "numeric_mismatch_in_quote"

    snippet = _extract_snippet(candidate_text, raw_start, raw_end)
    return True, score, verbatim, snippet, "rapidfuzz_partial"


def _match_quote_on_page(
    quote: str,
    page: ExtractedPage,
    threshold: float,
) -> tuple[bool, float, Optional[str], Optional[str], str]:
    """Check raw page text first, then combined text (including structured table rows)."""
    verified, score, verbatim, snippet, method = _match_quote_on_text(
        quote, page.text, threshold
    )
    if verified:
        return verified, score, verbatim, snippet, method

    if page.combined_text and page.combined_text != page.text:
        c_verified, c_score, c_verbatim, c_snippet, c_method = _match_quote_on_text(
            quote, page.combined_text, threshold
        )
        if c_verified:
            return c_verified, c_score, c_verbatim, c_snippet, f"{c_method}_table"
        if c_score > score:
            return False, c_score, None, None, c_method

    return False, score, None, None, method


def verify_quote_against_document(
    quote: Optional[str],
    claimed_page: Optional[int],
    document: ExtractedDocument,
    threshold: Optional[float] = None,
) -> QuoteAnchorResult:
    """Verify an LLM-returned quote against claimed_page; re-anchor across all pages if needed."""
    min_score = threshold if threshold is not None else settings.quote_match_threshold
    if not quote or not quote.strip() or not document.pages:
        return QuoteAnchorResult(
            verified=False,
            matched_page=None,
            original_page=claimed_page,
            reanchored=False,
            match_confidence=0.0,
            matched_text=None,
            source_snippet=None,
            method="empty_quote",
        )

    page_by_num = {p.page_number: p for p in document.pages}
    best_failed_score = 0.0
    best_failed_method = "not_found"

    # Step 1: Check the LLM's claimed page first
    if claimed_page is not None and claimed_page in page_by_num:
        verified, score, verbatim, snippet, method = _match_quote_on_page(
            quote, page_by_num[claimed_page], min_score
        )
        if verified:
            return QuoteAnchorResult(
                verified=True,
                matched_page=claimed_page,
                original_page=claimed_page,
                reanchored=False,
                match_confidence=round(score / 100.0, 4),
                matched_text=verbatim,
                source_snippet=snippet,
                method=method,
            )
        best_failed_score = max(best_failed_score, score)
        best_failed_method = method

    # Step 2: Scan all other pages to re-anchor the quote
    best_match: Optional[tuple[float, int, Optional[str], Optional[str], str]] = None
    for page in document.pages:
        if page.page_number == claimed_page:
            continue
        verified, score, verbatim, snippet, method = _match_quote_on_page(
            quote, page, min_score
        )
        if verified:
            if best_match is None or score > best_match[0]:
                best_match = (score, page.page_number, verbatim, snippet, method)
        elif score > best_failed_score:
            best_failed_score = score
            best_failed_method = method

    if best_match is not None:
        score, matched_page, verbatim, snippet, method = best_match
        reanchored = claimed_page is not None and claimed_page != matched_page
        return QuoteAnchorResult(
            verified=True,
            matched_page=matched_page,
            original_page=claimed_page,
            reanchored=reanchored,
            match_confidence=round(score / 100.0, 4),
            matched_text=verbatim,
            source_snippet=snippet,
            method=f"reanchored_{method}" if reanchored else method,
        )

    # Step 3: Not found anywhere in the document
    capped_failed = min(best_failed_score, min_score - 0.1) if best_failed_score > 0 else 0.0
    return QuoteAnchorResult(
        verified=False,
        matched_page=None,
        original_page=claimed_page,
        reanchored=False,
        match_confidence=round(max(0.0, capped_failed) / 100.0, 4),
        matched_text=None,
        source_snippet=None,
        method=best_failed_method,
    )


# ---------------------------------------------------------------------------
# Transparent Numeric Diff
# ---------------------------------------------------------------------------


def build_numeric_diff(
    claim_text: str,
    evidence_quote: Optional[str],
    llm_claimed_value: Optional[str] = None,
    llm_source_value: Optional[str] = None,
    claim_type: ClaimType = ClaimType.FACTUAL,
) -> NumericDiff:
    """Deterministically extract and compare claimed vs. source numeric values."""
    claimed_parsed = extract_parsed_numbers(claim_text)
    source_parsed = extract_parsed_numbers(evidence_quote or "")

    claimed_raws = [p.raw for p in claimed_parsed]
    source_raws = [p.raw for p in source_parsed]

    has_numeric = (
        bool(claimed_raws)
        or bool(source_raws)
        or bool(llm_claimed_value)
        or bool(llm_source_value)
        or claim_type in (ClaimType.NUMERIC, ClaimType.DATE)
    )

    claimed_display = (
        llm_claimed_value.strip()
        if llm_claimed_value and llm_claimed_value.strip()
        else (" / ".join(claimed_raws) if claimed_raws else None)
    )
    source_display = (
        llm_source_value.strip()
        if llm_source_value and llm_source_value.strip()
        else (" / ".join(source_raws) if source_raws else None)
    )

    if not has_numeric:
        return NumericDiff(has_numeric=False)

    # Compare parsed numeric tokens between claim and verified quote
    # When explicit claimed_value & source_value are supplied, rely on their comparison first
    # so incidental metadata (like "Q3 2026" in claim_text vs "Q3" in quote) never triggers false diffs.
    discrepancy = False
    unmatched_claimed: list[ParsedNumber] = []

    if llm_claimed_value and llm_source_value:
        lc_nums = [n for n in extract_parsed_numbers(llm_claimed_value) if not n.is_identifier]
        ls_nums = [n for n in extract_parsed_numbers(llm_source_value) if not n.is_identifier]
        if lc_nums and ls_nums:
            for cn in lc_nums:
                if (cn.kind == "date" or _is_bare_year(cn)) and claim_type != ClaimType.DATE:
                    if not any(sn.kind == "date" or _is_bare_year(sn) for sn in ls_nums):
                        continue
                if not any(_kinds_comparable(cn, sn) for sn in ls_nums):
                    continue
                if not any(_numbers_numerically_match(cn, sn, allow_rounding=True) for sn in ls_nums):
                    unmatched_claimed.append(cn)
                    discrepancy = True
        # Never treat non-numeric paraphrase strings (e.g. "at-will" vs "without cause")
        # as a deterministic numeric discrepancy.
    elif claimed_parsed and source_parsed:
        claimed_quant = [
            n for n in claimed_parsed
            if not n.is_identifier and n.kind != "date" and not _is_bare_year(n)
        ]
        source_quant = [
            n for n in source_parsed
            if not n.is_identifier and n.kind != "date" and not _is_bare_year(n)
        ]
        for cn in claimed_quant:
            if not any(_kinds_comparable(cn, sn) for sn in source_quant):
                continue
            if not any(_numbers_numerically_match(cn, sn, allow_rounding=True) for sn in source_quant):
                unmatched_claimed.append(cn)
        discrepancy = bool(unmatched_claimed)

    summary: Optional[str] = None
    if discrepancy and claimed_display and source_display:
        summary = f"Claimed {claimed_display} vs. Source {source_display}"
    elif discrepancy and unmatched_claimed:
        mismatch_str = ", ".join(p.raw for p in unmatched_claimed)
        summary = f"Unmatched figure(s) in claim: {mismatch_str}"
    elif claimed_display and source_display:
        summary = f"Matched: {claimed_display}"

    return NumericDiff(
        has_numeric=True,
        claimed_numbers=claimed_raws,
        source_numbers=source_raws,
        claimed_value=claimed_display,
        source_value=source_display,
        discrepancy_detected=discrepancy,
        summary=summary,
    )


_TABLE_LABEL_STOP_WORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or",
    "rate", "the", "to", "with", "percent", "percentage",
}


def _table_numeric_evidence(
    claim_text: str,
    claimed_value: Optional[str],
    page: ExtractedPage,
) -> Optional[tuple[int, str, str, bool]]:
    """Resolve a numeric claim against an unambiguous metric row and year column."""
    claim = f"{claim_text} {claimed_value or ''}"
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", claim))
    is_long_run = bool(
        re.search(r"\blong(?:er)?[\s-]+(?:term|run)\b", claim, re.IGNORECASE)
    )
    if len(years) > 1 or (not years and not is_long_run):
        return None

    claim_without_years = re.sub(r"\b(?:19|20)\d{2}\b", " ", claim_text)
    claim_numbers = extract_parsed_numbers(claim_without_years)
    if not claim_numbers and claimed_value:
        claim_numbers = extract_parsed_numbers(claimed_value)
    if len(claim_numbers) != 1 or claim_numbers[0].kind != "percent":
        return None

    def metric_tokens(text: str) -> set[str]:
        normalized = normalize_text(text)
        normalized = re.sub(r"\bgross domestic product\b", "gdp", normalized)
        normalized = re.sub(r"\bpersonal consumption expenditures?\b", "pce", normalized)
        normalized = re.sub(r"\bgrowth\b", "change", normalized)
        normalized = re.sub(r"\binflation\b", "price", normalized)
        return {
            token
            for token in re.findall(r"[a-z]+", normalized)
            if token not in _TABLE_LABEL_STOP_WORDS
        }

    claim_tokens = metric_tokens(claim_text)
    matches: list[tuple[int, int, str, str]] = []
    for table in page.tables:
        if not table.headers or not table.rows:
            continue

        if years:
            target_header_pattern = rf"\b{re.escape(next(iter(years)))}\b"
        else:
            target_header_pattern = r"\blong(?:er)?[\s-]+(?:term|run)\b"
        target_columns = [
            index
            for index, header in enumerate(table.headers)
            if re.search(target_header_pattern, header, re.IGNORECASE)
        ]
        if len(target_columns) != 1:
            continue
        target_column = target_columns[0]
        if target_column >= max(len(row) for row in table.rows):
            continue

        for row in table.rows:
            if not row or not row[0] or target_column >= len(row):
                continue
            label_tokens = metric_tokens(row[0])
            overlap = len(claim_tokens & label_tokens)
            if not overlap or (overlap < 2 and len(label_tokens) > 1):
                continue

            target_numbers = extract_parsed_numbers(row[target_column])
            if len(target_numbers) != 1 or target_numbers[0].kind != "percent":
                continue
            quote = "; ".join(
                f"{column}: {value}"
                for column, value in zip(table.headers, row)
                if column and value
            )
            matches.append(
                (
                    overlap,
                    round(overlap / max(len(label_tokens), 1) * 100),
                    quote,
                    row[target_column],
                )
            )

    if not matches:
        return None
    best_rank = max((match[0], match[1]) for match in matches)
    best_matches = [match for match in matches if (match[0], match[1]) == best_rank]
    if len(best_matches) != 1:
        return None

    _, _, quote, cell_value = best_matches[0]
    cell_number = extract_parsed_numbers(cell_value)[0]
    agrees = _numbers_numerically_match(claim_numbers[0], cell_number, allow_rounding=True)
    return page.page_number, quote, cell_value, agrees


def _pair_has_unambiguous_numeric_conflict(
    claimed_nums: list[ParsedNumber],
    source_nums: list[ParsedNumber],
    claim_type: ClaimType,
) -> bool:
    """Return True only when two value lists contain an unambiguous quantitative conflict."""
    c_quant = [
        n for n in claimed_nums
        if not n.is_identifier and n.kind != "date" and not _is_bare_year(n)
    ]
    s_quant = [
        n for n in source_nums
        if not n.is_identifier and n.kind != "date" and not _is_bare_year(n)
    ]

    if len(c_quant) == 1 and len(s_quant) == 1:
        if _kinds_comparable(c_quant[0], s_quant[0]):
            return not _numbers_numerically_match(c_quant[0], s_quant[0], allow_rounding=True)

    # Check unambiguous 1-to-1 same-kind quantitative pair (e.g. "28% YoY / $4.2B" vs "18% YoY / $4.2B")
    for kind in ("currency", "percent", "duration", "sample_size", "pvalue", "multiplier"):
        ck = [n for n in c_quant if n.kind == kind]
        sk = [n for n in s_quant if n.kind == kind]
        if len(ck) == 1 and len(sk) == 1:
            if not _numbers_numerically_match(ck[0], sk[0], allow_rounding=True):
                return True

    # For explicit DATE claims, check unambiguous single-date conflict
    if claim_type == ClaimType.DATE:
        c_dates = [n for n in claimed_nums if n.kind == "date" or _is_bare_year(n)]
        s_dates = [n for n in source_nums if n.kind == "date" or _is_bare_year(n)]
        if len(c_dates) == 1 and len(s_dates) == 1:
            return not _dates_match(c_dates[0], s_dates[0])

    return False


def _has_unambiguous_numeric_mismatch(
    proposal: RawLLMVerification,
    verified_quote: str,
) -> bool:
    """Guard SUPPORTED -> CONTRADICTED override against paraphrases, labels, and multi-value ambiguity."""
    if proposal.claimed_value and proposal.source_value:
        return _pair_has_unambiguous_numeric_conflict(
            extract_parsed_numbers(proposal.claimed_value),
            extract_parsed_numbers(proposal.source_value),
            proposal.claim_type,
        )

    if proposal.claim_type == ClaimType.NUMERIC:
        return _pair_has_unambiguous_numeric_conflict(
            extract_parsed_numbers(proposal.claimed_value or proposal.claim_text),
            extract_parsed_numbers(verified_quote),
            proposal.claim_type,
        )

    return False


# ---------------------------------------------------------------------------
# Deterministic Trust Score
# ---------------------------------------------------------------------------


def compute_trust_score(counts: ClaimCounts) -> int:
    """Compute the deterministic 0-100 Trust Score excluding OPINION claims.

    Formula:
        score = max(0, round(((supported * 1.0 + partial * 0.5 - contradicted * 0.5)
                              / total_verifiable) * 100))
    Clamped to [0, 100].
    """
    total_verifiable = (
        counts.supported + counts.partial + counts.contradicted + counts.unsupported
    )
    if total_verifiable <= 0:
        return 0

    raw_score = (
        (
            counts.supported * 1.0
            + counts.partial * 0.5
            - counts.contradicted * 0.5
        )
        / total_verifiable
    ) * 100.0
    return max(0, min(100, int(round(raw_score))))


def tally_claim_counts(claims: list[AuditedClaim]) -> ClaimCounts:
    """Aggregate verdict counts and compute total_verifiable deterministically."""
    supported = sum(1 for c in claims if c.verdict == Verdict.SUPPORTED)
    partial = sum(1 for c in claims if c.verdict == Verdict.PARTIAL)
    contradicted = sum(1 for c in claims if c.verdict == Verdict.CONTRADICTED)
    unsupported = sum(1 for c in claims if c.verdict == Verdict.UNSUPPORTED)
    needs_review = sum(1 for c in claims if c.verdict == Verdict.NEEDS_REVIEW)
    opinion = sum(1 for c in claims if c.verdict == Verdict.OPINION)
    total_verifiable = supported + partial + contradicted + unsupported
    return ClaimCounts(
        supported=supported,
        partial=partial,
        contradicted=contradicted,
        unsupported=unsupported,
        needs_review=needs_review,
        opinion=opinion,
        total_verifiable=total_verifiable,
    )


# ---------------------------------------------------------------------------
# Full Claim Verification Pipeline
# ---------------------------------------------------------------------------


def verify_claim_proposal(
    proposal: RawLLMVerification,
    document: ExtractedDocument,
    audit_id: str,
    threshold: Optional[float] = None,
) -> AuditedClaim:
    """Enforce deterministic quote grounding and numeric diff on an LLM verification."""
    if proposal.verdict == Verdict.OPINION:
        return AuditedClaim(
            id=proposal.id,
            claim_text=proposal.claim_text,
            claim_type=ClaimType.OPINION,
            verdict=Verdict.OPINION,
            claimed_value=None,
            source_value=None,
            page_number=None,
            evidence_quote=None,
            citation_verified=False,
            unverified_citation=False,
            reanchored_from_page=None,
            match_confidence=0.0,
            explanation=proposal.explanation
            or "Subjective or evaluative statement; excluded from Trust Score denominator.",
            highlight_image_url=None,
            source_snippet=None,
            numeric_diff=None,
        )

    table_evidence_candidates: list[tuple[int, str, str, bool]] = []
    if proposal.claim_type in (ClaimType.NUMERIC, ClaimType.FACTUAL):
        for page in document.pages:
            evidence = _table_numeric_evidence(
                proposal.claim_text, proposal.claimed_value, page
            )
            if evidence:
                table_evidence_candidates.append(evidence)
    preferred_table_evidence = [
        evidence
        for evidence in table_evidence_candidates
        if evidence[0] == proposal.page_number
    ]
    if len(preferred_table_evidence) == 1:
        table_evidence = preferred_table_evidence[0]
    elif len(table_evidence_candidates) == 1:
        table_evidence = table_evidence_candidates[0]
    else:
        table_evidence = None
    if table_evidence:
        page_number, evidence_quote, source_value, agrees = table_evidence
        proposal = proposal.model_copy(
            update={
                "verdict": Verdict.SUPPORTED if agrees else Verdict.CONTRADICTED,
                "source_value": source_value,
                "page_number": page_number,
                "evidence_quote": evidence_quote,
                "explanation": (
                    f"The table maps the claimed value to {source_value} "
                    f"for the specified period."
                    if agrees
                    else f"The table lists {source_value} for the specified period, "
                    f"not the claimed {proposal.claimed_value or 'value'}."
                ),
            }
        )

    anchor = verify_quote_against_document(
        quote=proposal.evidence_quote,
        claimed_page=proposal.page_number,
        document=document,
        threshold=threshold,
    )

    explanation = (proposal.explanation or "").strip()

    if anchor.verified and anchor.matched_page is not None:
        final_verdict = proposal.verdict
        # Prefer the LLM's quote if exact, otherwise anchor to verbatim matched PDF text
        # so PyMuPDF highlighting and <mark> excerpts match the source cleanly.
        verified_quote = (
            proposal.evidence_quote.strip()
            if proposal.evidence_quote and anchor.method.endswith("exact_normalized")
            else (anchor.matched_text or (proposal.evidence_quote or "").strip())
        )

        if anchor.reanchored and anchor.original_page is not None:
            note = (
                f"Citation re-anchored from page {anchor.original_page} "
                f"to page {anchor.matched_page}."
            )
            explanation = f"{explanation} ({note})" if explanation else note

        numeric_diff = build_numeric_diff(
            claim_text=proposal.claim_text,
            evidence_quote=verified_quote,
            llm_claimed_value=proposal.claimed_value,
            llm_source_value=proposal.source_value,
            claim_type=proposal.claim_type,
        )

        if (
            final_verdict == Verdict.SUPPORTED
            and numeric_diff.discrepancy_detected
            and _has_unambiguous_numeric_mismatch(proposal, verified_quote)
        ):
            final_verdict = Verdict.CONTRADICTED
            explanation = (
                f"Numeric mismatch: claimed {numeric_diff.claimed_value or 'value'} "
                f"vs. source {numeric_diff.source_value or 'value'}; "
                f"verdict changed to {final_verdict.value}."
            )

        claimed_val = numeric_diff.claimed_value if numeric_diff.has_numeric else proposal.claimed_value
        source_val = numeric_diff.source_value if numeric_diff.has_numeric else proposal.source_value

        return AuditedClaim(
            id=proposal.id,
            claim_text=proposal.claim_text,
            claim_type=proposal.claim_type,
            verdict=final_verdict,
            claimed_value=claimed_val,
            source_value=source_val,
            page_number=anchor.matched_page,
            evidence_quote=verified_quote,
            citation_verified=True,
            unverified_citation=False,
            reanchored_from_page=anchor.original_page if anchor.reanchored else None,
            match_confidence=anchor.match_confidence,
            explanation=explanation or "Verified against source document.",
            highlight_image_url=f"/api/audit/{audit_id}/page/{anchor.matched_page}?claim_id={proposal.id}",
            source_snippet=anchor.source_snippet,
            numeric_diff=numeric_diff if numeric_diff.has_numeric else None,
        )

    # A failed quote anchor is not proof that the claim is absent from the source.
    llm_claimed_evidence = (
        proposal.verdict in (Verdict.SUPPORTED, Verdict.PARTIAL, Verdict.CONTRADICTED)
        or bool(proposal.evidence_quote and proposal.evidence_quote.strip())
    )

    if llm_claimed_evidence:
        review_note = (
            "The proposed citation could not be deterministically anchored in the source PDF; "
            "the claim needs manual review and is not counted as unsupported."
        )
        explanation = f"{explanation} [{review_note}]" if explanation else review_note
        unverified_flag = True
        final_verdict = Verdict.NEEDS_REVIEW
    else:
        explanation = (
            explanation or "No supporting or contradicting evidence found in the source PDF."
        )
        unverified_flag = False
        final_verdict = Verdict.UNSUPPORTED

    numeric_diff = build_numeric_diff(
        claim_text=proposal.claim_text,
        evidence_quote=None,
        llm_claimed_value=proposal.claimed_value,
        llm_source_value=None,
        claim_type=proposal.claim_type,
    )

    return AuditedClaim(
        id=proposal.id,
        claim_text=proposal.claim_text,
        claim_type=proposal.claim_type,
        verdict=final_verdict,
        claimed_value=numeric_diff.claimed_value if numeric_diff.has_numeric else proposal.claimed_value,
        source_value=None,
        page_number=None,
        evidence_quote=None,
        citation_verified=False,
        unverified_citation=unverified_flag,
        reanchored_from_page=None,
        match_confidence=anchor.match_confidence,
        explanation=explanation,
        highlight_image_url=None,
        source_snippet=None,
        numeric_diff=numeric_diff if numeric_diff.has_numeric else None,
    )


# ---------------------------------------------------------------------------
# Deterministic Omission Verification (Source -> Summary Reverse Gate)
# ---------------------------------------------------------------------------

_GENERIC_OMISSION_WORDS = {
    "omitted",
    "hidden",
    "undisclosed",
    "missing",
    "unmentioned",
    "clause",
    "policy",
    "term",
    "terms",
    "risk",
    "risks",
    "summary",
    "document",
    "report",
    "section",
    "study",
    "lease",
    "contract",
    "material",
    "critical",
    "important",
    "factor",
    "factors",
    "additional",
    "other",
    "with",
    "from",
    "that",
    "this",
    "over",
    "under",
    "and",
    "the",
    "for",
    "per",
    "fee",
    "fees",
    "cost",
    "costs",
    "returned",
    "monthly",
    "annual",
    "long",
    "lower",
    "modest",
    "gain",
    "limit",
}


def _is_omission_already_covered_in_summary(
    proposal: RawLLMOmission,
    summary_text: Optional[str],
) -> bool:
    """Deterministically drop false-alarm omissions already addressed in summary_text."""
    if not summary_text or not summary_text.strip():
        return False

    summary_norm = normalize_text(summary_text)
    quote_norm = normalize_text(proposal.evidence_quote or "")
    if len(quote_norm) >= 24 and quote_norm in summary_norm:
        return True
    summary_nums = extract_parsed_numbers(summary_text)
    summary_words = set(re.findall(r"[a-z]{3,}", summary_norm))

    # Deduplicated distinctive topic words (including 3-letter domain terms like nsf, ppv, pet)
    seen_kw: set[str] = set()
    title_keywords: list[str] = []
    for w in re.findall(r"[a-z]{3,}", normalize_text(proposal.title)):
        if w not in _GENERIC_OMISSION_WORDS and w not in seen_kw:
            seen_kw.add(w)
            title_keywords.append(w)

    key_nums = [
        n
        for n in extract_parsed_numbers(proposal.key_value or "")
        if n.kind != "date"
    ]

    # Case 1: Omission specifies key numeric terms (e.g. $2,700, $1.1B, 56.5%)
    if key_nums:
        all_nums_present = all(
            any(_numbers_numerically_match(kn, sn, allow_rounding=True) for sn in summary_nums)
            for kn in key_nums
        )
        if not all_nums_present:
            return False
        if not title_keywords:
            return True
        matched_kw = sum(1 for kw in title_keywords if kw in summary_words)
        required_kw = min(2, len(title_keywords))
        return matched_kw >= required_kw and (matched_kw / len(title_keywords)) >= 0.50

    # Case 2: Purely qualitative omission -> covered only if most distinctive title terms appear in summary
    if len(title_keywords) >= 2:
        matched_kw = sum(1 for kw in title_keywords if kw in summary_words)
        return (matched_kw / len(title_keywords)) >= 0.70

    return False


def verify_omission_proposal(
    proposal: RawLLMOmission,
    document: ExtractedDocument,
    summary_text: Optional[str],
    audit_id: str,
    threshold: Optional[float] = None,
) -> Optional[VerifiedOmission]:
    """Deterministically verify a proposed omission against the PDF and summary.

    Returns None (dropping the proposal) if:
    - The quoted clause does not exist in the PDF (>=85% + numeric integrity), OR
    - The summary already covers the clause's key figures and topic.
    """
    if not proposal.evidence_quote or not proposal.evidence_quote.strip():
        return None
    if re.search(r"<[^>]{3,}>", proposal.title or "") or re.search(
        r"<[^>]{3,}>", proposal.evidence_quote
    ):
        return None

    if _is_omission_already_covered_in_summary(proposal, summary_text):
        return None

    anchor = verify_quote_against_document(
        quote=proposal.evidence_quote,
        claimed_page=proposal.page_number,
        document=document,
        threshold=threshold,
    )
    if not anchor.verified or anchor.matched_page is None:
        return None

    verified_quote = (
        proposal.evidence_quote.strip()
        if anchor.method.endswith("exact_normalized")
        else (anchor.matched_text or proposal.evidence_quote.strip())
    )

    why = (proposal.why_it_matters or "").strip()
    if anchor.reanchored and anchor.original_page is not None:
        note = (
            f"Citation re-anchored from page {anchor.original_page} "
            f"to page {anchor.matched_page}."
        )
        why = f"{why} ({note})" if why else note

    return VerifiedOmission(
        id=proposal.id,
        title=proposal.title.strip(),
        category=proposal.category,
        severity=proposal.severity,
        omitted_detail=proposal.omitted_detail.strip(),
        key_value=proposal.key_value.strip() if proposal.key_value and proposal.key_value.strip() else None,
        page_number=anchor.matched_page,
        evidence_quote=verified_quote,
        citation_verified=True,
        reanchored_from_page=anchor.original_page if anchor.reanchored else None,
        match_confidence=anchor.match_confidence,
        why_it_matters=why or "Material clause present in source PDF but omitted from summary.",
        highlight_image_url=f"/api/audit/{audit_id}/page/{anchor.matched_page}?omission_id={proposal.id}",
        source_snippet=anchor.source_snippet,
    )


def verify_omission_proposals(
    proposals: list[RawLLMOmission],
    document: ExtractedDocument,
    summary_text: Optional[str],
    audit_id: str,
    threshold: Optional[float] = None,
) -> list[VerifiedOmission]:
    """Verify, filter, and deduplicate proposed material omissions."""
    verified: list[VerifiedOmission] = []
    seen_keys: set[tuple[int, str]] = set()

    for proposal in proposals:
        item = verify_omission_proposal(
            proposal=proposal,
            document=document,
            summary_text=summary_text,
            audit_id=audit_id,
            threshold=threshold,
        )
        if item is None:
            continue
        dedupe_key = (item.page_number, normalize_text(item.evidence_quote)[:80])
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        verified.append(item)

    # Sort HIGH severity first, then by page number
    verified.sort(key=lambda o: (0 if o.severity.value == "HIGH" else 1, o.page_number, o.id))
    return verified


def build_audit_response(
    audit_id: str,
    document: ExtractedDocument,
    proposals: list[RawLLMVerification],
    omission_proposals: Optional[list[RawLLMOmission]] = None,
    summary_text: Optional[str] = None,
    generated_summary: bool = False,
    model_used: Optional[str] = None,
    threshold: Optional[float] = None,
    lens: str = "general",
    inference: Optional[InferenceMetadata] = None,
) -> AuditResponse:
    """Verify all proposed claims and omissions deterministically and build AuditResponse."""
    audited_claims = [
        verify_claim_proposal(
            proposal=proposal,
            document=document,
            audit_id=audit_id,
            threshold=threshold,
        )
        for proposal in proposals[: settings.max_claims]
    ]
    verified_omissions = (
        verify_omission_proposals(
            proposals=omission_proposals,
            document=document,
            summary_text=summary_text,
            audit_id=audit_id,
            threshold=threshold,
        )
        if omission_proposals
        else []
    )
    counts = tally_claim_counts(audited_claims)
    trust_score = compute_trust_score(counts)
    return AuditResponse(
        audit_id=audit_id,
        document_title=document.title,
        page_count=document.page_count,
        trust_score=trust_score,
        formula_note=TRUST_SCORE_FORMULA_NOTE,
        counts=counts,
        claims=audited_claims,
        omissions=verified_omissions,
        summary_text=summary_text,
        generated_summary=generated_summary,
        model_used=model_used,
        inference=inference,
        scanned_pdf_warning=document.is_scanned_warning,
        ocr_used=document.ocr_used,
        vision_ocr_used=document.vision_ocr_used,
        lens=lens,
    )
