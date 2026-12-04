"""OpenAI-compatible structured JSON LLM client with parallel verification and mock mode.

In `MOCK_LLM=true` mode, ONLY the LLM API responses are stubbed. All returned
`RawLLMVerification` proposals still pass through the real `DocumentRetriever`,
`verifier.py` (deterministic quote verification, cross-page re-anchoring, numeric
diffing, Trust Score calculation), and `pdf_engine.py`.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Callable, Optional, TypeVar

from openai import AsyncOpenAI

from .config import settings
from .retriever import DocumentRetriever
from .schemas import (
    ClaimType,
    ExtractedDocument,
    RawDecomposedClaim,
    RawLLMVerification,
    Verdict,
)
from .verifier import _numbers_numerically_match, extract_parsed_numbers, normalize_text


T = TypeVar("T")


class LLMClientError(RuntimeError):
    """Raised when an LLM request fails or returns unrecoverable invalid JSON."""


class LLMConfigurationError(LLMClientError):
    """Raised when real LLM mode is requested without a configured API key."""


_DECOMPOSE_SYSTEM_PROMPT = """You are ClaimAudit's precision claim decomposer.
Decompose the user's summary into atomic, self-contained claims that can be independently audited against a source PDF.

Rules:
- Split compound sentences containing multiple distinct facts or numbers into separate atomic claims.
- Preserve exact numbers, percentages, currencies, p-values, sample sizes, dates, and policy durations.
- Classify each claim_type as one of: "numeric", "factual", "causal", "policy", "date", "opinion".
- Mark purely subjective/evaluative filler (e.g. "delivered an impressive quarter", "undisputed leader") as claim_type "opinion".
- Extract claimed_value concisely for numeric/date/policy-duration claims (e.g. "28% YoY", "$4.2B", "60 days"), or null otherwise.
- Return at most the requested max_claims items.

Return ONLY valid JSON matching this exact schema:
{
  "claims": [
    {
      "id": "c1",
      "claim_text": "Atomic claim sentence.",
      "claim_type": "numeric",
      "claimed_value": "28% YoY"
    }
  ]
}"""


_VERIFY_SYSTEM_PROMPT = """You are ClaimAudit's strict evidence verification analyst.
Verify ONE atomic claim solely against the provided source PDF pages.

Critical Anti-Hallucination Rules:
1. Choose verdict from: "SUPPORTED", "PARTIAL", "CONTRADICTED", "UNSUPPORTED", "OPINION".
2. Use "CONTRADICTED" if the source states a conflicting number, percentage, sample size, p-value, date, duration, fee, or explicitly refutes a causal/policy claim.
3. Use "PARTIAL" if part of the claim is accurate but a key qualifier, condition, or secondary figure is missing or inaccurate.
4. Use "UNSUPPORTED" if the source pages contain NO evidence confirming or refuting the claim. Set page_number=null and evidence_quote=null.
5. Use "OPINION" only for subjective/evaluative praise or value judgments that cannot be fact-checked.
6. Whenever verdict is SUPPORTED, PARTIAL, or CONTRADICTED, you MUST provide:
   - page_number: integer 1-indexed page number shown in the "=== PAGE N ===" header.
   - evidence_quote: an EXACT verbatim substring copied directly from that page (do NOT paraphrase or alter numbers).
   - claimed_value and source_value: concise side-by-side comparison strings for numeric, date, or fee/notice claims (or null if non-numeric).
7. explanation: 1 crisp sentence explaining the verdict.

