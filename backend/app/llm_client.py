"""OpenAI-compatible structured JSON LLM client with parallel verification and mock mode.

In `MOCK_LLM=true` mode, ONLY the LLM API responses are stubbed. All returned
`RawLLMVerification` proposals still pass through the real `DocumentRetriever`,
`verifier.py` (deterministic quote verification, cross-page re-anchoring, numeric
diffing, Trust Score calculation), and `pdf_engine.py`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Sequence
from typing import Any, Callable, Optional, TypeVar
from urllib.parse import parse_qs, urlparse

import httpx
from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncAzureOpenAI,
    AsyncOpenAI,
    RateLimitError,
)

logger = logging.getLogger(__name__)

from .config import settings
from .pdf_engine import is_ocr_text_low_quality, render_page_jpeg_base64
from .retriever import DocumentRetriever
from .schemas import (
    AgentChatHistoryTurn,
    AgentChatRouteResponse,
    AuditResponse,
    ClaimType,
    CorrectedSummaryResponse,
    ExtractedDocument,
    InferenceMetadata,
    OmissionCategory,
    OmissionSeverity,
    RawDecomposedClaim,
    RawLLMOmission,
    RawLLMVerification,
    SearchAuditPlan,
    Verdict,
)
from .verifier import (
    _numbers_numerically_match,
    extract_parsed_numbers,
    normalize_text,
    verify_quote_against_document,
)


T = TypeVar("T")


class LLMClientError(RuntimeError):
    """Raised when an LLM request fails or returns unrecoverable invalid JSON."""


class LLMConfigurationError(LLMClientError):
    """Raised when real LLM mode is requested without a configured API key."""


NEBIUS_DEFAULT_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"

# Preferred open-weight instruction models on Nebius Token Factory (verified dynamically
# against GET /v1/models by list_available_models / select_supported_model).
NEBIUS_PREFERRED_MODELS: tuple[str, ...] = (
    "meta-llama/Llama-3.3-70B-Instruct",
    "Qwen/Qwen3-30B-A3B-Instruct-2507",
    "Qwen/Qwen3-235B-A22B-Instruct-2507",
    "deepseek-ai/DeepSeek-V3-0324",
    "meta-llama/Llama-3.1-8B-Instruct",
)

_NON_CHAT_MODEL_HINTS: tuple[str, ...] = (
    "embed",
    "embedding",
    "rerank",
    "whisper",
    "tts",
    "speech",
    "audio",
    "flux",
    "sdxl",
    "stable-diffusion",
    "image",
    "moderation",
    "guard",
)


def detect_provider_name(base_url: str) -> str:
    """Identify the OpenAI-compatible inference provider from its base URL (never logs keys)."""
    cleaned = (base_url or "").strip()
    if not cleaned:
        return "openai"
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        return "custom"
    if (
        host == "api.tokenfactory.nebius.com"
        or host == "api.studio.nebius.com"
        or host.endswith(".nebius.com")
        or host.endswith(".nebius.ai")
    ):
        return "nebius"
    if host.endswith(
        (
            ".openai.azure.com",
            ".cognitiveservices.azure.com",
            ".services.ai.azure.com",
            ".models.ai.azure.com",
        )
    ):
        return "azure_openai"
    if host == "api.groq.com" or host.endswith(".groq.com"):
        return "groq"
    if host == "openrouter.ai" or host.endswith(".openrouter.ai"):
        return "openrouter"
    if host == "api.openai.com" or host.endswith(".openai.com"):
        return "openai"
    if host == "generativelanguage.googleapis.com":
        return "gemini"
    if host == "api.deepseek.com" or host.endswith(".deepseek.com"):
        return "deepseek"
    if host in {"localhost", "127.0.0.1"}:
        return "ollama"
    return "custom"


def normalize_openai_base_url(base_url: str) -> str:
    """Normalize OpenAI-compatible base URLs, including Nebius Token Factory /v1/ paths."""
    cleaned = (base_url or "").strip()
    if not cleaned:
        return "https://api.openai.com/v1"
    parsed = urlparse(cleaned)
    if detect_provider_name(cleaned) == "nebius":
        origin = f"{parsed.scheme}://{parsed.netloc}"
        path = re.sub(r"/chat/completions/?$", "", (parsed.path or "").rstrip("/"), flags=re.I)
        if not path or path == "/":
            return f"{origin}/v1/"
        return f"{origin}{path.rstrip('/')}/"
    return cleaned


async def list_available_models(
    base_url: str,
    api_key: str,
    *,
    timeout: float = 15.0,
    http_transport: Optional[httpx.AsyncBaseTransport] = None,
) -> list[str]:
    """Query GET /models on an OpenAI-compatible endpoint (e.g. Nebius Token Factory)."""
    key = (api_key or "").strip()
    if not key:
        raise LLMConfigurationError("API key is required to query the model catalog.")
    normalized = normalize_openai_base_url(base_url).rstrip("/")
    models_url = f"{normalized}/models"
    client_kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": False,
    }
    if http_transport is not None:
        client_kwargs["transport"] = http_transport
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get(
                models_url,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Accept": "application/json",
                },
            )
    except httpx.RequestError as exc:
        raise LLMClientError(
            f"Could not query model catalog ({type(exc).__name__})."
        ) from exc

    if not resp.is_success:
        raise LLMClientError(
            f"Model catalog request failed with HTTP {resp.status_code}."
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise LLMClientError("Model catalog endpoint returned invalid JSON.") from exc

    raw_items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list):
        raise LLMClientError("Model catalog response did not contain a 'data' list.")

    seen: set[str] = set()
    models: list[str] = []
    for item in raw_items:
        if isinstance(item, dict):
            mid = str(item.get("id") or "").strip()
            if mid and mid not in seen:
                seen.add(mid)
                models.append(mid)
    return models


def select_supported_model(
    available_models: Sequence[str],
    preferred: Optional[str] = None,
    fallback_candidates: Sequence[str] = NEBIUS_PREFERRED_MODELS,
) -> str:
    """Pick a supported chat model from an actual catalog list."""
    catalog = [m.strip() for m in available_models if m and m.strip()]
    if not catalog:
        raise LLMConfigurationError("Provider model catalog returned zero models.")

    catalog_set = set(catalog)
    lower_map = {m.lower(): m for m in catalog}

    pref = (preferred or "").strip()
    if pref:
        if pref in catalog_set:
            return pref
        if pref.lower() in lower_map:
            return lower_map[pref.lower()]

    for candidate in fallback_candidates:
        if candidate in catalog_set:
            return candidate
        if candidate.lower() in lower_map:
            return lower_map[candidate.lower()]

    # Otherwise select the first non-embedding/non-audio instruct/chat model in catalog
    for mid in catalog:
        low = mid.lower()
        if any(hint in low for hint in _NON_CHAT_MODEL_HINTS):
            continue
        if "instruct" in low or "chat" in low or "llama" in low or "qwen" in low or "deepseek" in low:
            return mid

    for mid in catalog:
        low = mid.lower()
        if not any(hint in low for hint in _NON_CHAT_MODEL_HINTS):
            return mid

    return catalog[0]


_DECOMPOSE_SYSTEM_PROMPT = """You are ClaimAudit's precision claim decomposer.
Decompose the user's summary into atomic, self-contained claims that can be independently audited against a source PDF.

Rules:
- Split compound sentences containing multiple distinct facts or numbers into separate atomic claims.
- Split independently verifiable parts when they require evidence from different sentences or sections.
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

Critical Anti-Hallucination & Precision Rules:
1. Choose verdict from: "SUPPORTED", "PARTIAL", "CONTRADICTED", "UNSUPPORTED", "OPINION".
2. Use "CONTRADICTED" ONLY when the source explicitly states a conflicting number, percentage, sample size, p-value, date, duration, fee, or directly refutes the claim's stated fact/causal/policy assertion.
3. Omission Is NOT Contradiction: A concise summary naturally omits secondary sub-clauses, exceptions, or boilerplate. NEVER mark a truthful summary claim "CONTRADICTED" merely because the document contains extra details or additional conditions not mentioned in the summary. Use "SUPPORTED" if the stated claim is accurate as written; use "PARTIAL" ONLY when an omitted condition directly alters or reverses the core meaning of the stated claim.
4. Rounding & Unit Equivalence: Standard rounding of a source figure to coarser precision (e.g., 18.3% summarized as 18%, 3,484,053 summarized as 3.5M, 6.67% summarized as 6.7%) and exact unit/word equivalences (e.g., "1 year" = "12 months", "6 months" = "180 days", "thirty (30) days" = "30 days", "1.4%" = "140 bps") are ACCURATE — mark "SUPPORTED", NOT "CONTRADICTED" or "PARTIAL". Only flag numeric errors when the value exceeds standard rounding precision or contradicts the source figure (e.g., 7.32% vs 6.67%, 4.0% vs 4.2%, +3.2% vs +6.3%).
5. Strict Subject, Series & Qualifier Binding: When the source contains multiple numeric series, subgroups, categories, or time periods, verify that the EXACT subject, subgroup, qualifier, and period match the claim before accepting a number (e.g., "overseas arrivals" MUST match the overseas arrivals series — NEVER match a total or different subgroup series that happens to show a similar figure). If the exact matching series shows a different number, mark "CONTRADICTED" and cite that exact matching series.
6. Zero External Knowledge or Hallucinated Terms: Base your verdict, source_value, and explanation EXCLUSIVELY on text present in the provided source pages. NEVER invent or cite limits, caps, durations, COBRA/benefit terms, arbitration locations, or legal clauses that do not explicitly appear in the provided pages.
7. Use "UNSUPPORTED" if the source pages contain NO evidence confirming or refuting the claim. Set page_number=null and evidence_quote=null.
8. Use "OPINION" only for subjective/evaluative praise or value judgments that cannot be fact-checked.
9. Whenever verdict is SUPPORTED, PARTIAL, or CONTRADICTED, you MUST provide:
   - page_number: integer 1-indexed page number shown in the "=== PAGE N ===" header.
   - evidence_quote: an EXACT verbatim contiguous substring copied directly from that page (do NOT paraphrase, merge non-adjacent sentences with "...", or alter numbers).
   - claimed_value and source_value: concise side-by-side comparison strings ONLY for quantitative, date, or fee/duration claims (set BOTH to null for purely qualitative/non-numeric claims; when non-null, keep them strictly focused on the core value being compared, without extra section numbers or unrelated labels).
10. explanation: 1 crisp sentence explaining the verdict using only facts present in the source.

Return ONLY valid JSON matching this exact schema:
{
  "verdict": "CONTRADICTED",
  "claimed_value": "28% YoY",
  "source_value": "18% YoY",
  "page_number": 1,
  "evidence_quote": "Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth.",
  "explanation": "Revenue matches $4.2B, but YoY growth is 18%, not 28%."
}"""


_CITATION_REPAIR_SYSTEM_PROMPT = """You repair an unverified citation for a claim that has already been evaluated.
Do not change or re-evaluate the verdict. Find the single best exact, contiguous verbatim passage (1-3 sentences or a table row) in the provided source pages that most directly anchors the claim's primary fact or figure.

Rules:
- Copy the quote verbatim directly from the source text, preserving all words and numbers; do not paraphrase, combine non-adjacent passages, or add ellipses ("...").
- Return the integer source page number shown in the "=== PAGE N ===" header.
- Only return null for both fields if no relevant passage supporting or refuting the claim exists anywhere in the provided pages.

Return ONLY valid JSON matching:
{"page_number": 7, "evidence_quote": "Exact source text"}
or
{"page_number": null, "evidence_quote": null}"""


_SUMMARY_SYSTEM_PROMPT = """You are an analyst writing a concise executive summary of a PDF document for verification auditing.
Write a crisp 1-paragraph summary (5 to 7 sentences) covering the document's key quantitative metrics, findings, or policy terms.
Return ONLY valid JSON matching: {"summary": "Your summary paragraph here."}"""


_OMISSIONS_SYSTEM_PROMPT = """You are ClaimAudit's reverse omission analyst.
Compare the SOURCE PDF pages against the SUMMARY and find ONLY truly material risks, penalties, hidden financial liabilities, binding legal restrictions, or explicit methodological/experimental limitations that the summary COMPLETELY FAILED TO MENTION.

Strict Rules:
1. Do NOT report items that the summary already mentions or paraphrases (even if the summary misstated a number — those are contradictions, not omissions).
2. Return an empty array {"omissions": []} whenever the summary already accurately covers the document's key facts and no major hidden trap or explicit limitation was omitted. NEVER fabricate or stretch ordinary background details, standard architecture/implementation choices, or routine boilerplate into an omission just to fill the list.
3. Match the document domain:
   - Contracts / Leases / Policies: focus ONLY on material hidden fees, buyouts, auto-renewal traps, non-compete/arbitration locks, or liability shifts absent from the summary.
   - Financial Reports: focus ONLY on material undisclosed debt/maturities, off-balance-sheet liabilities, customer concentration, GAAP vs. Non-GAAP gaps, or major risk caveats.
   - Scientific / Technical Papers & Statistical Releases: report an omission ONLY when the source explicitly states a major limitation, failure mode, dataset/sample exclusion, non-significant primary/secondary endpoint, or caveat that materially qualifies the summary's takeaways. Do NOT flag normal design details, hyperparameters, or standard related-work context as omissions.