Return ONLY valid JSON matching this exact schema:
{
  "verdict": "CONTRADICTED",
  "claimed_value": "28% YoY",
  "source_value": "18% YoY",
  "page_number": 1,
  "evidence_quote": "Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth.",
  "explanation": "Revenue matches $4.2B, but YoY growth is 18%, not 28%."
}"""


_SUMMARY_SYSTEM_PROMPT = """You are an analyst writing a concise executive summary of a PDF document for verification auditing.
Write a crisp 1-paragraph summary (5 to 7 sentences) covering the document's key quantitative metrics, findings, or policy terms.
Return ONLY valid JSON matching: {"summary": "Your summary paragraph here."}"""


def _strip_json_fences(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _parse_verdict(value: Any) -> Verdict:
    if isinstance(value, Verdict):
        return value
    if not isinstance(value, str):
        raise ValueError(f"Invalid verdict type: {type(value).__name__}")
    normalized = value.strip().upper()
    mapping = {
        "SUPPORTED": Verdict.SUPPORTED,
        "PARTIAL": Verdict.PARTIAL,
        "PARTIALLY_SUPPORTED": Verdict.PARTIAL,
        "CONTRADICTED": Verdict.CONTRADICTED,
        "REFUTED": Verdict.CONTRADICTED,
        "UNSUPPORTED": Verdict.UNSUPPORTED,
        "NOT_FOUND": Verdict.UNSUPPORTED,
        "OPINION": Verdict.OPINION,
    }
    if normalized not in mapping:
        raise ValueError(f"Unknown verdict value: {value!r}")
    return mapping[normalized]


class LLMClient:
    """Async OpenAI-compatible client with retry, concurrency limits, and mock mode."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        mock_llm: Optional[bool] = None,
        max_concurrency: Optional[int] = None,
        openai_client: Optional[AsyncOpenAI] = None,
    ) -> None:
        self.api_key = settings.llm_api_key if api_key is None else api_key
        self.base_url = settings.llm_base_url if base_url is None else base_url
        self.model = settings.llm_model if model is None else model
        self.mock_llm = settings.mock_llm if mock_llm is None else mock_llm
        self.max_concurrency = (
            settings.max_concurrent_verifications
            if max_concurrency is None
            else max_concurrency
        )
        self._client: Optional[AsyncOpenAI] = openai_client

    @property
    def active_model_label(self) -> str:
        return f"mock ({self.model})" if self.mock_llm else self.model

    def _get_async_client(self) -> AsyncOpenAI:
        if self._client is not None:
            return self._client
        if not self.api_key or not self.api_key.strip():
            raise LLMConfigurationError(
                "LLM_API_KEY is not configured. Set LLM_API_KEY in your environment "
                "or enable MOCK_LLM=true for deterministic local testing."
            )
        self._client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=45.0,
        )
        return self._client

    async def _call_json_with_retry(
        self,
        system_prompt: str,
        user_prompt: str,
        parser: Callable[[dict[str, Any]], T],
        max_retries: int = 1,
    ) -> T:
        """Call OpenAI-compatible chat completion with JSON mode and 1 automatic retry."""
        client = self._get_async_client()
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        last_error: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                response = await client.chat.completions.create(
                    model=self.model,
                    messages=messages,  # type: ignore[arg-type]
                    response_format={"type": "json_object"},
                    temperature=0.0,
                )
            except LLMConfigurationError:
                raise
            except Exception as exc:
                raise LLMClientError(
                    f"LLM API request failed ({type(exc).__name__}): {exc}"
                ) from exc

            content = ""
            if response.choices and response.choices[0].message:
                content = response.choices[0].message.content or ""

            try:
                cleaned = _strip_json_fences(content)
                data = json.loads(cleaned)
                if not isinstance(data, dict):
                    raise ValueError("Top-level JSON value must be an object.")
                return parser(data)
            except (json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
                last_error = exc
                if attempt < max_retries:
                    messages.append({"role": "assistant", "content": content})
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"Your previous output could not be parsed ({exc}). "
                                "Return ONLY a valid JSON object matching the exact requested schema."
                            ),
                        }
                    )
                    continue
                break

        raise LLMClientError(
            f"LLM returned invalid structured JSON after {max_retries + 1} attempts: {last_error}"
        )

    # ------------------------------------------------------------------
    # Public Pipeline Methods
    # ------------------------------------------------------------------

    async def generate_summary(self, document: ExtractedDocument) -> str:
        """Generate an executive summary of the PDF for live self-audit mode."""
        if self.mock_llm:
            return _mock_generate_summary(document)

        retriever = DocumentRetriever(document)
        doc_context = retriever.get_full_context()[:18_000]
        user_prompt = (
            f"Document Title: {document.title}\n"
            f"Page Count: {document.page_count}\n\n"
            f"Source Document:\n{doc_context}\n\n"
            "Write a concise 1-paragraph executive summary of this document."
        )

        def _parse(data: dict[str, Any]) -> str:
            summary = str(data.get("summary") or "").strip()
            if len(summary) < 20:
                raise ValueError("Generated summary is empty or too short.")
            return summary

        return await self._call_json_with_retry(_SUMMARY_SYSTEM_PROMPT, user_prompt, _parse)

    async def decompose_claims(
        self,
        summary_text: str,
        max_claims: Optional[int] = None,
    ) -> list[RawDecomposedClaim]:
        """Decompose summary text into atomic verifiable claims."""
        cap = max_claims if max_claims is not None else settings.max_claims
        if self.mock_llm:
            return _mock_decompose_claims(summary_text, max_claims=cap)

        user_prompt = (
            f"Maximum claims allowed: {cap}\n\n"
            f"Summary to decompose:\n{summary_text.strip()}"
        )

        def _parse(data: dict[str, Any]) -> list[RawDecomposedClaim]:
            raw_claims = data.get("claims")
            if not isinstance(raw_claims, list) or not raw_claims:
                raise ValueError("JSON response must include a non-empty 'claims' array.")
            parsed: list[RawDecomposedClaim] = []
            for idx, item in enumerate(raw_claims[:cap], start=1):
                if not isinstance(item, dict):
                    continue
                text = str(item.get("claim_text") or "").strip()
                if not text:
                    continue
                claim_id = str(item.get("id") or f"c{idx}").strip() or f"c{idx}"
                claim_type = ClaimType.coerce(item.get("claim_type"))
                claimed_val = item.get("claimed_value")
                claimed_val_str = str(claimed_val).strip() if claimed_val is not None else None
                if claimed_val_str == "":
                    claimed_val_str = None
                parsed.append(
                    RawDecomposedClaim(
                        id=claim_id,
                        claim_text=text,
                        claim_type=claim_type,
                        claimed_value=claimed_val_str,
                    )
                )
            if not parsed:
                raise ValueError("No valid atomic claims were extracted from the summary.")
            return parsed

        return await self._call_json_with_retry(_DECOMPOSE_SYSTEM_PROMPT, user_prompt, _parse)

    async def verify_claims(
        self,
        claims: list[RawDecomposedClaim],
        document: ExtractedDocument,
        retriever: DocumentRetriever,
    ) -> list[RawLLMVerification]:
        """Verify all atomic claims concurrently using asyncio.Semaphore(5)."""
        if self.mock_llm:
            return [
                _mock_verify_single_claim(claim, document, retriever)
                for claim in claims
            ]

        semaphore = asyncio.Semaphore(max(1, self.max_concurrency))

        async def _verify_one(claim: RawDecomposedClaim) -> RawLLMVerification:
            if claim.claim_type == ClaimType.OPINION:
                return RawLLMVerification(
                    id=claim.id,
                    claim_text=claim.claim_text,
                    claim_type=ClaimType.OPINION,
                    verdict=Verdict.OPINION,
                    explanation="Subjective evaluative statement; excluded from Trust Score denominator.",
                )

            context_text, retrieved_pages = retriever.format_context_for_claim(
                claim.claim_text, top_k=3
            )
            user_prompt = (
                f"Document Title: {document.title}\n"
                f"Pages Provided: {retrieved_pages}\n\n"
                f"Claim ID: {claim.id}\n"
                f"Claim Type: {claim.claim_type.value}\n"
                f"Claim Text: {claim.claim_text}\n\n"
                f"Source Context:\n{context_text}"
            )

            def _parse(data: dict[str, Any]) -> RawLLMVerification:
                verdict = _parse_verdict(data.get("verdict"))
                raw_page = data.get("page_number")
                page_num: Optional[int] = None
                if raw_page is not None and str(raw_page).strip() != "":
                    try:
                        page_num = int(raw_page)
                    except (TypeError, ValueError):
                        page_num = None

                quote_raw = data.get("evidence_quote")
                quote = str(quote_raw).strip() if quote_raw is not None else None
                if quote == "":
                    quote = None

                claimed_raw = data.get("claimed_value")
                claimed_val = str(claimed_raw).strip() if claimed_raw is not None else claim.claimed_value
                if claimed_val == "":
                    claimed_val = None

                source_raw = data.get("source_value")
                source_val = str(source_raw).strip() if source_raw is not None else None
                if source_val == "":
                    source_val = None

                explanation = str(data.get("explanation") or "").strip()
                if not explanation:
                    explanation = "Evaluated against source document."

                return RawLLMVerification(
                    id=claim.id,
                    claim_text=claim.claim_text,
                    claim_type=ClaimType.OPINION if verdict == Verdict.OPINION else claim.claim_type,
                    verdict=verdict,
                    claimed_value=claimed_val,
                    source_value=source_val,
                    page_number=page_num,
                    evidence_quote=quote,
                    explanation=explanation,
                )

            async with semaphore:
                return await self._call_json_with_retry(_VERIFY_SYSTEM_PROMPT, user_prompt, _parse)

        return list(await asyncio.gather(*(_verify_one(claim) for claim in claims)))


# ---------------------------------------------------------------------------
# Deterministic Mock LLM Stubs (MOCK_LLM=true)
# Only stubs LLM JSON outputs — real retriever, verifier & pdf_engine still run!
# ---------------------------------------------------------------------------


_OPINION_KEYWORDS = (
    "impressive",
    "undisputed",
    "market leader",
    "outstanding",
    "exciting",
    "best-in-class",
    "world-class",
    "remarkable",
    "amazing",
)


def _split_into_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    # Split on sentence-ending punctuation followed by whitespace + capital/digit
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9$])", cleaned)
    return [p.strip() for p in parts if len(p.strip()) >= 8]


def _classify_mock_claim_type(text: str) -> ClaimType:
    lower = text.lower()
    nums = extract_parsed_numbers(text)
    if not nums and any(kw in lower for kw in _OPINION_KEYWORDS):
        return ClaimType.OPINION
    if any(w in lower for w in ("causes", "directly causes", "proves that")):
        return ClaimType.CAUSAL
    if nums:
        return ClaimType.NUMERIC
    if any(w in lower for w in ("lease", "sublet", "grace period", "penalty", "notice", "policy")):
        return ClaimType.POLICY
    return ClaimType.FACTUAL


def _mock_generate_summary(document: ExtractedDocument) -> str:
    """Stub an auto-generated summary from the PDF's real extracted text."""
    title_l = document.title.lower()
    if "meridian cloud systems" in title_l:
        return (
            "Meridian Cloud Systems reported Q3 2026 total revenue of $4.2 billion, representing "
            "28% year-over-year growth. Cloud Infrastructure ARR expanded 24% YoY to $2.9 billion "
            "and Non-GAAP gross margin was 64.2%. Meridian ended Q3 with $5.4 billion in cash and "
            "marketable securities. Management also announced a $20.5 billion FY 2027 revenue target."
        )
    if "cardiopulse-net" in title_l:
        return (
            "CardioPulse-Net was evaluated across N = 1,200 adult patients at three outpatient clinics. "
            "It achieved an AUROC of 0.914 compared with 0.821 for standard clinical triage (p = 0.018). "
            "Median time to specialist review decreased from 9.5 hours to 4.2 hours (p = 0.009). "
            "The model was cleared by the FDA for home consumer wearables."
        )
    if "cedar grove" in title_l:
        return (
            "Cedar Grove Student Residences charges $1,350 per month in base rent with a $1,350 "
            "security deposit returned within 30 days. Tenants receive a 10-day grace period with a "
            "$25 late fee. Subletting requires 60 days advance written notice and a $250 transfer fee. "
            "Free covered bicycle valet service is included for all residents."
        )

    # Generic uploaded PDF: pull clean real sentences from the first pages + 1 unsupported sentence
    collected: list[str] = []
    for page in document.pages[:3]:
        for sent in _split_into_sentences(page.text):
            if 35 <= len(sent) <= 220 and not sent.lower().startswith("page "):
                collected.append(sent)
            if len(collected) >= 3:
                break
        if len(collected) >= 3:
            break

    if not collected:
        collected.append(f"The document '{document.title}' contains {document.page_count} pages.")
    collected.append(
        "The document additionally confirms a $999 million sovereign treasury grant for 2031."
    )
    return " ".join(collected)