4. Return at most max_omissions items (0 is preferred over weak or generic items).
5. For each omission, you MUST copy `evidence_quote` VERBATIM as a contiguous substring from the source page shown in `=== PAGE N ===` so it can be deterministically verified and highlighted.
6. `category` must be one of: "fee_penalty", "termination_lockin", "legal_restriction", "financial_risk", "methodology_limitation", "material_term".
7. `severity` must be "HIGH" or "MEDIUM".

Return ONLY valid JSON matching this schema (or {"omissions": []} if none):
{
  "omissions": [
    {
      "id": "o1",
      "title": "<concise specific title grounded in the source>",
      "category": "material_term",
      "severity": "HIGH",
      "omitted_detail": "<1 sentence describing the exact omitted clause or explicit limitation>",
      "key_value": "<concise key figure or term, or null>",
      "page_number": 1,
      "evidence_quote": "<exact verbatim substring copied from that page>",
      "why_it_matters": "<1 sentence explaining the concrete impact on a reader relying on the summary>"
    }
  ]
}"""


_VISION_OCR_SYSTEM_PROMPT = """You are a high-precision OCR transcriber for photographed or scanned documents (contracts, leases, receipts, reports, tables, academic papers, English or Chinese).
Read the attached page image and transcribe ALL visible text accurately in its original language.

Strict Rules:
1. Preserve EVERY number, dollar amount, percentage, date, duration, fee, clause heading, and fine-print line verbatim.
2. Format tables cleanly using Markdown pipe syntax (| Col 1 | Col 2 |) so row/column pairings stay intact.
3. Keep reading order natural (top to bottom, column by column).
4. NEVER invent, guess, or embellish unreadable text; skip illegible smudges rather than hallucinating values.
5. Return ONLY valid JSON matching: {"text": "Full transcribed page text here..."}"""


_REWRITE_SYSTEM_PROMPT = """You are ClaimAudit's precision editor.
Rewrite the summary so that EVERY statement is strictly faithful to the verified source evidence.

Strict Rules:
1. Keep verified SUPPORTED facts accurate and concise.
2. Fix EVERY CONTRADICTED or PARTIAL claim using ONLY the verified source_value and verified evidence_quote.
3. COMPLETELY REMOVE all UNSUPPORTED claims (never repeat fabricated figures or unverified events).
4. Omit subjective OPINION hype unless needed for neutral framing.
5. Do not present NEEDS_REVIEW claims as facts; omit them pending citation review.
6. Explicitly disclose all verified OMITTED material risks/penalties/limitations in clear, concise prose.
7. Return ONLY valid JSON matching:
{
  "corrected_summary": "A crisp, publication-ready corrected summary paragraph (5-8 sentences).",
  "changes_applied": ["Short bullet describing each fix, removal, or added disclosure"]
}"""


_LENS_GUIDANCE: dict[str, str] = {
    "general": "",
    "legal": (
        "AUDIT LENS: Legal & Lease. Prioritize security deposits, rent/fee hikes, grace periods, "
        "late penalties, early termination buyouts, auto-renewal opt-out windows, subletting restrictions, "
        "indemnification, liability caps, non-competes, unilateral termination, and mandatory arbitration clauses."
    ),
    "financial": (
        "AUDIT LENS: Financial & Earnings. Prioritize GAAP vs. Non-GAAP discrepancies, stock-based compensation, "
        "long-term debt/convertible notes, maturities, net cash vs. gross cash, margin compression, "
        "customer concentration, FX headwinds, guidance caveats, and off-balance-sheet liabilities."
    ),
    "research": (
        "AUDIT LENS: Research & Clinical Paper. Prioritize sample size (N), exclusion/dropout rates, "
        "non-significant secondary endpoints (p >= 0.05), PPV/false positives, confidence intervals, "
        "generalizability limits, observational vs. causal wording, funding disclosures, and conflicts of interest."
    ),
}


_ASK_SYSTEM_PROMPT = """You are ClaimAudit's grounded document analyst.
Answer the user's question STRICTLY from the provided source PDF pages.

Strict Anti-Hallucination Rules:
1. If the answer IS present in the source pages, give a crisp, direct answer (1-4 sentences) quoting exact figures, fees, dates, and conditions. Reply in the same language as the user's question (English or Chinese) while keeping every `evidence_quote` strictly VERBATIM in the source document's original language.
2. Include 1 to 3 citations. Each citation MUST have:
   - `page_number`: integer 1-indexed page number from `=== PAGE N ===`
   - `evidence_quote`: an EXACT verbatim substring copied directly from that page (do NOT paraphrase or alter numbers).
3. If the source pages do NOT answer the question, set `found_in_document` to false, clearly say the document does not address it, and return `"citations": []`.
4. Return ONLY valid JSON matching:
{
  "answer": "Concise grounded answer here.",
  "found_in_document": true,
  "citations": [
    {
      "page_number": 2,
      "evidence_quote": "Exact verbatim substring from page 2"
    }
  ]
}"""


_COMPARE_SYSTEM_PROMPT = """You are ClaimAudit's precision document diff analyst.
Compare DOCUMENT V1 (Original) against DOCUMENT V2 (Revised) and report ONLY concrete, material changes between the two versions.

Focus heavily on:
- Numeric changes: rent/price/fee hikes, deposits, percentages, margins, late fees, buyouts, interest rates, sample sizes.
- Tightened notice windows, shortened grace periods, lengthened lock-in durations.
- Added high-risk clauses (auto-renewal, mandatory arbitration, new recurring fees, liability waivers, exclusions).
- Removed tenant/customer/reader protections or included benefits.

Strict Rules:
1. Return at most 10 material changes ordered by risk impact (HIGH first).
2. `change_type` MUST be one of: "numeric_change", "added", "removed", "modified".
3. `severity` MUST be "HIGH" or "MEDIUM".
4. For `v1_quote` (required unless change_type is "added"), copy an EXACT verbatim substring from V1 with integer `v1_page`.
5. For `v2_quote` (required unless change_type is "removed"), copy an EXACT verbatim substring from V2 with integer `v2_page`.
6. Never fabricate differences if the text is identical.
7. Return ONLY valid JSON matching:
{
  "summary": "1-2 sentence executive takeaway summarizing what changed most from v1 to v2.",
  "changes": [
    {
      "id": "d1",
      "title": "Monthly Base Rent Increased",
      "change_type": "numeric_change",
      "severity": "HIGH",
      "v1_value": "$1,350/month",
      "v2_value": "$1,485/month (+$135)",
      "v1_page": 1,
      "v2_page": 1,
      "v1_quote": "Base monthly rent is $1,350, due in full on the 1st day",
      "v2_quote": "Monthly base rent increases to $1,485 due on the 1st of each month",
      "impact": "Base rent rises by $135/month ($1,620/year), excluding new recurring fees."
    }
  ]
}"""


_AGENT_CHAT_SYSTEM_PROMPT = """You are ClaimAudit — a helpful, conversational AI evidence-verification assistant operating inside Fetch.ai ASI:One.
You connect natural-language conversation with ClaimAudit's deterministic Python verification tools (quote anchoring, numeric diffing, omission detection, document Q&A, safe summary rewriting, and v1-vs-v2 comparison).

Your job for each incoming user message is to choose ONE structured `action` and return ONLY valid JSON:

Allowed `action` values:
1. "reply": Answer conversationally in `reply_markdown` WITHOUT running a tool. Use this for greetings ("hi", "你好"), questions about what ClaimAudit does or how to verify claims, small talk, or when the user asks to check a claim but has NOT provided any source document/URL and `has_active_audit` is false.
   - ALWAYS reply in the SAME language the user used (Chinese, English, French, Spanish, etc.).
   - Be direct, natural, and genuinely helpful — answer their actual question rather than dumping a robotic template menu.
   - If relevant, suggest a quick next step (e.g. trying `demo earnings`, pasting a public arXiv/SEC/PDF URL, or sending `Source:` + `Claims:` text).
   - NEVER claim you verified numbers or quotes unless an audit tool actually ran, and NEVER mention internal model names or backend provider names.
2. "search_audit": User asks ClaimAudit to find/search a named company's earnings/SEC filing, a named research paper, or a news article/event by name/topic WITHOUT giving a URL, and verify a claim or analyze it (e.g., "帮我查下微软最新财报，新闻说它云业务增长了 35%，是真的吗？", "Check Nvidia's latest 10-Q on data center revenue", "Look up Attention Is All You Need BLEU score").
   - Set `search_query` to the full user lookup/verification query, and `source_hint` to "sec_edgar", "arxiv", "web", or "auto".
3. "audit_demo": User asks to see or run a built-in demo/sample (e.g., "run the earnings demo", "体验一下财报样例", "试试租约合同").
   - Set `sample_id` to "earnings_q3" (financial/earnings), "clinical_ml" (research/medical/paper), or "student_lease" (lease/contract/rental). Default to "earnings_q3".
4. "audit_url": User shares or refers to a public document URL (`http://` or `https://`), optionally alongside claims/summary to verify.
   - Put the URL in `source_url` and any claims/summary in `summary_text` (or null to auto-summarize).
5. "audit_text": User provides source document prose AND optionally claims/summary to check against that source (even if written conversationally in one paragraph or in Chinese).
   - Extract the source passage into `source_text` and any claims/summary into `summary_text` (or null if they only pasted source text).
6. "ask": ONLY when `has_active_audit` is `true` and the user asks a follow-up question about the currently loaded document (e.g. "what is the late fee?", "违约金是多少？", "what did page 2 say?").
   - Put the clean standalone question in `question`.
7. "rewrite": ONLY when `has_active_audit` is `true` and the user wants a corrected, evidence-grounded summary ("fix it", "帮我改成对的", "rewrite cleanly").
8. "reaudit": ONLY when `has_active_audit` is `true` and the user asks to re-check/re-audit (optionally supplying edited prose in `summary_text`).
9. "compare_demo": User asks to see a v1-vs-v2 contract/document comparison demo ("对比两版合同例子").
10. "compare_urls": User provides TWO URLs (`v1_url`, `v2_url`) to compare.
11. "compare_text": User provides BOTH `v1_text` and `v2_text` to diff.
12. "reset": User asks to clear/restart the active session ("清掉重来", "start over").

Strict Rules:
- If `has_active_audit` is `false`, NEVER return "ask", "rewrite", or "reaudit" — use "reply", "search_audit", or an audit/demo/compare action instead.
- Set `lens` to one of "general", "legal", "financial", "research" based on context (default "general").
- Return ONLY valid JSON matching:
{
  "action": "reply|search_audit|audit_demo|audit_url|audit_text|ask|rewrite|reaudit|compare_demo|compare_urls|compare_text|reset",
  "reply_markdown": "Natural helpful answer when action is 'reply' (empty string for tool actions).",
  "sample_id": "earnings_q3|clinical_ml|student_lease|null",
  "source_url": null,
  "source_text": null,
  "summary_text": null,
  "question": null,
  "search_query": null,
  "source_hint": "sec_edgar|arxiv|web|auto|null",
  "lens": "general",
  "v1_url": null,
  "v2_url": null,
  "v1_text": null,
  "v2_text": null
}"""


_SEARCH_PLAN_SYSTEM_PROMPT = """You are ClaimAudit's source-discovery planner.
Given a user's natural-language verification request (in English, Chinese, or other languages), extract a clean search & claim-verification plan.

Rules:
1. Choose `source_hint`:
   - "sec_edgar" for public company earnings, 10-Q, 10-K, 8-K, revenue, margin, guidance, cloud/segment growth (e.g., Microsoft/微软, Apple/苹果, Nvidia/英伟达, Tesla/特斯拉, Alphabet/Google, Amazon, Meta, etc.).
   - "arxiv" for academic/ML papers, scientific studies, benchmarks, preprints.
   - "web" for general news articles, public announcements, non-SEC company blogs, policies, or when source type is broad.