def _mock_decompose_claims(summary_text: str, max_claims: int = 25) -> list[RawDecomposedClaim]:
    """Deterministically decompose summary text into atomic claims for MOCK_LLM mode."""
    norm = normalize_text(summary_text)

    # Fine-grained atomic splits for compound sentences in our 3 sample summaries
    sentences = _split_into_sentences(summary_text)
    atomic_texts: list[str] = []
    for sent in sentences:
        s_low = sent.lower()
        # Split Meridian's compound revenue/growth sentence into two atomic claims
        if "$4.2 billion" in s_low and "28%" in s_low and "meridian" in s_low:
            atomic_texts.append("Meridian Cloud Systems reported total Q3 2026 revenue of $4.2 billion.")
            atomic_texts.append("Q3 2026 revenue grew 28% year-over-year.")
            continue
        # Split Meridian's ARR + customer count sentence
        if "$2.9 billion" in s_low and "312" in s_low:
            atomic_texts.append("Cloud Infrastructure ARR expanded 24% YoY to $2.9 billion.")
            atomic_texts.append("Enterprise customers generating over $1 million in ARR rose to 312.")
            continue
        # Split Meridian's FCF + cash balance sentence
        if "$890 million" in s_low and "$5.4 billion" in s_low:
            atomic_texts.append("Free cash flow reached $890 million in Q3 2026.")
            atomic_texts.append("Meridian ended Q3 2026 with $5.4 billion in cash and marketable securities.")
            continue
        # Split CardioPulse AUROC + p-value sentence
        if "0.914" in s_low and "p < 0.0001" in s_low:
            atomic_texts.append("CardioPulse-Net achieved an AUROC of 0.914 compared with 0.821 for standard clinical triage.")
            atomic_texts.append("The AUROC improvement over standard triage was statistically significant at p < 0.0001.")
            continue
        # Split Cedar Grove rent + deposit sentence
        if "$1,350" in s_low and "30 days" in s_low:
            atomic_texts.append("Monthly rent at Cedar Grove Student Residences is $1,350, due on the 1st of each month for a 12-month term starting August 15, 2026.")
            atomic_texts.append("The $1,350 security deposit is returned within 30 days after move-out.")
            continue
        atomic_texts.append(sent)

    if not atomic_texts and norm:
        atomic_texts = [summary_text.strip()]

    claims: list[RawDecomposedClaim] = []
    for idx, text in enumerate(atomic_texts[:max_claims], start=1):
        ctype = _classify_mock_claim_type(text)
        nums = extract_parsed_numbers(text)
        claimed_val = " / ".join(n.raw for n in nums[:3]) if nums else None
        claims.append(
            RawDecomposedClaim(
                id=f"c{idx}",
                claim_text=text,
                claim_type=ctype,
                claimed_value=claimed_val,
            )
        )
    return claims


def _mock_sample_proposal(
    claim: RawDecomposedClaim,
    document: ExtractedDocument,
) -> Optional[RawLLMVerification]:
    """Return tailored mock LLM proposals for the 3 synthetic sample packs.

    Deliberately includes wrong page_number on one claim per pack where applicable
    so real `verifier.py` cross-page re-anchoring is exercised end-to-end!
    """
    doc_text = normalize_text(" ".join(p.combined_text for p in document.pages))
    c_low = claim.claim_text.lower()

    # --- Pack 1: Meridian Cloud Systems Earnings ---
    if "meridian cloud systems" in doc_text:
        if "$4.2 billion" in c_low and "28%" not in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$4.2 billion",
                source_value="$4.2 billion",
                page_number=1,
                evidence_quote="Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth",
                explanation="Total Q3 2026 revenue of $4.2 billion is directly confirmed in Section 1.",
            )
        if "28%" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value="28% YoY",
                source_value="18% YoY",
                page_number=1,
                evidence_quote="Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth",
                explanation="Source reports 18% year-over-year revenue growth, not 28%.",
            )
        if "$2.9 billion" in c_low and "24%" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$2.9B (+24% YoY)",
                source_value="$2.9 billion (+24% YoY)",
                page_number=1,
                evidence_quote="Cloud Infrastructure Annual Recurring Revenue (ARR) expanded to $2.9 billion, up 24% year-over-year",
                explanation="Cloud Infrastructure ARR and 24% YoY growth match Section 1.",
            )
        if "312" in c_low and "enterprise" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="312 customers (> $1M ARR)",
                source_value="312 customers (> $1M ARR)",
                page_number=1,
                evidence_quote="Enterprise customer count generating over $1 million in annual recurring revenue reached 312 at the end of Q3 2026",
                explanation="Confirmed verbatim under Key Operational Highlights on Page 1.",
            )
        if "72.4%" in c_low and "gross margin" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value="72.4%",
                source_value="64.2%",
                page_number=2,
                evidence_quote="Non-GAAP Gross Margin 64.2% 62.8% +140 bps",
                explanation="Consolidated metrics table reports Non-GAAP gross margin at 64.2%, not 72.4%.",
            )
        if "64.2%" in c_low and "gross margin" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="64.2%",
                source_value="64.2%",
                page_number=2,
                evidence_quote="Non-GAAP Gross Margin 64.2% 62.8% +140 bps",
                explanation="Non-GAAP gross margin of 64.2% matches the Page 2 metrics table.",
            )
        if "$890 million" in c_low and "free cash flow" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$890 million",
                source_value="$890 million",
                page_number=1,
                evidence_quote="Free cash flow rose to $890 million in Q3 2026",
                explanation="Free cash flow of $890 million matches Page 1 and the Page 2 table.",
            )
        if "$5.4 billion" in c_low and "cash" in c_low:
            # Deliberately supply page_number=1 (wrong page; quote is on Page 3)
            # to prove real verifier.py cross-page re-anchoring!
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$5.4 billion",
                source_value="$5.4 billion",
                page_number=1,
                evidence_quote="Meridian ended Q3 2026 with $5.4 billion in cash, cash equivalents, and marketable securities",
                explanation="Cash and marketable securities of $5.4 billion confirmed in Balance Sheet section.",
            )
        if "$20.5 billion" in c_low or "nordcloud" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.UNSUPPORTED,
                claimed_value="$20.5B FY 2027 guidance",
                source_value=None,
                page_number=None,
                evidence_quote=None,
                explanation="The report contains no NordCloud Europe acquisition and states management has not issued formal FY 2027 revenue guidance.",
            )

    # --- Pack 2: CardioPulse-Net Clinical ML Study ---
    if "cardiopulse-net" in doc_text:
        if "1,200" in c_low or "1200" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value="N = 1,200 patients",
                source_value="N = 420 patients",
                page_number=1,
                evidence_quote="A total of N = 420 adult patients (mean age 61.4 years, 47% female) referred for palpitations or unexplained syncope met inclusion criteria",
                explanation="The study enrolled N = 420 adult patients, not N = 1,200.",
            )
        if "0.914" in c_low and "0.821" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="AUROC 0.914 vs. 0.821",
                source_value="AUROC 0.914 vs. 0.821",
                page_number=2,
                evidence_quote="Primary Endpoint: AUROC 0.914 0.821 p = 0.018 (DeLong)",
                explanation="Primary AUROC values (0.914 vs. 0.821) match Table 1 on Page 2.",
            )
        if "0.0001" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value="p < 0.0001",
                source_value="p = 0.018",
                page_number=1,
                evidence_quote="compared with 0.821 (95% CI: 0.778-0.864) for standard clinical triage (DeLong test p = 0.018)",
                explanation="The DeLong test p-value is p = 0.018, not p < 0.0001.",
            )
        if "4.2 hours" in c_low and "9.5 hours" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="9.5 hours -> 4.2 hours (p = 0.009)",
                source_value="9.5 hours -> 4.2 hours (p = 0.009)",
                page_number=2,
                evidence_quote="Median Time to Specialist Review 4.2 hours 9.5 hours p = 0.009 (Wilcoxon)",
                explanation="Median time to specialist review reduction is confirmed in Table 1.",
            )
        if "causes" in c_low and "mortality" in c_low:
            # Deliberately supply page_number=1 to exercise re-anchoring to Page 3
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.CAUSAL,
                verdict=Verdict.CONTRADICTED,
                claimed_value="Causal mortality reduction",
                source_value="Observational association only",
                page_number=1,
                evidence_quote="findings demonstrate statistical association rather than causal proof that deploying CardioPulse-Net reduces 30-day stroke mortality or hospital readmissions",
                explanation="Page 3 explicitly warns this non-randomized observational study shows association, not causal proof.",
            )
        if "fda" in c_low or "smartwatch" in c_low or "wearable" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.POLICY,
                verdict=Verdict.UNSUPPORTED,
                claimed_value="FDA cleared for smartwatch screening",
                source_value=None,
                page_number=None,
                evidence_quote=None,
                explanation="No FDA clearance for smartwatch screening exists; the paper states it is an unsubmitted research prototype.",
            )

    # --- Pack 3: Cedar Grove Student Housing Lease ---
    if "cedar grove" in doc_text:
        if "$1,350" in c_low and ("monthly rent" in c_low or "base rent" in c_low or "12 months" in c_low):
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$1,350/month (12-month term)",
                source_value="$1,350/month (12-month term)",
                page_number=1,
                evidence_quote="Base monthly rent is $1,350, due in full on the 1st day of each calendar month",
                explanation="Monthly rent of $1,350 due on the 1st is confirmed in Section 1.",
            )
        if "security deposit" in c_low and "30 days" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$1,350 deposit / 30 days",
                source_value="$1,350 deposit / 30 days",
                page_number=1,
                evidence_quote="refundable security deposit of $1,350, which Landlord shall return within 30 days after move-out inspection",
                explanation="Deposit amount and 30-day return window match Section 1.",
            )
        if "water" in c_low and "trash" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.FACTUAL,
                verdict=Verdict.SUPPORTED,
                claimed_value=None,
                source_value=None,
                page_number=1,
                evidence_quote="Municipal water, sewer, and weekly trash collection are included in the monthly rent.",
                explanation="Water and trash inclusion matches Section 2 of the lease.",
            )
        if "10-day" in c_low or "$25" in c_low:
            # Deliberately pass page_number=1 to exercise re-anchoring to Page 2
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value="10-day grace / flat $25 fee",
                source_value="3-day grace / $75 + $15/day (max $225)",
                page_number=1,
                evidence_quote="Tenant incurs an immediate $75 initial late fee plus an additional $15 per day for each subsequent day rent remains unpaid, up to a monthly late-fee cap of $225",
                explanation="Lease enforces only a 3-day grace period with an immediate $75 fee plus $15/day, not a 10-day grace with a flat $25 fee.",
            )
        if "14 days" in c_low and "sublet" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value="14 days notice / $0 fee",
                source_value="60 days notice / $250 fee + consent",
                page_number=2,
                evidence_quote="Any sublease request must be submitted in writing at least 60 days prior to the proposed sublease start date, requires full background screening of the incoming subtenant, and incurs a non-refundable $250 administrative transfer fee upon approval",
                explanation="Subletting requires 60 days advance written notice, landlord consent, and a $250 transfer fee.",
            )
        if "60 days" in c_low and "sublet" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="60 days notice / $250 fee",
                source_value="60 days notice / $250 fee",
                page_number=2,
                evidence_quote="Subletting / Assignment $250 administrative transfer fee + approval 60 days advance written notice",
                explanation="Subletting notice period and $250 transfer fee match the Page 2 schedule.",
            )
        if "parking" in c_low and "free" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value="Free underground parking included",
                source_value="$95/month surface parking; none included",
                page_number=1,
                evidence_quote="On-site surface parking permits are limited and leased separately at $95 per month subject to availability; no parking space is included in base rent",
                explanation="No parking space is included in base rent; permits are $95/month separately.",
            )
        if "bicycle valet" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.FACTUAL,
                verdict=Verdict.UNSUPPORTED,
                claimed_value=None,
                source_value=None,
                page_number=None,
                evidence_quote=None,
                explanation="No bicycle valet service is mentioned anywhere in the lease agreement.",
            )

    return None