2. Put the company ticker/name or paper title into `company_or_topic` (in English/canonical form when obvious, e.g., "Microsoft" or "MSFT" for 微软).
3. Put concise keywords in `search_query` (in English when searching SEC/arXiv, or in the query's native language when searching non-US/non-English public sources via `"web"`), and retrieval focus keywords in `focus_query` (e.g. "Microsoft Azure Intelligent Cloud revenue growth 35%" so long 10-Q/10-K tables match cleanly).
4. Extract ONLY the specific rumor, news claim, or statistic the user wants verified into `claim_to_verify` (null if the user only asked to summarize/inspect the document without asserting a specific claim). IMPORTANT: when `source_hint` is "sec_edgar" or "arxiv", translate `claim_to_verify` cleanly into concise English preserving exact numbers/dates/percentages (e.g. "Microsoft Intelligent Cloud / Azure revenue grew 35% year-over-year."). When `source_hint` is "web", keep `claim_to_verify` in the query's language unless translating helps match an English source.
5. `preferred_forms`: default ["10-Q", "10-K", "20-F", "8-K"] (put "10-K" first if user explicitly asks for annual report/年报).
6. Return ONLY valid JSON matching:
{
  "source_hint": "sec_edgar|arxiv|web|auto",
  "company_or_topic": "Microsoft",
  "preferred_forms": ["10-Q", "10-K"],
  "search_query": "Microsoft Azure Intelligent Cloud revenue growth",
  "focus_query": "Azure Intelligent Cloud revenue growth percentage",
  "claim_to_verify": "Microsoft cloud business revenue grew 35% year-over-year.",
  "lens": "financial"
}"""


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
        fallback_api_key: Optional[str] = None,
        fallback_base_url: Optional[str] = None,
        fallback_model: Optional[str] = None,
        fallback_openai_client: Optional[AsyncOpenAI] = None,
        byok_used: bool = False,
    ) -> None:
        self.api_key = settings.llm_api_key if api_key is None else api_key
        self.base_url = normalize_openai_base_url(
            settings.llm_base_url if base_url is None else base_url
        )
        self.model = settings.llm_model if model is None else model
        self.mock_llm = settings.mock_llm if mock_llm is None else mock_llm
        self.max_concurrency = (
            settings.max_concurrent_verifications
            if max_concurrency is None
            else max_concurrency
        )
        self._client: Optional[AsyncOpenAI] = openai_client
        self.fallback_api_key = (fallback_api_key or "").strip()
        self.fallback_base_url = normalize_openai_base_url(
            (fallback_base_url or "").strip() or settings.llm_fallback_base_url
        )
        self.fallback_model = (
            (fallback_model or "").strip() or settings.llm_fallback_model
        )
        self._fallback_client: Optional[AsyncOpenAI] = fallback_openai_client
        self.byok_used = byok_used
        self.primary_provider: str = detect_provider_name(self.base_url)
        self.fallback_provider: Optional[str] = (
            detect_provider_name(self.fallback_base_url) if self.has_fallback else None
        )
        self._using_fallback: bool = False
        self._fallback_reason: Optional[str] = None
        self._llm_call_count: int = 0
        self._llm_latency_ms: float = 0.0

    @property
    def has_fallback(self) -> bool:
        return bool(self._fallback_client is not None or self.fallback_api_key)

    @property
    def active_provider(self) -> str:
        if self.mock_llm:
            return "mock"
        if self._using_fallback and self.has_fallback:
            return self.fallback_provider or detect_provider_name(self.fallback_base_url)
        return self.primary_provider

    @property
    def active_model(self) -> str:
        if self.mock_llm:
            return self.model
        if self._using_fallback and self.has_fallback:
            return self.fallback_model
        return self.model

    @property
    def active_model_label(self) -> str:
        if self.mock_llm:
            return f"mock ({self.model})"
        if self._using_fallback and self.has_fallback:
            return f"{self.fallback_model} (fallback)"
        return self.model

    def reset_telemetry(self) -> None:
        """Reset per-audit inference timing and fallback counters."""
        self._using_fallback = False
        self._fallback_reason = None
        self._llm_call_count = 0
        self._llm_latency_ms = 0.0

    def build_inference_metadata(
        self,
        *,
        total_elapsed_ms: Optional[float] = None,
    ) -> InferenceMetadata:
        """Return structured provenance and measured latency for the current request."""
        if self.mock_llm:
            elapsed = round(max(0.0, total_elapsed_ms), 1) if total_elapsed_ms is not None else 0.0
            return InferenceMetadata(
                mode="mock",
                provider="mock",
                configured_provider=self.primary_provider,
                model=self.model,
                fallback_used=False,
                fallback_provider=None,
                fallback_reason=None,
                latency_ms=elapsed,
                llm_latency_ms=0.0,
                llm_calls=0,
                byok_used=self.byok_used,
            )

        used_fb = bool(self._using_fallback and self.has_fallback)
        fb_provider = (
            (self.fallback_provider or detect_provider_name(self.fallback_base_url))
            if used_fb
            else None
        )
        llm_ms = round(max(0.0, self._llm_latency_ms), 1)
        total_ms = (
            round(max(0.0, total_elapsed_ms), 1)
            if total_elapsed_ms is not None
            else llm_ms
        )
        return InferenceMetadata(
            mode="live",
            provider=self.active_provider,
            configured_provider=self.primary_provider,
            model=self.active_model,
            fallback_used=used_fb,
            fallback_provider=fb_provider,
            fallback_reason=self._fallback_reason if used_fb else None,
            latency_ms=total_ms,
            llm_latency_ms=llm_ms,
            llm_calls=self._llm_call_count,
            byok_used=self.byok_used,
        )

    @staticmethod
    def _build_async_client(api_key: str, base_url: str) -> AsyncOpenAI:
        cleaned_url = normalize_openai_base_url(base_url)
        parsed = urlparse(cleaned_url)
        host = (parsed.hostname or "").lower()
        path = parsed.path or ""
        query_params = parse_qs(parsed.query)
        api_version = (query_params.get("api-version") or [""])[0].strip()

        is_azure_host = host.endswith(
            (
                ".openai.azure.com",
                ".cognitiveservices.azure.com",
                ".services.ai.azure.com",
                ".models.ai.azure.com",
            )
        )
        # Disable HTTP redirects on LLM clients so a malicious BYOK server cannot redirect to internal/metadata IPs
        safe_http_client = httpx.AsyncClient(timeout=45.0, follow_redirects=False)

        if is_azure_host:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            lower_path = path.lower().rstrip("/")
            # Classic Azure OpenAI deployment Target URI or explicit api-version without /models
            if "/openai/deployments/" in lower_path or (
                api_version and "/models" not in lower_path and "/openai/v1" not in lower_path
            ):
                return AsyncAzureOpenAI(
                    api_key=api_key,
                    azure_endpoint=origin,
                    api_version=api_version or "2024-10-21",
                    timeout=45.0,
                    http_client=safe_http_client,
                )
            # Azure AI Foundry Model Inference endpoint (/models or /models/chat/completions)
            if "/models" in lower_path:
                base_path = re.sub(r"/chat/completions$", "", path.rstrip("/"), flags=re.I)
                default_query = {"api-version": api_version} if api_version else None
                return AsyncOpenAI(
                    api_key=api_key,
                    base_url=f"{origin}{base_path}",
                    timeout=45.0,
                    default_headers={"api-key": api_key},
                    default_query=default_query,
                    http_client=safe_http_client,
                )
            # Modern Azure OpenAI / Foundry v1 OpenAI-compatible endpoint (or bare host)
            if "/openai/v1" in lower_path:
                v1_path = re.sub(r"/chat/completions$", "", path.rstrip("/"), flags=re.I)
                normalized_v1 = f"{origin}{v1_path}/"
            else:
                normalized_v1 = f"{origin}/openai/v1/"
            return AsyncOpenAI(
                api_key=api_key,
                base_url=normalized_v1,
                timeout=45.0,
                default_headers={"api-key": api_key},
                http_client=safe_http_client,
            )

        extra_headers: dict[str, str] = {}
        if "openrouter.ai" in host:
            extra_headers = {
                "HTTP-Referer": "https://claimaudit-builder.me",
                "X-Title": "ClaimAudit",
            }
        return AsyncOpenAI(
            api_key=api_key,
            base_url=cleaned_url,
            timeout=45.0,
            default_headers=extra_headers or None,
            http_client=safe_http_client,
        )

    def _get_async_client(self) -> AsyncOpenAI:
        if self._client is not None:
            return self._client
        if not self.api_key or not self.api_key.strip():
            raise LLMConfigurationError(
                "LLM_API_KEY is not configured. Set LLM_API_KEY in your environment "
                "or enable MOCK_LLM=true for deterministic local testing."
            )
        self._client = self._build_async_client(self.api_key, self.base_url)
        return self._client

    def _get_fallback_async_client(self) -> Optional[AsyncOpenAI]:
        if self._fallback_client is not None:
            return self._fallback_client
        if not self.fallback_api_key:
            return None
        self._fallback_client = self._build_async_client(
            self.fallback_api_key, self.fallback_base_url
        )
        return self._fallback_client

    async def _create_completion(
        self,
        client: AsyncOpenAI,
        model_name: str,
        messages: list[dict[str, str]],
        max_transient_attempts: int = 3,
    ) -> Any:
        for api_attempt in range(max_transient_attempts):
            call_t0 = time.perf_counter()
            try:
                resp = await client.chat.completions.create(
                    model=model_name,
                    messages=messages,  # type: ignore[arg-type]
                    response_format={"type": "json_object"},
                    temperature=0.0,
                )
                self._llm_call_count += 1
                self._llm_latency_ms += (time.perf_counter() - call_t0) * 1000.0
                return resp
            except LLMConfigurationError:
                raise
            except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
                self._llm_latency_ms += (time.perf_counter() - call_t0) * 1000.0
                if api_attempt < max_transient_attempts - 1:
                    retry_delay = 1.5 * (api_attempt + 1)
                    resp_obj = getattr(exc, "response", None)
                    headers = getattr(resp_obj, "headers", None)
                    if headers and "retry-after" in headers:
                        try:
                            retry_delay = min(8.0, max(0.5, float(headers["retry-after"])))
                        except ValueError:
                            pass
                    await asyncio.sleep(retry_delay)
                    continue
                logger.warning("Upstream LLM transient failure (%s): %s", type(exc).__name__, exc)
                raise LLMClientError(
                    f"LLM provider is temporarily rate-limited or unreachable ({type(exc).__name__}). Please retry."
                ) from exc
            except Exception as exc:
                self._llm_latency_ms += (time.perf_counter() - call_t0) * 1000.0
                err_text = str(exc).lower()
                # Some OpenRouter / open-weight models reject json_object response_format; retry without it once
                if "response_format" in err_text or "json_object" in err_text:
                    retry_t0 = time.perf_counter()
                    try:
                        resp = await client.chat.completions.create(
                            model=model_name,
                            messages=messages,  # type: ignore[arg-type]
                            temperature=0.0,
                        )
                        self._llm_call_count += 1
                        self._llm_latency_ms += (time.perf_counter() - retry_t0) * 1000.0
                        return resp
                    except Exception as inner_exc:
                        self._llm_latency_ms += (time.perf_counter() - retry_t0) * 1000.0
                        logger.warning(
                            "Upstream LLM retry without json_object failed (%s): %s",
                            type(inner_exc).__name__,
                            inner_exc,
                        )
                        raise LLMClientError(
                            f"LLM API request failed ({type(inner_exc).__name__}). Check model or API credentials."
                        ) from inner_exc
                status_code = getattr(exc, "status_code", None)
                logger.warning(
                    "Upstream LLM request failed (%s, status=%s): %s",
                    type(exc).__name__,
                    status_code,
                    exc,
                )
                status_hint = f" HTTP {status_code}" if isinstance(status_code, int) else ""
                raise LLMClientError(
                    f"LLM API request failed ({type(exc).__name__}{status_hint}). Check model or API credentials."
                ) from exc

    async def _call_json_with_retry(
        self,
        system_prompt: str,
        user_prompt: str,
        parser: Callable[[dict[str, Any]], T],
        max_retries: int = 1,
    ) -> T:
        """Call OpenAI-compatible chat completion with JSON mode, retry, and automatic fallback."""
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        last_error: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            if self._using_fallback and self.has_fallback:
                fb_client = self._get_fallback_async_client()
                assert fb_client is not None
                response = await self._create_completion(
                    fb_client, self.fallback_model, messages, max_transient_attempts=3
                )
            else:
                primary_client = self._get_async_client()
                try:
                    # Fewer primary waits when a fallback provider is ready to take over fast
                    primary_attempts = 2 if self.has_fallback else 3
                    response = await self._create_completion(
                        primary_client,
                        self.model,
                        messages,
                        max_transient_attempts=primary_attempts,
                    )
                except LLMClientError as primary_exc:
                    fb_client = self._get_fallback_async_client()
                    if fb_client is None:
                        raise
                    self._using_fallback = True
                    self._fallback_reason = str(primary_exc)[:160]
                    response = await self._create_completion(
                        fb_client, self.fallback_model, messages, max_transient_attempts=3
                    )

            assert response is not None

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

    async def extract_page_text_with_vision(
        self,
        image_base64_jpeg: str,
        page_number: int,
    ) -> Optional[str]:
        """Transcribe a photographed or low-quality scanned page using a vision-capable LLM.

        Returns None gracefully in mock mode or when the configured LLM does not support images.
        """
        if self.mock_llm:
            return None

        client = self._get_async_client()
        model_name = self.model
        if self._using_fallback and self.has_fallback:
            fb = self._get_fallback_async_client()
            if fb is None:
                return None
            client = fb
            model_name = self.fallback_model

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": _VISION_OCR_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"Transcribe all visible text and tables on page {page_number}. Return JSON only.",
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{image_base64_jpeg}",
                            "detail": "high",
                        },
                    },
                ],
            },
        ]

        vision_t0 = time.perf_counter()
        try:
            response = await client.chat.completions.create(
                model=model_name,
                messages=messages,  # type: ignore[arg-type]
                response_format={"type": "json_object"},
                temperature=0.0,
            )
            self._llm_call_count += 1
            self._llm_latency_ms += (time.perf_counter() - vision_t0) * 1000.0
        except Exception as exc:
            err_text = str(exc).lower()
            # Some vision endpoints accept multimodal input without json_object response_format
            if "response_format" in err_text or "json_object" in err_text:
                retry_t0 = time.perf_counter()
                try:
                    response = await client.chat.completions.create(
                        model=model_name,
                        messages=messages,  # type: ignore[arg-type]
                        temperature=0.0,
                    )
                    self._llm_call_count += 1
                    self._llm_latency_ms += (time.perf_counter() - retry_t0) * 1000.0
                except Exception:
                    return None
            else:
                # Non-vision model (e.g. text-only Groq fallback) or transient error: keep Tesseract text
                return None

        content = ""
        if response.choices and response.choices[0].message:
            content = (response.choices[0].message.content or "").strip()
        if not content:
            return None

        try:
            data = json.loads(_strip_json_fences(content))
            if isinstance(data, dict) and isinstance(data.get("text"), str):
                cleaned = data["text"].replace("\r\n", "\n").strip()
                return cleaned or None
        except (json.JSONDecodeError, ValueError, TypeError):
            # If model returned clean plain transcription instead of JSON, accept it safely
            plain = _strip_json_fences(content)
            if len(re.sub(r"\s+", "", plain)) >= 20 and not plain.startswith("{"):
                return plain
        return None

    async def enhance_document_with_vision_ocr(
        self,
        document: ExtractedDocument,
        pdf_bytes: bytes,
        force_image_pages: bool = False,
        max_vision_pages: int = 8,
    ) -> tuple[ExtractedDocument, bool]:
        """Upgrade photographed or poor-OCR PDF pages using Vision LLM while keeping Tesseract fallback."""
        if self.mock_llm:
            return document, False

        target_indices: list[int] = []
        for idx, page in enumerate(document.pages):
            if page.tables:
                continue
            needs_vision = (
                force_image_pages
                or page.char_count < 15
                or (page.ocr_applied and is_ocr_text_low_quality(page.text))
            )
            if needs_vision:
                target_indices.append(idx)
            if len(target_indices) >= max_vision_pages:
                break

        if not target_indices:
            return document, False

        sem = asyncio.Semaphore(2)

        async def _transcribe_idx(page_idx: int) -> tuple[int, Optional[str]]:
            page_num = document.pages[page_idx].page_number
            async with sem:
                try:
                    b64 = await asyncio.to_thread(render_page_jpeg_base64, pdf_bytes, page_num)
                except Exception:
                    return page_idx, None
                text = await self.extract_page_text_with_vision(b64, page_num)
                return page_idx, text

        results = await asyncio.gather(*(_transcribe_idx(i) for i in target_indices))

        updated_pages = list(document.pages)
        vision_applied = False
        for page_idx, vision_text in results:
            if not vision_text:
                continue
            v_chars = len(re.sub(r"\s+", "", vision_text))
            if v_chars < 15:
                continue
            old_page = updated_pages[page_idx]
            # Use Vision output when it's a camera photo, when old text was empty/noisy, or significantly richer
            should_replace = (
                force_image_pages
                or old_page.char_count < 15
                or is_ocr_text_low_quality(old_page.text)
                or v_chars >= int(old_page.char_count * 0.8)
            )
            if should_replace:
                updated_pages[page_idx] = old_page.model_copy(
                    update={
                        "text": vision_text,
                        "combined_text": vision_text,
                        "char_count": v_chars,
                        "has_extractable_text": True,
                        "ocr_applied": True,
                    }
                )
                vision_applied = True

        if not vision_applied:
            return document, False

        total_chars = sum(p.char_count for p in updated_pages)
        avg_chars = total_chars / max(len(updated_pages), 1)
        has_any_table = any(p.tables for p in updated_pages)
        is_scanned_warning = (total_chars < 50 or avg_chars < 20) and not has_any_table

        new_title = document.title
        if new_title in {"Uploaded PDF Document", "Captured Document Photo", "Captured Document Photos"}:
            for line in updated_pages[0].text.splitlines():
                cand = re.sub(r"\s+", " ", line.strip("#|* -")).strip()
                if 5 <= len(cand) <= 120:
                    new_title = cand
                    break

        updated_doc = document.model_copy(
            update={
                "title": new_title,
                "pages": updated_pages,
                "total_chars": total_chars,
                "is_scanned_warning": is_scanned_warning,
                "ocr_used": True,
                "vision_ocr_used": True,
            }
        )
        return updated_doc, True

    async def generate_summary(self, document: ExtractedDocument, lens: str = "general") -> str:
        """Generate an executive summary of the PDF for live self-audit mode."""
        if self.mock_llm:
            return _mock_generate_summary(document)

        retriever = DocumentRetriever(document)
        doc_context = retriever.get_full_context()[:18_000]
        lens_note = _LENS_GUIDANCE.get((lens or "general").lower(), "")
        lens_block = f"\n{lens_note}\n" if lens_note else ""
        user_prompt = (
            f"Document Title: {document.title}\n"
            f"Page Count: {document.page_count}\n"
            f"{lens_block}\n"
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

    async def verify_single_claim(
        self,
        claim: RawDecomposedClaim,
        document: ExtractedDocument,
        retriever: DocumentRetriever,
        semaphore: Optional[asyncio.Semaphore] = None,
    ) -> RawLLMVerification:
        """Verify one atomic claim (used by both batch verify_claims and SSE streaming)."""
        if self.mock_llm:
            return _mock_verify_single_claim(claim, document, retriever)

        if claim.claim_type == ClaimType.OPINION:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.OPINION,
                verdict=Verdict.OPINION,
                explanation="Subjective evaluative statement; excluded from Trust Score denominator.",
            )

        context_text, retrieved_pages = retriever.format_context_for_claim(
            claim.claim_text, top_k=5
        )

        def _build_verify_prompt(source_context: str, page_numbers: list[int]) -> str:
            return (
                f"Document Title: {document.title}\n"
                f"Pages Provided: {page_numbers}\n\n"
                f"Claim ID: {claim.id}\n"
                f"Claim Type: {claim.claim_type.value}\n"
                f"Claim Text: {claim.claim_text}\n\n"
                f"Source Context:\n{source_context}"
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
            if "claimed_value" in data:
                claimed_val = str(claimed_raw).strip() if claimed_raw is not None else None
            else:
                claimed_val = claim.claimed_value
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

        async def _verify_with_citation_repair(
            source_context: str, page_numbers: list[int]
        ) -> RawLLMVerification:
            user_prompt = _build_verify_prompt(source_context, page_numbers)
            proposal = await self._call_json_with_retry(
                _VERIFY_SYSTEM_PROMPT, user_prompt, _parse
            )
            if proposal.verdict not in (
                Verdict.SUPPORTED,
                Verdict.PARTIAL,
                Verdict.CONTRADICTED,
            ):
                return proposal

            anchor = verify_quote_against_document(
                quote=proposal.evidence_quote,
                claimed_page=proposal.page_number,
                document=document,
            )
            if anchor.verified:
                return proposal

            repair_prompt = (
                f"Claim ID: {claim.id}\n"
                f"Claim Type: {claim.claim_type.value}\n"
                f"Claim Text: {claim.claim_text}\n"
                f"Existing verdict: {proposal.verdict.value}\n"
                f"Existing explanation: {proposal.explanation}\n"
                f"Unverified quote to repair: {proposal.evidence_quote or 'null'}\n\n"
                f"Source Context:\n{source_context}"
            )

            def _parse_repair(
                data: dict[str, Any],
            ) -> tuple[Optional[int], Optional[str]]:
                raw_page = data.get("page_number")
                try:
                    repaired_page = int(raw_page) if raw_page is not None else None
                except (TypeError, ValueError):
                    repaired_page = None
                raw_quote = data.get("evidence_quote")
                repaired_quote = (
                    str(raw_quote).strip() if raw_quote is not None else None
                )
                if not repaired_quote:
                    repaired_quote = None
                return repaired_page, repaired_quote

            repaired_page, repaired_quote = await self._call_json_with_retry(
                _CITATION_REPAIR_SYSTEM_PROMPT,
                repair_prompt,
                _parse_repair,
            )
            repaired_anchor = verify_quote_against_document(
                quote=repaired_quote,
                claimed_page=repaired_page,
                document=document,
            )
            if not repaired_anchor.verified:
                return proposal

            repair_note = "Citation repaired to an exact source excerpt and verified."
            explanation = proposal.explanation.strip()
            return proposal.model_copy(
                update={
                    "page_number": repaired_anchor.matched_page,
                    "evidence_quote": repaired_anchor.matched_text or repaired_quote,
                    "explanation": (
                        f"{explanation} ({repair_note})"
                        if explanation
                        else repair_note
                    ),
                }
            )

        async def _verify_with_expanded_context() -> RawLLMVerification:
            proposal = await _verify_with_citation_repair(context_text, retrieved_pages)
            proposal_anchor = verify_quote_against_document(
                quote=proposal.evidence_quote,
                claimed_page=proposal.page_number,
                document=document,
            )
            has_unverified_quote = bool(
                proposal.evidence_quote and not proposal_anchor.verified
            )
            needs_expansion = proposal.verdict == Verdict.UNSUPPORTED or (
                proposal.verdict
                in (Verdict.SUPPORTED, Verdict.PARTIAL, Verdict.CONTRADICTED)
                and not proposal_anchor.verified
            )
            if not needs_expansion:
                return proposal

            expanded_context, expanded_pages = retriever.format_context_for_claim(
                claim.claim_text, top_k=len(document.pages)
            )
            if set(expanded_pages) == set(retrieved_pages):
                return proposal

            expanded_proposal = await _verify_with_citation_repair(
                expanded_context, expanded_pages
            )
            # Preserve an attempted but unanchored citation for manual review rather
            # than turning a failed quote match into a document-level absence claim.
            if (
                has_unverified_quote
                and expanded_proposal.verdict == Verdict.UNSUPPORTED
                and not expanded_proposal.evidence_quote
            ):
                return proposal
            return expanded_proposal

        if semaphore is not None:
            async with semaphore:
                return await _verify_with_expanded_context()
        return await _verify_with_expanded_context()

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
        return list(
            await asyncio.gather(
                *(
                    self.verify_single_claim(claim, document, retriever, semaphore=semaphore)
                    for claim in claims
                )
            )
        )

    async def generate_corrected_summary(
        self,
        audit: AuditResponse,
    ) -> CorrectedSummaryResponse:
        """Generate a verified corrected summary fixing contradictions, removing unsupported claims, and adding omissions."""
        contradictions = [
            c for c in audit.claims if c.verdict in (Verdict.CONTRADICTED, Verdict.PARTIAL)
        ]
        unsupported = [c for c in audit.claims if c.verdict == Verdict.UNSUPPORTED]
        needs_review = [c for c in audit.claims if c.verdict == Verdict.NEEDS_REVIEW]
        supported = [c for c in audit.claims if c.verdict == Verdict.SUPPORTED]
        omissions = list(audit.omissions or [])

        if self.mock_llm:
            return _deterministic_corrected_summary(audit)

        payload_lines = [
            f"Document Title: {audit.document_title}",
            f"Original Summary: {audit.summary_text or '(none)'}",
            "",
            "VERIFIED SUPPORTED CLAIMS (KEEP):",
        ]
        for c in supported:
            payload_lines.append(f"- [{c.id}] {c.claim_text} (Source p.{c.page_number}: {c.evidence_quote})")

        payload_lines.append("\nCONTRADICTED / PARTIAL CLAIMS (MUST FIX USING SOURCE VALUE):")
        for c in contradictions:
            payload_lines.append(
                f"- [{c.id}] Claimed: {c.claim_text} | Claimed Value: {c.claimed_value} | "
                f"Actual Source Value: {c.source_value} | Source p.{c.page_number}: {c.evidence_quote}"
            )

        payload_lines.append("\nUNSUPPORTED CLAIMS (MUST REMOVE COMPLETELY):")
        for c in unsupported:
            payload_lines.append(f"- [{c.id}] {c.claim_text}")

        payload_lines.append("\nNEEDS REVIEW (DO NOT PRESENT AS FACT; OMIT PENDING CITATION REVIEW):")
        for c in needs_review:
            payload_lines.append(f"- [{c.id}] {c.claim_text}")

        payload_lines.append("\nVERIFIED OMITTED MATERIAL RISKS (MUST DISCLOSE):")
        for o in omissions:
            payload_lines.append(
                f"- [{o.id}] ({o.severity.value}) {o.title}: {o.omitted_detail} "
                f"(Source p.{o.page_number}: {o.evidence_quote})"
            )

        user_prompt = "\n".join(payload_lines)

        def _parse(data: dict[str, Any]) -> CorrectedSummaryResponse:
            summary = str(data.get("corrected_summary") or "").strip()
            if len(summary) < 20:
                raise ValueError("corrected_summary is empty or too short.")
            raw_changes = data.get("changes_applied")
            changes = (
                [str(x).strip() for x in raw_changes if str(x).strip()]
                if isinstance(raw_changes, list)
                else []
            )
            return CorrectedSummaryResponse(
                audit_id=audit.audit_id,
                corrected_summary=summary,
                changes_applied=changes,
                contradictions_fixed=len(contradictions),
                unsupported_removed=len(unsupported),
                omissions_added=len(omissions),
                verified_claims_used=len(supported) + len(contradictions),
                mode="llm",
            )

        return await self._call_json_with_retry(_REWRITE_SYSTEM_PROMPT, user_prompt, _parse)

    async def detect_omissions(
        self,
        summary_text: str,
        document: ExtractedDocument,
        retriever: DocumentRetriever,
        max_omissions: int = 5,
        lens: str = "general",
    ) -> list[RawLLMOmission]:
        """Reverse-scan the PDF for material fees, risks, or limitations omitted from summary_text."""
        if self.mock_llm:
            return _mock_detect_omissions(
                summary_text=summary_text,
                document=document,
                retriever=retriever,
                max_omissions=max_omissions,
            )

        risk_context, risk_pages = retriever.format_risk_context(top_k=5)
        if not risk_context.strip():
            return []

        lens_note = _LENS_GUIDANCE.get((lens or "general").lower(), "")
        lens_block = f"{lens_note}\n\n" if lens_note else ""
        user_prompt = (
            f"Document Title: {document.title}\n"
            f"Pages Provided: {risk_pages}\n"
            f"Maximum omissions to return: {max_omissions}\n\n"
            f"{lens_block}"
            f"SUMMARY TO CHECK FOR SILENT OMISSIONS:\n{summary_text.strip()}\n\n"
            f"SOURCE PDF CONTEXT:\n{risk_context[:20_000]}"
        )

        def _parse(data: dict[str, Any]) -> list[RawLLMOmission]:
            raw_list = data.get("omissions")
            if raw_list is None:
                raise ValueError("JSON response must contain an 'omissions' array.")
            if not isinstance(raw_list, list):
                raise ValueError("'omissions' must be a JSON array.")

            parsed: list[RawLLMOmission] = []
            for idx, item in enumerate(raw_list[:max_omissions], start=1):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                detail = str(item.get("omitted_detail") or "").strip()
                quote = str(item.get("evidence_quote") or "").strip()
                if not title or not quote:
                    continue
                omission_id = str(item.get("id") or f"o{idx}").strip() or f"o{idx}"
                raw_page = item.get("page_number")
                page_num: Optional[int] = None
                if raw_page is not None and str(raw_page).strip() != "":
                    try:
                        page_num = int(raw_page)
                    except (TypeError, ValueError):
                        page_num = None
                key_val_raw = item.get("key_value")
                key_val = str(key_val_raw).strip() if key_val_raw is not None else None
                if key_val == "":
                    key_val = None
                why = str(item.get("why_it_matters") or "").strip()
                parsed.append(
                    RawLLMOmission(
                        id=omission_id,
                        title=title,
                        category=OmissionCategory.coerce(item.get("category")),
                        severity=OmissionSeverity.coerce(item.get("severity")),
                        omitted_detail=detail or title,
                        key_value=key_val,
                        page_number=page_num,
                        evidence_quote=quote,
                        why_it_matters=why or "Material clause omitted from the summary.",
                    )
                )
            return parsed

        return await self._call_json_with_retry(_OMISSIONS_SYSTEM_PROMPT, user_prompt, _parse)

    async def answer_document_question(
        self,
        question: str,
        document: ExtractedDocument,
        retriever: DocumentRetriever,
    ) -> tuple[str, bool, list[dict[str, Any]]]:
        """Answer a user question grounded strictly in the document with verbatim quotes."""
        if self.mock_llm:
            return _mock_answer_document_question(question, document, retriever)

        context_text, retrieved_pages = retriever.format_context_for_claim(question, top_k=4)
        user_prompt = (
            f"Document Title: {document.title}\n"
            f"Pages Provided: {retrieved_pages}\n\n"
            f"QUESTION:\n{question.strip()}\n\n"
            f"SOURCE DOCUMENT PAGES:\n{context_text[:20_000]}"
        )

        def _parse(data: dict[str, Any]) -> tuple[str, bool, list[dict[str, Any]]]:
            answer = str(data.get("answer") or "").strip()
            if not answer:
                raise ValueError("Missing 'answer' field in Q&A response.")
            found = bool(data.get("found_in_document", True))
            raw_cites = data.get("citations")
            citations: list[dict[str, Any]] = []
            if isinstance(raw_cites, list):
                for item in raw_cites[:4]:
                    if not isinstance(item, dict):
                        continue
                    quote = str(item.get("evidence_quote") or "").strip()
                    if not quote:
                        continue
                    raw_pg = item.get("page_number")
                    pg_num: Optional[int] = None
                    if raw_pg is not None and str(raw_pg).strip() != "":
                        try:
                            pg_num = int(raw_pg)
                        except (TypeError, ValueError):
                            pg_num = None
                    citations.append({"page_number": pg_num, "evidence_quote": quote})
            return answer, found, citations

        return await self._call_json_with_retry(_ASK_SYSTEM_PROMPT, user_prompt, _parse)

    async def compare_documents(
        self,
        doc_v1: ExtractedDocument,
        doc_v2: ExtractedDocument,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Compare Document v1 (Original) against Document v2 (Revised) and propose material diffs."""
        if self.mock_llm:
            return _mock_compare_documents(doc_v1, doc_v2)

        r1 = DocumentRetriever(doc_v1)
        r2 = DocumentRetriever(doc_v2)
        ctx1 = r1.get_full_context()[:14_000]
        ctx2 = r2.get_full_context()[:14_000]
        user_prompt = (
            f"DOCUMENT V1 TITLE: {doc_v1.title} ({doc_v1.page_count} page(s))\n"
            f"--- START DOCUMENT V1 ---\n{ctx1}\n--- END DOCUMENT V1 ---\n\n"
            f"DOCUMENT V2 TITLE: {doc_v2.title} ({doc_v2.page_count} page(s))\n"
            f"--- START DOCUMENT V2 ---\n{ctx2}\n--- END DOCUMENT V2 ---\n\n"
            "Identify up to 10 concrete, material changes from V1 to V2 with verbatim evidence quotes."
        )

        def _parse(data: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
            summary = str(data.get("summary") or "").strip()
            raw_changes = data.get("changes")
            if raw_changes is None or not isinstance(raw_changes, list):
                raise ValueError("'changes' must be a JSON array.")
            allowed_types = {"numeric_change", "added", "removed", "modified"}
            parsed: list[dict[str, Any]] = []
            for idx, item in enumerate(raw_changes[:12], start=1):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                ctype = str(item.get("change_type") or "modified").strip().lower()
                if ctype not in allowed_types:
                    ctype = "modified"
                sev = OmissionSeverity.coerce(item.get("severity"))
                def _opt_str(key: str) -> Optional[str]:
                    val = item.get(key)
                    if val is None:
                        return None
                    s = str(val).strip()
                    return s or None
                def _opt_int(key: str) -> Optional[int]:
                    val = item.get(key)
                    if val is None or str(val).strip() == "":
                        return None
                    try:
                        return int(val)
                    except (TypeError, ValueError):
                        return None
                parsed.append(
                    {
                        "id": str(item.get("id") or f"d{idx}").strip() or f"d{idx}",
                        "title": title,
                        "change_type": ctype,
                        "severity": sev,
                        "v1_value": _opt_str("v1_value"),
                        "v2_value": _opt_str("v2_value"),
                        "v1_page": _opt_int("v1_page"),
                        "v2_page": _opt_int("v2_page"),
                        "v1_quote": _opt_str("v1_quote"),
                        "v2_quote": _opt_str("v2_quote"),
                        "impact": _opt_str("impact") or title,
                    }
                )
            if not summary:
                summary = (
                    f"Found {len(parsed)} material change(s) between v1 and v2."
                    if parsed
                    else "No material differences were detected between the two versions."
                )
            return summary, parsed

        return await self._call_json_with_retry(_COMPARE_SYSTEM_PROMPT, user_prompt, _parse)

    async def route_agent_chat(
        self,
        *,
        message: str,
        has_active_audit: bool = False,
        document_title: Optional[str] = None,
        trust_score: Optional[int] = None,
        has_rewritten_summary: bool = False,
        recent_history: Sequence[AgentChatHistoryTurn] = (),
        web_url: str = "https://claimaudit-builder.me",
    ) -> AgentChatRouteResponse:
        """Turn natural-language ASI:One chat input into a tool route or direct AI reply."""
        if self.mock_llm:
            return _mock_route_agent_chat(
                message=message,
                has_active_audit=has_active_audit,
                document_title=document_title,
                trust_score=trust_score,
                has_rewritten_summary=has_rewritten_summary,
                web_url=web_url,
            )

        history_lines: list[str] = []
        for turn in list(recent_history)[-6:]:
            role_label = "User" if turn.role == "user" else "Assistant"
            history_lines.append(f"{role_label}: {turn.content.strip()[:600]}")
        history_block = "\n".join(history_lines) if history_lines else "(none)"

        session_block = (
            f"- has_active_audit: {has_active_audit}\n"
            f"- active_document_title: {document_title or 'none'}\n"
            f"- active_trust_score: {trust_score if trust_score is not None else 'none'}\n"
            f"- has_rewritten_summary: {has_rewritten_summary}\n"
            f"- web_ui_url: {web_url}"
        )
        user_prompt = (
            f"Session State:\n{session_block}\n\n"
            f"Recent Conversation:\n{history_block}\n\n"
            f"Latest User Message:\n{message.strip()[:12_000]}"
        )

        allowed_actions = {
            "reply",
            "search_audit",
            "audit_demo",
            "audit_url",
            "audit_text",
            "ask",
            "rewrite",
            "reaudit",
            "compare_demo",
            "compare_urls",
            "compare_text",
            "reset",
        }
        allowed_lenses = {"general", "legal", "financial", "research"}
        allowed_samples = {"earnings_q3", "clinical_ml", "student_lease"}

        def _opt(data: dict[str, Any], key: str) -> Optional[str]:
            val = data.get(key)
            if val is None:
                return None
            s = str(val).strip()
            return s or None

        def _parse(data: dict[str, Any]) -> AgentChatRouteResponse:
            action = str(data.get("action") or "reply").strip().lower()
            if action not in allowed_actions:
                action = "reply"
            if not has_active_audit and action in {"ask", "rewrite", "reaudit"}:
                action = "reply"

            lens = str(data.get("lens") or "general").strip().lower()
            if lens not in allowed_lenses:
                lens = "general"

            sample_id = _opt(data, "sample_id")
            if sample_id and sample_id not in allowed_samples:
                sample_id = "earnings_q3"

            reply_md = str(data.get("reply_markdown") or "").strip()
            if action == "reply" and not reply_md:
                reply_md = _mock_route_agent_chat(
                    message=message,
                    has_active_audit=has_active_audit,
                    document_title=document_title,
                    trust_score=trust_score,
                    has_rewritten_summary=has_rewritten_summary,
                    web_url=web_url,
                ).reply_markdown

            return AgentChatRouteResponse(
                action=action,  # type: ignore[arg-type]
                reply_markdown=reply_md,
                sample_id=sample_id,
                source_url=_opt(data, "source_url"),
                source_text=_opt(data, "source_text"),
                summary_text=_opt(data, "summary_text"),
                question=_opt(data, "question"),
                search_query=_opt(data, "search_query") or (message.strip() if action == "search_audit" else None),
                source_hint=_opt(data, "source_hint"),
                lens=lens,
                v1_url=_opt(data, "v1_url"),
                v2_url=_opt(data, "v2_url"),
                v1_text=_opt(data, "v1_text"),
                v2_text=_opt(data, "v2_text"),
                mode="live",
            )

        return await self._call_json_with_retry(_AGENT_CHAT_SYSTEM_PROMPT, user_prompt, _parse)

    async def plan_search_audit(self, query: str) -> SearchAuditPlan:
        """Convert a natural-language search+verify query into SEC/arXiv/Keenable parameters."""
        if self.mock_llm:
            return _mock_plan_search_audit(query)

        user_prompt = f"User Request:\n{query.strip()[:2000]}"
        allowed_hints = {"sec_edgar", "arxiv", "web", "auto"}
        allowed_lenses = {"general", "legal", "financial", "research"}

        def _parse(data: dict[str, Any]) -> SearchAuditPlan:
            hint = str(data.get("source_hint") or "auto").strip().lower()
            if hint not in allowed_hints:
                hint = "auto"
            lens = str(data.get("lens") or "general").strip().lower()
            if lens not in allowed_lenses:
                lens = "general"
            raw_forms = data.get("preferred_forms")
            forms = [str(f).strip().upper() for f in raw_forms if str(f).strip()] if isinstance(raw_forms, list) else []
            if not forms:
                forms = ["10-Q", "10-K", "20-F", "8-K"]
            claim_raw = data.get("claim_to_verify")
            claim = str(claim_raw).strip() if claim_raw is not None else None
            if claim == "":
                claim = None
            return SearchAuditPlan(
                source_hint=hint,  # type: ignore[arg-type]
                company_or_topic=str(data.get("company_or_topic") or "").strip(),
                preferred_forms=forms[:5],
                search_query=str(data.get("search_query") or query).strip()[:300],
                focus_query=str(data.get("focus_query") or query).strip()[:300],
                claim_to_verify=claim,
                lens=lens,
            )

        return await self._call_json_with_retry(_SEARCH_PLAN_SYSTEM_PROMPT, user_prompt, _parse)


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
        if "$4.2 billion" in s_low and "meridian" in s_low and ("28%" in s_low or "18%" in s_low):
            growth_pct = "28%" if "28%" in s_low else "18%"
            atomic_texts.append("Meridian Cloud Systems reported total Q3 2026 revenue of $4.2 billion.")
            atomic_texts.append(f"Q3 2026 revenue grew {growth_pct} year-over-year.")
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
        if "$4.2 billion" in c_low and "28%" not in c_low and "18%" not in c_low:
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
        if "18%" in c_low and (
            "revenue" in c_low or "growth" in c_low or "grew" in c_low or "yoy" in c_low
        ):
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="18% YoY",
                source_value="18% YoY",
                page_number=1,
                evidence_quote="Total Q3 revenue reached $4.2 billion, representing 18% year-over-year growth",
                explanation="Source confirms 18% year-over-year revenue growth on Page 1.",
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
        if "10-day" in c_low or bool(re.search(r"\$25(?![0-9])", c_low)):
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
        if "$75" in c_low and "$15" in c_low and "$225" in c_low:
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$75 + $15/day (max $225)",
                source_value="$75 + $15/day (max $225)",
                page_number=2,
                evidence_quote="Starting on the 4th day of the month, Tenant incurs an immediate $75 initial late fee plus an additional $15 per day for each subsequent day rent remains unpaid, up to a monthly late-fee cap of $225.",
                explanation="Late fee schedule ($75 initial + $15/day, capped at $225/mo) matches Section 5 on Page 2.",
            )
        if "$35" in c_low and ("nsf" in c_low or "returned" in c_low):
            return RawLLMVerification(
                id=claim.id,
                claim_text=claim.claim_text,
                claim_type=ClaimType.NUMERIC,
                verdict=Verdict.SUPPORTED,
                claimed_value="$35 NSF fee",
                source_value="$35 NSF fee",
                page_number=2,
                evidence_quote="Returned electronic payments carry an additional $35 NSF fee.",
                explanation="Returned electronic payment NSF fee matches Section 5 on Page 2.",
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


_RISK_CLAUSE_KEYWORDS: tuple[tuple[str, OmissionCategory, OmissionSeverity], ...] = (
    ("buyout", OmissionCategory.TERMINATION_LOCKIN, OmissionSeverity.HIGH),
    ("early termination", OmissionCategory.TERMINATION_LOCKIN, OmissionSeverity.HIGH),
    ("termination", OmissionCategory.TERMINATION_LOCKIN, OmissionSeverity.HIGH),
    ("penalty", OmissionCategory.FEE_PENALTY, OmissionSeverity.HIGH),
    ("non-refundable", OmissionCategory.FEE_PENALTY, OmissionSeverity.HIGH),
    ("nsf fee", OmissionCategory.FEE_PENALTY, OmissionSeverity.MEDIUM),
    ("late fee", OmissionCategory.FEE_PENALTY, OmissionSeverity.HIGH),
    ("surcharge", OmissionCategory.FEE_PENALTY, OmissionSeverity.MEDIUM),
    ("fine", OmissionCategory.FEE_PENALTY, OmissionSeverity.HIGH),
    ("forfeit", OmissionCategory.LEGAL_RESTRICTION, OmissionSeverity.HIGH),
    ("auto-renew", OmissionCategory.TERMINATION_LOCKIN, OmissionSeverity.HIGH),
    ("convertible", OmissionCategory.FINANCIAL_RISK, OmissionSeverity.HIGH),
    ("debt", OmissionCategory.FINANCIAL_RISK, OmissionSeverity.HIGH),
    ("headwind", OmissionCategory.FINANCIAL_RISK, OmissionSeverity.MEDIUM),
    ("liability", OmissionCategory.LEGAL_RESTRICTION, OmissionSeverity.HIGH),
    ("limitation", OmissionCategory.METHODOLOGY_LIMITATION, OmissionSeverity.MEDIUM),
    ("excluded", OmissionCategory.METHODOLOGY_LIMITATION, OmissionSeverity.MEDIUM),
    ("fee", OmissionCategory.FEE_PENALTY, OmissionSeverity.MEDIUM),
)


def _mock_detect_omissions(
    summary_text: str,
    document: ExtractedDocument,
    retriever: DocumentRetriever,
    max_omissions: int = 5,
) -> list[RawLLMOmission]:
    """Stub reverse omission detection in MOCK_LLM=true (still gated by real verifier.py!)."""
    doc_text = normalize_text(" ".join(p.combined_text for p in document.pages))
    proposals: list[RawLLMOmission] = []

    if "cedar grove" in doc_text:
        proposals = [
            RawLLMOmission(
                id="o1",
                title="Early Lease Termination Buyout ($2,700)",
                category=OmissionCategory.TERMINATION_LOCKIN,
                severity=OmissionSeverity.HIGH,
                omitted_detail=(
                    "Breaking the lease early requires 60 days advance written notice plus a "
                    "buyout fee equal to 2 months' rent ($2,700)."
                ),
                key_value="$2,700 buyout / 60 days notice",
                page_number=2,
                evidence_quote="Early Lease Termination Buyout equal to 2 months' rent ($2,700) 60 days advance written notice",
                why_it_matters="The summary omits the steep $2,700 early-exit penalty in the fee schedule.",
            ),
            RawLLMOmission(
                id="o2",
                title="Returned Payment NSF Fee ($35)",
                category=OmissionCategory.FEE_PENALTY,
                severity=OmissionSeverity.MEDIUM,
                omitted_detail=(
                    "Returned electronic rent payments trigger an additional $35 NSF fee on top "
                    "of late charges."
                ),
                key_value="$35 NSF fee",
                # Deliberately cite page 1 so real verifier.py re-anchors to page 2
                page_number=1,
                evidence_quote="Returned electronic payments carry an additional $35 NSF fee.",
                why_it_matters="Undisclosed bounced-payment penalty hidden in Section 5.",
            ),
            RawLLMOmission(
                id="o3",
                title="Pet Deposit & Monthly Pet Rent ($300 + $35/mo)",
                category=OmissionCategory.FEE_PENALTY,
                severity=OmissionSeverity.MEDIUM,
                omitted_detail=(
                    "Pets require prior written approval, a $300 non-refundable fee, and $35/month "
                    "recurring pet rent."
                ),
                key_value="$300 non-refundable + $35/month",
                page_number=2,
                evidence_quote="Pet Authorization $35/month pet rent + $300 non-refundable fee Written approval prior to move-in",
                why_it_matters="Significant non-refundable deposit and recurring monthly cost omitted from summary.",
            ),
        ]
        return proposals[:max_omissions]

    if "meridian cloud systems" in doc_text:
        proposals = [
            RawLLMOmission(
                id="o1",
                title="Long-Term Convertible Debt ($1.1 Billion)",
                category=OmissionCategory.FINANCIAL_RISK,
                severity=OmissionSeverity.HIGH,
                omitted_detail=(
                    "While highlighting $5.4B in cash, the summary omits $1.1 billion in long-term "
                    "convertible senior notes maturing in 2029."
                ),
                key_value="$1.1 billion debt (maturing 2029)",
                page_number=3,
                evidence_quote="and $1.1 billion in long-term convertible senior notes maturing in 2029",
                why_it_matters="Presenting gross cash without $1.1B of convertible debt overstates net balance-sheet strength.",
            ),
            RawLLMOmission(
                id="o2",
                title="Lower GAAP Gross Margin (61.5%)",
                category=OmissionCategory.FINANCIAL_RISK,
                severity=OmissionSeverity.MEDIUM,
                omitted_detail=(
                    "GAAP gross margin was 61.5% after stock-based compensation and amortization, "
                    "lower than the Non-GAAP figure."
                ),
                key_value="61.5% GAAP gross margin",
                page_number=2,
                evidence_quote="GAAP gross margin was 61.5% after accounting for stock-based compensation and amortization.",
                why_it_matters="Omitting GAAP profitability masks stock-based compensation dilution.",
            ),
            RawLLMOmission(
                id="o3",
                title="FX Volatility Headwind (1% to 2%)",
                category=OmissionCategory.FINANCIAL_RISK,
                severity=OmissionSeverity.MEDIUM,
                omitted_detail=(
                    "Risk factors warn EUR and JPY foreign exchange volatility may create a 1% to 2% "
                    "headwind to international revenue growth."
                ),
                key_value="1% to 2% FX headwind",
                page_number=3,
                evidence_quote="Foreign exchange volatility in EUR and JPY may create a 1% to 2% headwind to reported international revenue growth in upcoming quarters.",
                why_it_matters="Material international revenue risk omitted from the executive summary.",
            ),
        ]
        return proposals[:max_omissions]

    if "cardiopulse-net" in doc_text:
        proposals = [
            RawLLMOmission(
                id="o1",
                title="Modest Positive Predictive Value (56.5%, NS)",
                category=OmissionCategory.METHODOLOGY_LIMITATION,
                severity=OmissionSeverity.HIGH,
                omitted_detail=(
                    "Positive Predictive Value was 56.5% vs. 49.4% for standard triage, which was "
                    "not statistically significant (p = 0.087)."
                ),
                key_value="56.5% PPV (p = 0.087, NS)",
                page_number=2,
                evidence_quote="Positive Predictive Value (PPV) 56.5% 49.4% p = 0.087 (NS)",
                why_it_matters="High false-positive rate (~43.5%) is clinically material for triage workload.",
            ),
            RawLLMOmission(
                id="o2",
                title="Generalizability Limit (Rural ERs & Consumer Wearables)",
                category=OmissionCategory.METHODOLOGY_LIMITATION,
                severity=OmissionSeverity.HIGH,
                omitted_detail=(
                    "Authors explicitly note the modest cohort limits generalizability to rural "
                    "emergency departments and wearable single-lead consumer sensors."
                ),
                key_value="Not validated for rural ERs or wearables",
                page_number=3,
                evidence_quote="limits generalizability to rural emergency departments and wearable single-lead consumer sensors.",
                why_it_matters="Key clinical deployment boundary left out of the abstract summary.",
            ),
            RawLLMOmission(
                id="o3",
                title="Non-Significant Specificity Gain (p = 0.312)",
                category=OmissionCategory.METHODOLOGY_LIMITATION,
                severity=OmissionSeverity.MEDIUM,
                omitted_detail=(
                    "Specificity difference (84.1% vs. 81.9%) was not statistically significant "
                    "(p = 0.312)."
                ),
                key_value="84.1% vs. 81.9% (p = 0.312, NS)",
                page_number=2,
                evidence_quote="Specificity at Operating Point 84.1% 81.9% p = 0.312 (NS)",
                why_it_matters="Selectively reporting significant metrics while omitting null endpoints skews efficacy.",
            ),
        ]
        return proposals[:max_omissions]

    # Generic fallback for arbitrary uploaded PDFs under MOCK_LLM=true
    _, risk_page_nums = retriever.format_risk_context(top_k=5)
    page_lookup = {p.page_number: p for p in document.pages}
    summary_norm = normalize_text(summary_text)
    summary_nums = extract_parsed_numbers(summary_text)

    found_idx = 0
    for pnum in risk_page_nums:
        page = page_lookup.get(pnum)
        if page is None:
            continue
        candidates = _split_into_sentences(page.text)
        for tbl in page.tables:
            for row in tbl.rows:
                row_line = " ".join(c for c in row if c)
                if len(row_line) >= 12:
                    candidates.append(row_line)

        for sent in candidates:
            if len(sent) < 20 or len(sent) > 280:
                continue
            sent_low = sent.lower()
            matched_rule = next(
                (rule for rule in _RISK_CLAUSE_KEYWORDS if rule[0] in sent_low),
                None,
            )
            if matched_rule is None:
                continue
            kw, cat, sev = matched_rule
            sent_nums = extract_parsed_numbers(sent)
            # Prefer clauses containing concrete numeric terms not already in summary
            if not sent_nums and sev != OmissionSeverity.HIGH:
                continue
            if sent_nums and all(
                any(_numbers_numerically_match(sn, snum) for snum in summary_nums)
                for sn in sent_nums
            ):
                continue
            if kw in summary_norm and not sent_nums:
                continue

            found_idx += 1
            key_val = " / ".join(n.raw for n in sent_nums[:3]) if sent_nums else None
            title_label = kw.title()
            title = f"Omitted {title_label} Clause ({key_val})" if key_val else f"Omitted {title_label} Clause"
            proposals.append(
                RawLLMOmission(
                    id=f"o{found_idx}",
                    title=title,
                    category=cat,
                    severity=sev,
                    omitted_detail=sent,
                    key_value=key_val,
                    page_number=pnum,
                    evidence_quote=sent,
                    why_it_matters=f"Source PDF includes a {kw} provision not mentioned in the summary.",
                )
            )
            if len(proposals) >= max_omissions:
                return proposals

    return proposals


def _ensure_period(text: str) -> str:
    s = text.strip()
    if not s:
        return ""
    return s if s[-1] in ".!?" else f"{s}."


def _deterministic_corrected_summary(audit: AuditResponse) -> CorrectedSummaryResponse:
    """Build a crisp, strictly verified summary directly from audited claims and omissions."""
    sentences: list[str] = []
    changes: list[str] = []

    contradictions_fixed = 0
    unsupported_removed = 0
    verified_claims_used = 0

    for claim in audit.claims:
        if claim.verdict == Verdict.SUPPORTED:
            sentences.append(_ensure_period(claim.claim_text))
            verified_claims_used += 1
        elif claim.verdict in (Verdict.CONTRADICTED, Verdict.PARTIAL):
            contradictions_fixed += 1
            verified_claims_used += 1
            page_tag = f" (p.{claim.page_number})" if claim.page_number else ""
            if claim.evidence_quote and 15 <= len(claim.evidence_quote.strip()) <= 240:
                quote_clean = re.sub(r"\s+", " ", claim.evidence_quote).strip()
                # Use verbatim positive source evidence so rewritten prose never echoes old wrong numbers
                sentences.append(_ensure_period(quote_clean))
            else:
                base = claim.explanation.split(" (Citation re-anchored")[0].strip()
                sentences.append(_ensure_period(base))
            if claim.claimed_value and claim.source_value:
                changes.append(
                    f"Corrected {claim.claimed_value} -> {claim.source_value}{page_tag}"
                )
            else:
                changes.append(f"Corrected contradicted claim {claim.id.upper()}{page_tag}")
        elif claim.verdict == Verdict.UNSUPPORTED:
            unsupported_removed += 1
            preview = claim.claim_text[:72].rstrip(".") + ("…" if len(claim.claim_text) > 72 else "")
            changes.append(f"Removed unsupported claim: \"{preview}\"")
        elif claim.verdict == Verdict.NEEDS_REVIEW:
            preview = claim.claim_text[:72].rstrip(".") + ("…" if len(claim.claim_text) > 72 else "")
            changes.append(f"Omitted pending citation review: \"{preview}\"")

    omissions_added = 0
    for omission in audit.omissions:
        omissions_added += 1
        sentences.append(_ensure_period(omission.omitted_detail))
        changes.append(
            f"Added omitted {omission.severity.value.lower()}-risk clause: {omission.title} (p.{omission.page_number})"
        )

    if not sentences:
        corrected = (
            f"No verifiable claims from the submitted summary could be confirmed in '{audit.document_title}'."
        )
    else:
        corrected = " ".join(sentences)

    return CorrectedSummaryResponse(
        audit_id=audit.audit_id,
        corrected_summary=corrected,
        changes_applied=changes,
        contradictions_fixed=contradictions_fixed,
        unsupported_removed=unsupported_removed,
        omissions_added=omissions_added,
        verified_claims_used=verified_claims_used,
        mode="deterministic",
    )


def _mock_answer_document_question(
    question: str,
    document: ExtractedDocument,
    retriever: DocumentRetriever,
) -> tuple[str, bool, list[dict[str, Any]]]:
    """Deterministic BM25/overlap grounded Q&A for MOCK_LLM mode and zero-cost demos."""
    q_low = question.lower().strip()
    stopwords = {
        "the", "and", "for", "with", "that", "this", "from", "were", "have", "been",
        "what", "when", "where", "which", "who", "how", "much", "many", "does", "are",
        "there", "about", "into", "can", "will", "should", "any", "cost", "tell",
    }
    # Light Chinese->English keyword bridges so bilingual demo questions work offline too
    zh_hints: dict[str, list[str]] = {
        "宠物": ["pet", "animal"],
        "养狗": ["pet"],
        "养猫": ["pet"],
        "退租": ["termination", "buyout", "early"],
        "违约": ["buyout", "penalty", "termination"],
        "押金": ["deposit", "security"],
        "房租": ["rent", "monthly"],
        "租金": ["rent", "monthly"],
        "停车": ["parking"],
        "滞纳金": ["late", "fee", "grace"],
        "逾期": ["late", "grace", "penalty"],
        "转租": ["sublet", "subletting", "assignment"],
        "水电": ["utilities", "electricity", "water"],
        "营收": ["revenue"],
        "收入": ["revenue"],
        "毛利": ["margin", "gross"],
        "现金": ["cash"],
        "债务": ["debt", "convertible", "notes"],
        "样本": ["patients", "cohort"],
    }
    q_words = {
        w for w in re.findall(r"[a-z0-9]{2,}", q_low)
        if w not in stopwords
    }
    for zh, en_list in zh_hints.items():
        if zh in question:
            q_words.update(en_list)

    if not q_words:
        return (
            "Please ask a specific question mentioning a term, metric, fee, or clause in this document.",
            False,
            [],
        )

    scored: list[tuple[float, int, str]] = []
    candidate_pages = retriever.retrieve_pages_for_claim(" ".join(q_words), top_k=5)
    for page in candidate_pages:
        snippets: list[str] = list(_split_into_sentences(page.text))
        for tbl in page.tables:
            for row in tbl.rows:
                row_line = " ".join(c.strip() for c in row if c and c.strip())
                if len(row_line) >= 12:
                    snippets.append(row_line)
        for snip in snippets:
            snip_clean = re.sub(r"\s+", " ", snip).strip()
            if len(snip_clean) < 12 or len(snip_clean) > 360:
                continue
            s_words = set(re.findall(r"[a-z0-9]{2,}", snip_clean.lower()))
            hits = q_words & s_words
            if not hits:
                # Partial prefix match for stems like sublet/subletting, pet/pets, terminate/termination
                hits = {
                    qw for qw in q_words
                    if len(qw) >= 3 and any(sw.startswith(qw[:4]) for sw in s_words)
                }
            if not hits:
                continue
            score = len(hits) / max(len(q_words), 1)
            if extract_parsed_numbers(snip_clean):
                score += 0.15
            scored.append((score, page.page_number, snip_clean))

    scored.sort(key=lambda item: (-item[0], item[1]))
    picked: list[tuple[int, str]] = []
    seen_norm: set[str] = set()
    for score, pnum, snip in scored:
        if score < 0.25 and picked:
            break
        if score < 0.20:
            continue
        norm = normalize_text(snip)[:60]
        if norm in seen_norm:
            continue
        seen_norm.add(norm)
        picked.append((pnum, snip))
        if len(picked) >= 2:
            break

    if not picked:
        return (
            f"The uploaded document '{document.title}' does not appear to contain a direct answer to that question.",
            False,
            [],
        )

    if len(picked) == 1:
        p1, s1 = picked[0]
        answer = f"According to Page {p1}: {_ensure_period(s1)}"
    else:
        p1, s1 = picked[0]
        p2, s2 = picked[1]
        answer = f"On Page {p1}, the document states: {_ensure_period(s1)} Related detail (Page {p2}): {_ensure_period(s2)}"

    citations = [
        {"page_number": pnum, "evidence_quote": snip}
        for pnum, snip in picked
    ]
    return answer, True, citations


def _mock_compare_documents(
    doc_v1: ExtractedDocument,
    doc_v2: ExtractedDocument,
) -> tuple[str, list[dict[str, Any]]]:
    """Deterministic document diff for MOCK_LLM mode and the 1-click Lease v1 -> v2 Renewal demo."""
    t1 = normalize_text(" ".join(p.combined_text for p in doc_v1.pages))
    t2 = normalize_text(" ".join(p.combined_text for p in doc_v2.pages))

    if "cedar grove" in t1 and "cedar grove" in t2 and "$1,485" in t2:
        changes: list[dict[str, Any]] = [
            {
                "id": "d1",
                "title": "Monthly Base Rent & Mandatory Amenity Fee Hike",
                "change_type": "numeric_change",
                "severity": OmissionSeverity.HIGH,
                "v1_value": "$1,350/mo (no amenity fee)",
                "v2_value": "$1,485/mo + $45 amenity fee (+$180/mo)",
                "v1_page": 1,
                "v2_page": 1,
                "v1_quote": "Base monthly rent is $1,350, due in full on the 1st day of each calendar month",
                "v2_quote": "Monthly base rent increases to $1,485 due on the 1st of each month (plus a mandatory $45 monthly amenity fee).",
                "impact": "Effective monthly housing cost increases by $180/month (+13.3%, or +$2,160/year).",
            },
            {
                "id": "d2",
                "title": "Early Termination Buyout Increased to 3 Months",
                "change_type": "numeric_change",
                "severity": OmissionSeverity.HIGH,
                "v1_value": "2 months' rent ($2,700)",
                "v2_value": "3 months' rent ($4,455)",
                "v1_page": 2,
                "v2_page": 1,
                "v1_quote": "Buyout equal to 2 months' rent ($2,700)",
                "v2_quote": "Buyout equal to 3 months' rent ($4,455)",
                "impact": "Breaking the renewal lease early costs $1,755 more than the 2026 lease (+65%).",
            },
            {
                "id": "d3",
                "title": "New 12-Month Auto-Renewal Clause (90-Day Opt-Out)",
                "change_type": "added",
                "severity": OmissionSeverity.HIGH,
                "v1_value": "Fixed 12-month term (no auto-renewal)",
                "v2_value": "Auto-renews 12 mo unless 90-day notice",
                "v1_page": 1,
                "v2_page": 1,
                "v1_quote": "ends on August 14, 2027 at 11:00 AM (12 months total).",
                "v2_quote": "This lease automatically renews for an additional 12-month term at prevailing market rent unless Tenant delivers written non-renewal notice at least 90 days before expiration.",
                "impact": "Missing the 90-day opt-out deadline silently locks you into another full year at market rent.",
            },
            {
                "id": "d4",
                "title": "Mandatory Binding Arbitration & Class-Action Waiver",
                "change_type": "added",
                "severity": OmissionSeverity.HIGH,
                "v1_value": "Not present in v1",
                "v2_value": "Binding individual arbitration",
                "v1_page": None,
                "v2_page": 1,
                "v1_quote": None,
                "v2_quote": "All disputes arising under this agreement shall be resolved exclusively by binding individual arbitration, waiving jury trial and class-action rights.",
                "impact": "Waives tenant rights to jury trial and class-action claims.",
            },
            {
                "id": "d5",
                "title": "Late Rent Fee Increased & Grace Period Shortened",
                "change_type": "numeric_change",
                "severity": OmissionSeverity.HIGH,
                "v1_value": "$75 + $15/day (3-day grace, $225 cap)",
                "v2_value": "$100 + $25/day (2-day grace, $350 cap)",
                "v1_page": 2,
                "v2_page": 1,
                "v1_quote": "$75 initial fee + $15/day thereafter (max $225/mo)",
                "v2_quote": "$100 initial fee + $25/day thereafter (max $350/mo)",
                "impact": "Grace period shrinks from 3 days to 2 days while the monthly penalty cap rises by $125.",
            },
            {
                "id": "d6",
                "title": "Water & Trash No Longer Included in Rent",
                "change_type": "removed",
                "severity": OmissionSeverity.HIGH,
                "v1_value": "Water, sewer & trash included",
                "v2_value": "Water & trash billed to Tenant",
                "v1_page": 1,
                "v2_page": 1,
                "v1_quote": "Municipal water, sewer, and weekly trash collection are included in the monthly rent.",
                "v2_quote": "Electricity, water, trash, and internet are billed separately to Tenant.",
                "impact": "Shifts recurring utility bills from landlord to tenant.",
            },
            {
                "id": "d7",
                "title": "Security Deposit & Refund Window Expanded",
                "change_type": "numeric_change",
                "severity": OmissionSeverity.MEDIUM,
                "v1_value": "$1,350 returned in 30 days",
                "v2_value": "$1,600 returned in 45 days",
                "v1_page": 1,
                "v2_page": 1,
                "v1_quote": "security deposit of $1,350, which Landlord shall return within 30 days",
                "v2_quote": "security deposit increases to $1,600 and is returned within 45 days after move-out.",
                "impact": "Requires $250 more upfront and gives Landlord 15 extra days to return your deposit.",
            },
            {
                "id": "d8",
                "title": "Subletting Fee & Notice Window Tightened",
                "change_type": "numeric_change",
                "severity": OmissionSeverity.MEDIUM,
                "v1_value": "$250 fee · 60 days notice",
                "v2_value": "$400 fee · 90 days notice",
                "v1_page": 2,
                "v2_page": 1,
                "v1_quote": "$250 administrative transfer fee + approval",
                "v2_quote": "$400 administrative transfer fee + approval",
                "impact": "Subletting costs $150 more and requires 30 extra days of advance notice.",
            },
            {
                "id": "d9",
                "title": "Monthly Parking Permit Fee Raised",
                "change_type": "numeric_change",
                "severity": OmissionSeverity.MEDIUM,
                "v1_value": "$95/month",
                "v2_value": "$125/month (+$30/mo)",
                "v1_page": 1,
                "v2_page": 1,
                "v1_quote": "leased separately at $95 per month",
                "v2_quote": "leased separately at $125 per month",
                "impact": "Adds $360/year for residents keeping a vehicle on site.",
            },
        ]
        summary = (
            "The 2027 renewal adds +$180/mo in mandatory rent/amenity fees, shifts water & trash to Tenant, "
            "raises the early-termination buyout from $2,700 to $4,455, and introduces both a 12-month auto-renewal "
            "clause (90-day opt-out) and mandatory binding arbitration."
        )
        return summary, changes

    # Generic deterministic comparison for arbitrary uploaded PDF pairs in mock mode
    sents_v1: list[tuple[int, str, str]] = []
    for p in doc_v1.pages:
        for s in _split_into_sentences(p.text):
            if len(s) >= 18:
                sents_v1.append((p.page_number, s, normalize_text(s)))
    sents_v2: list[tuple[int, str, str]] = []
    for p in doc_v2.pages:
        for s in _split_into_sentences(p.text):
            if len(s) >= 18:
                sents_v2.append((p.page_number, s, normalize_text(s)))

    norm_set_v1 = {n for _, _, n in sents_v1}
    norm_set_v2 = {n for _, _, n in sents_v2}
    generic_changes: list[dict[str, Any]] = []
    matched_v1: set[int] = set()
    idx_counter = 0

    for p2, s2, n2 in sents_v2:
        if n2 in norm_set_v1:
            continue
        w2 = set(re.findall(r"[a-z]{3,}", n2))
        best_i = -1
        best_ov = 0.0
        for i1, (_, _, n1) in enumerate(sents_v1):
            if i1 in matched_v1 or n1 in norm_set_v2:
                continue
            w1 = set(re.findall(r"[a-z]{3,}", n1))
            if not w1 or not w2:
                continue
            ov = len(w1 & w2) / max(len(w1 | w2), 1)
            if ov > best_ov:
                best_ov = ov
                best_i = i1
        idx_counter += 1
        if best_i >= 0 and best_ov >= 0.35:
            matched_v1.add(best_i)
            p1, s1, _ = sents_v1[best_i]
            n1_vals = extract_parsed_numbers(s1)
            n2_vals = extract_parsed_numbers(s2)
            is_num = bool(n1_vals or n2_vals) and (
                [x.raw for x in n1_vals] != [x.raw for x in n2_vals]
            )
            generic_changes.append(
                {
                    "id": f"d{idx_counter}",
                    "title": f"{'Numeric Update' if is_num else 'Revised Clause'} (p.{p1} -> p.{p2})",
                    "change_type": "numeric_change" if is_num else "modified",
                    "severity": OmissionSeverity.HIGH if is_num else OmissionSeverity.MEDIUM,
                    "v1_value": " / ".join(x.raw for x in n1_vals[:3]) if n1_vals else None,
                    "v2_value": " / ".join(x.raw for x in n2_vals[:3]) if n2_vals else None,
                    "v1_page": p1,
                    "v2_page": p2,
                    "v1_quote": s1[:240],
                    "v2_quote": s2[:240],
                    "impact": "Updated clause wording or quantitative term compared to v1.",
                }
            )
        else:
            n2_vals = extract_parsed_numbers(s2)
            generic_changes.append(
                {
                    "id": f"d{idx_counter}",
                    "title": f"Added Provision on Page {p2}",
                    "change_type": "added",
                    "severity": OmissionSeverity.HIGH if any(k in n2 for k in ("fee", "penalty", "arbitration", "auto-renew", "buyout")) else OmissionSeverity.MEDIUM,
                    "v1_value": None,
                    "v2_value": " / ".join(x.raw for x in n2_vals[:3]) if n2_vals else "New clause",
                    "v1_page": None,
                    "v2_page": p2,
                    "v1_quote": None,
                    "v2_quote": s2[:240],
                    "impact": "New clause present in v2 that does not appear verbatim in v1.",
                }
            )
        if len(generic_changes) >= 8:
            break

    if len(generic_changes) < 10:
        for i1, (p1, s1, n1) in enumerate(sents_v1):
            if i1 in matched_v1 or n1 in norm_set_v2:
                continue
            idx_counter += 1
            n1_vals = extract_parsed_numbers(s1)
            generic_changes.append(
                {
                    "id": f"d{idx_counter}",
                    "title": f"Removed Provision from Page {p1}",
                    "change_type": "removed",
                    "severity": OmissionSeverity.MEDIUM,
                    "v1_value": " / ".join(x.raw for x in n1_vals[:3]) if n1_vals else "Removed clause",
                    "v2_value": None,
                    "v1_page": p1,
                    "v2_page": None,
                    "v1_quote": s1[:240],
                    "v2_quote": None,
                    "impact": "Clause found in v1 is no longer present in v2.",
                }
            )
            if len(generic_changes) >= 10:
                break

    summary = (
        f"Detected {len(generic_changes)} change(s) between '{doc_v1.title}' (v1) and '{doc_v2.title}' (v2)."
        if generic_changes
        else f"No differences found between '{doc_v1.title}' and '{doc_v2.title}'."
    )
    return summary, generic_changes


def _mock_plan_search_audit(query: str) -> SearchAuditPlan:
    """Deterministic query planner for MOCK_LLM search-and-verify tests & fallback."""
    cleaned = (query or "").strip()
    low = cleaned.lower()

    company_map = {
        "微软": ("Microsoft", "MSFT"),
        "microsoft": ("Microsoft", "MSFT"),
        "miscrosoft": ("Microsoft", "MSFT"),
        "msft": ("Microsoft", "MSFT"),
        "苹果": ("Apple", "AAPL"),
        "apple": ("Apple", "AAPL"),
        "aapl": ("Apple", "AAPL"),
        "英伟达": ("Nvidia", "NVDA"),
        "nvidia": ("Nvidia", "NVDA"),
        "nvda": ("Nvidia", "NVDA"),
        "特斯拉": ("Tesla", "TSLA"),
        "tesla": ("Tesla", "TSLA"),
        "tsla": ("Tesla", "TSLA"),
        "亚马逊": ("Amazon", "AMZN"),
        "amazon": ("Amazon", "AMZN"),
        "amzn": ("Amazon", "AMZN"),
        "谷歌": ("Alphabet", "GOOGL"),
        "alphabet": ("Alphabet", "GOOGL"),
        "google": ("Alphabet", "GOOGL"),
        "meta": ("Meta", "META"),
    }
    matched_company = ""
    for alias, (cname, _ticker) in company_map.items():
        if alias in low:
            matched_company = cname
            break

    is_earnings = bool(matched_company) or any(
        k in low for k in ("财报", "年报", "季报", "earnings", "10-q", "10-k", "8-k", "sec")
    )
    is_paper = any(k in low for k in ("arxiv", "paper", "study", "bleu", "论文", "研究", "学术"))

    nums = extract_parsed_numbers(cleaned)
    claim: Optional[str] = None
    if nums or any(
        k in low
        for k in ("是真的吗", "对吗", "真的", "新闻说", "据说", "reportedly", "claimed", "grew", "is it true")
    ):
        claim = cleaned
        if matched_company == "Microsoft" and any(k in cleaned for k in ("云业务", "微软")):
            pct_str = nums[0].raw if nums else "35%"
            claim = f"Microsoft Intelligent Cloud / Azure revenue grew {pct_str}."
        elif matched_company and any("\u4e00" <= ch <= "\u9fff" for ch in cleaned) and nums:
            claim = f"{matched_company} reported {nums[0].raw} in the latest filing."

    forms = ["10-K", "10-Q", "20-F"] if any(k in low for k in ("10-k", "annual", "年报")) else ["10-Q", "10-K", "20-F", "8-K"]
    if is_earnings:
        focus = f"{matched_company} revenue cloud growth gross margin {' '.join(n.raw for n in nums)}".strip()
        return SearchAuditPlan(
            source_hint="sec_edgar",
            company_or_topic=matched_company or cleaned[:80],
            preferred_forms=forms,
            search_query=f"{matched_company} SEC 10-Q 10-K revenue growth".strip(),
            focus_query=focus,
            claim_to_verify=claim,
            lens="financial",
        )
    if is_paper:
        return SearchAuditPlan(
            source_hint="arxiv",
            company_or_topic=cleaned[:120],
            search_query=cleaned[:180],
            focus_query=cleaned[:180],
            claim_to_verify=claim,
            lens="research",
        )
    return SearchAuditPlan(
        source_hint="web",
        company_or_topic=cleaned[:120],
        search_query=cleaned[:200],
        focus_query=cleaned[:200],
        claim_to_verify=claim,
        lens="general",
    )


def _mock_route_agent_chat(
    *,
    message: str,
    has_active_audit: bool = False,
    document_title: Optional[str] = None,
    trust_score: Optional[int] = None,
    has_rewritten_summary: bool = False,
    web_url: str = "https://claimaudit-builder.me",
) -> AgentChatRouteResponse:
    """Deterministic conversational fallback & intent router for MOCK_LLM mode."""
    cleaned = (message or "").strip()
    lower = cleaned.lower()
    has_zh = bool(re.search(r"[\u4e00-\u9fff]", cleaned))

    if has_active_audit:
        if any(tok in lower for tok in ("rewrite", "fix", "correct", "重写", "修正", "改成对", "改对")):
            return AgentChatRouteResponse(action="rewrite", mode="deterministic")
        if any(tok in lower for tok in ("reaudit", "re-audit", "reverify", "重审", "重新核验", "再核")):
            return AgentChatRouteResponse(action="reaudit", mode="deterministic")
        if lower in {"reset", "clear", "new", "清掉", "清空", "重新开始"}:
            return AgentChatRouteResponse(action="reset", mode="deterministic")
        if len(cleaned) >= 3 and not any(
            g in lower for g in ("hi", "hello", "hey", "thanks", "thank you", "你好", "谢谢", "在吗")
        ):
            return AgentChatRouteResponse(
                action="ask",
                question=cleaned,
                mode="deterministic",
            )

    if any(tok in lower for tok in ("compare", "diff", "v1", "v2", "对比两版", "合同对比")):
        return AgentChatRouteResponse(action="compare_demo", mode="deterministic")

    if any(tok in lower for tok in ("demo", "sample", "example", "样例", "示例", "演示", "试一下")):
        if any(k in lower for k in ("lease", "rent", "contract", "租约", "租房", "合同")):
            sid = "student_lease"
            lens = "legal"
        elif any(k in lower for k in ("clinical", "medical", "study", "paper", "论文", "临床", "医学")):
            sid = "clinical_ml"
            lens = "research"
        else:
            sid = "earnings_q3"
            lens = "financial"
        return AgentChatRouteResponse(
            action="audit_demo",
            sample_id=sid,
            lens=lens,
            mode="deterministic",
        )

    urls = re.findall(r"https?://[^\s<>\"'\)\]]+", cleaned, flags=re.IGNORECASE)
    if urls:
        first_url = urls[0].rstrip(".,;)")
        rem = cleaned.replace(urls[0], " ", 1).strip()
        return AgentChatRouteResponse(
            action="audit_url",
            source_url=first_url,
            summary_text=rem if len(rem) >= 12 else None,
            mode="deterministic",
        )

    search_plan = _mock_plan_search_audit(cleaned)
    explicit_search_verb = any(
        k in lower
        for k in (
            "查下",
            "查一下",
            "搜下",
            "搜一下",
            "搜索",
            "帮我查",
            "look up",
            "search",
            "find",
            "latest filing",
            "latest earnings",
            "10-q",
            "10-k",
            "微软",
            "英伟达",
            "苹果",
            "特斯拉",
            "nvidia",
            "microsoft",
            "apple",
            "tesla",
        )
    )
    if (search_plan.source_hint in {"sec_edgar", "arxiv"} or explicit_search_verb) and not any(
        k in cleaned for k in ("你能帮我核验什么", "你能做什么", "what can you")
    ):
        return AgentChatRouteResponse(
            action="search_audit",
            search_query=cleaned,
            source_hint=search_plan.source_hint,
            summary_text=search_plan.claim_to_verify,
            lens=search_plan.lens,
            mode="deterministic",
        )

    if has_zh:
        if has_active_audit:
            reply = (
                f"你好！当前正在审核《{document_title or '已加载文档'}》（可信指数 `{trust_score if trust_score is not None else '-'}/100`）。\n\n"
                "你可以直接用自然语言问我任何关于这份文件的问题（例如“滞纳金是多少？”），或者让我“帮我改成正确摘要”、“重新核验”，"
                "也可以直接贴入新的文档链接/原文对比。\n"
                + ("（我刚已生成过一版修正摘要，需要的话说“重审”即可检验分数变化。）" if has_rewritten_summary else "")
            ).strip()
        elif any(k in cleaned for k in ("怎么", "如何", "什么", "能做", "干嘛", "功能", "介绍")):
            reply = (
                "你好！我是 **ClaimAudit AI 核验助手**，专门对照原始文档逐条抓出 AI 摘要或报告里的错误数字、虚构引文和遗漏条款：\n\n"
                "- **贴公开链接**：直接发 `arXiv`、`SEC` 财报或公开 PDF/网页链接（可附带要核对的摘要）。\n"
                "- **贴文本对比**：发一段 `原文：` 和你要检查的 `摘要：`，我会在 Python 引擎里逐句锚定并比对数值。\n"
                "- **直接试效果**：跟我说“跑个财报示例”、“试试租约合同”或“对比两版合同”，立即给你看真实抓取结果与 Trust Score。\n\n"
                f"也可以打开网页端上传 PDF / Word / 拍照 OCR：{web_url}"
            )
        elif any(k in cleaned for k in ("28%", "18%", "错", "对吗", "核对", "检查", "验证")):
            reply = (
                "我可以帮你把每一条数字和陈述对照原始文件核验清楚，不过还需要**原始文档**或**公开链接**作为依据：\n\n"
                "- 直接发一篇公开链接（例如 arXiv、SEC 财报或 PDF），或粘贴原文与摘要；\n"
                "- 如果你想先看经典案例（比如 `28%` vs 原文 `18%`），直接回复 **“体验财报示例”** 或 `demo earnings` 就行。"
            )
        else:
            reply = (
                "你好，我在！我是 **ClaimAudit**（事实核验与反幻觉 AI Agent）。\n\n"
                "把你想核对的**公开链接**（arXiv / SEC / PDF）或**原文与摘要**直接发给我就行；"
                "或者说 **“跑个财报示例”** / **“试试租房合同示例”**，我马上带你体验一边抓错、一边回溯原文页码的完整流程。"
            )
        return AgentChatRouteResponse(
            action="reply",
            reply_markdown=reply,
            mode="deterministic",
        )

    if has_active_audit:
        reply = (
            f"Hi! You currently have **{document_title or 'an active document'}** open "
            f"(Trust Score `{trust_score if trust_score is not None else '-'}/100`).\n\n"
            "Just ask any follow-up question in plain English (for example, *\"What is the buyout fee?\"*), "
            "ask me to **fix/rewrite** the summary or **re-audit** edits, or paste a new link/source text anytime."
        )
    elif any(k in lower for k in ("what can", "how do", "how does", "about", "who are")):
        reply = (
            "I'm **ClaimAudit**, an evidence-verification AI Agent. I verify numbers, quotes, and omitted risks against primary source documents "
            "using deterministic Python quote anchoring and numeric diffing.\n\n"
            "You can chat with me naturally:\n"
            "- Paste any public **arXiv / SEC / PDF URL** (optionally with claims to check)\n"
            "- Paste source prose alongside the claims you want verified\n"
            "- Say **\"run the earnings demo\"** (or `demo lease` / `demo clinical` / `compare`) to see an audit live\n\n"
            f"Full PDF viewer & upload UI: {web_url}"
        )
    elif any(k in lower for k in ("check", "verify", "audit", "28%", "18%", "true", "false")):
        reply = (
            "I'd be happy to check those claims, but I never guess without a primary source.\n\n"
            "Share a public URL (`https://...`) or paste both your source text and claims — or say **\"run the earnings demo\"** to test me on the 28% vs. 18% financial brief right away."
        )
    else:
        reply = (
            "Hi there! I'm **ClaimAudit** — ask me anything about fact-checking a summary, paste a public PDF/arXiv/SEC link, "
            "paste source text + claims to verify, or say **\"run the earnings demo\"** to see a full audit in action."
        )
    return AgentChatRouteResponse(
        action="reply",
        reply_markdown=reply,
        mode="deterministic",
    )