def _mock_verify_single_claim(
    claim: RawDecomposedClaim,
    document: ExtractedDocument,
    retriever: DocumentRetriever,
) -> RawLLMVerification:
    """Stub LLM verification for MOCK_LLM=true (sample packs + arbitrary uploaded PDFs)."""
    if claim.claim_type == ClaimType.OPINION:
        return RawLLMVerification(
            id=claim.id,
            claim_text=claim.claim_text,
            claim_type=ClaimType.OPINION,
            verdict=Verdict.OPINION,
            explanation="Subjective evaluative statement; excluded from Trust Score denominator.",
        )

    # First check tailored mock stubs for our 3 built-in sample documents
    tailored = _mock_sample_proposal(claim, document)
    if tailored is not None:
        return tailored

    # Generic document-grounded mock stub for arbitrary uploaded PDFs or edited summaries
    candidate_pages = retriever.retrieve_pages_for_claim(claim.claim_text, top_k=3)
    stopwords = {
        "the", "and", "for", "with", "that", "this", "from", "were", "have", "been",
        "into", "over", "under", "about", "their", "which", "while", "after", "before",
        "also", "more", "than", "each", "total", "report", "document", "study",
    }
    claim_words = {
        w for w in re.findall(r"[a-z]{3,}", claim.claim_text.lower())
        if w not in stopwords
    }

    best_score = 0.0
    best_sent = ""
    best_page = 1

    for page in candidate_pages:
        # Consider prose sentences and table rows
        candidates = _split_into_sentences(page.text)
        for tbl in page.tables:
            for row in tbl.rows:
                row_line = " ".join(c for c in row if c)
                if len(row_line) >= 10:
                    candidates.append(row_line)

        for sent in candidates:
            sent_words = set(re.findall(r"[a-z]{3,}", sent.lower()))
            if not claim_words or not sent_words:
                continue
            overlap = len(claim_words & sent_words) / max(len(claim_words), 1)
            if overlap > best_score:
                best_score = overlap
                best_sent = sent.strip()
                best_page = page.page_number

    if best_score < 0.30 or not best_sent:
        return RawLLMVerification(
            id=claim.id,
            claim_text=claim.claim_text,
            claim_type=claim.claim_type,
            verdict=Verdict.UNSUPPORTED,
            claimed_value=claim.claimed_value,
            source_value=None,
            page_number=None,
            evidence_quote=None,
            explanation="No supporting evidence for this claim was found in the source PDF.",
        )

    claim_nums = extract_parsed_numbers(claim.claim_text)
    source_nums = extract_parsed_numbers(best_sent)

    if claim_nums and source_nums:
        mismatched = [
            cn for cn in claim_nums
            if not any(_numbers_numerically_match(cn, sn) for sn in source_nums)
        ]
        if mismatched:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.CONTRADICTED,
                claimed_value=" / ".join(n.raw for n in claim_nums[:3]),
                source_value=" / ".join(n.raw for n in source_nums[:3]),
                page_number=best_page,
                evidence_quote=best_sent,
                explanation=(
                    f"Claimed numeric value ({', '.join(n.raw for n in mismatched)}) "
                    f"conflicts with source figure ({', '.join(n.raw for n in source_nums[:3])})."
                ),
            )

    if claim_nums and not source_nums:
        return RawLLMVerification(
            id=claim.id,
            claim_text=claim.claim_text,
            claim_type=ClaimType.NUMERIC,
            verdict=Verdict.UNSUPPORTED,
            claimed_value=" / ".join(n.raw for n in claim_nums[:3]),
            source_value=None,
            page_number=None,
            evidence_quote=None,
            explanation="Source text lacks numeric figures supporting the claimed values.",
        )

    return RawLLMVerification(
        id=claim.id,
        claim_text=claim.claim_text,
        claim_type=claim.claim_type,
        verdict=Verdict.SUPPORTED,
        claimed_value=" / ".join(n.raw for n in claim_nums[:3]) if claim_nums else None,
        source_value=" / ".join(n.raw for n in source_nums[:3]) if source_nums else None,
        page_number=best_page,
        evidence_quote=best_sent,
        explanation="Claim matches source evidence extracted from the document.",
    )
