"""Table-safe page-level retriever with full-document pass-through and BM25 ranking."""

from __future__ import annotations

import re
from typing import Sequence

from rank_bm25 import BM25Okapi

from .schemas import ExtractedDocument, ExtractedPage


_TOKEN_PATTERN = re.compile(r"[$€£]?\d+(?:[.,]\d+)?%?[a-z]*|[a-z0-9]+(?:[-'][a-z0-9]+)*")


def tokenize_for_bm25(text: str) -> list[str]:
    """Tokenize text while preserving numeric expressions like $4.2b, 64.2%, and 0.018."""
    if not text:
        return []
    return _TOKEN_PATTERN.findall(text.lower())


def format_page_block(page: ExtractedPage) -> str:
    """Format a single page keeping body text and Markdown tables strictly intact."""
    parts = [f"=== PAGE {page.page_number} ==="]
    if page.text.strip():
        parts.append(page.text.strip())
    if page.tables:
        table_sections: list[str] = []
        for tbl in page.tables:
            if tbl.markdown.strip():
                table_sections.append(
                    f"[Table {tbl.table_index + 1} on Page {page.page_number}]\n{tbl.markdown.strip()}"
                )
        if table_sections:
            parts.append("\n\n".join(table_sections))
    return "\n\n".join(parts)


class DocumentRetriever:
    """Page-level retriever that never splits table headers from values.

    - If `page_count <= full_doc_page_limit` (default 5), returns the full structured
      document context so cross-section claims never suffer retrieval misses.
    - If `page_count > full_doc_page_limit`, ranks intact pages using BM25 and
      returns the top-k (default 3) most relevant pages per claim.
    """

    def __init__(
        self,
        document: ExtractedDocument,
        full_doc_page_limit: int = 5,
    ) -> None:
        self.document = document
        self.full_doc_page_limit = full_doc_page_limit
        self._page_blocks: dict[int, str] = {
            page.page_number: format_page_block(page)
            for page in document.pages
        }
        self._corpus_tokens: list[list[str]] = [
            tokenize_for_bm25(page.combined_text or page.text) or ["empty"]
            for page in document.pages
        ]
        self._bm25: BM25Okapi | None = (
            BM25Okapi(self._corpus_tokens)
            if document.page_count > full_doc_page_limit and self._corpus_tokens
            else None
        )

    @property
    def uses_bm25(self) -> bool:
        return self._bm25 is not None

    def get_full_context(self) -> str:
        """Return the entire document formatted with intact page markers and Markdown tables."""
        return "\n\n".join(
            self._page_blocks[p.page_number] for p in self.document.pages
        )

    def retrieve_pages_for_claim(
        self,
        claim_text: str,
        top_k: int = 3,
    ) -> list[ExtractedPage]:
        """Return intact pages relevant to a claim (all pages if <=5, else BM25 top-k)."""
        if not self.document.pages:
            return []

        if self._bm25 is None:
            return list(self.document.pages)

        query_tokens = tokenize_for_bm25(claim_text)
        k = max(1, min(top_k, len(self.document.pages)))

        if not query_tokens:
            return list(self.document.pages[:k])

        scores = self._bm25.get_scores(query_tokens)
        ranked_indices = sorted(
            range(len(self.document.pages)),
            key=lambda idx: (float(scores[idx]), -idx),
            reverse=True,
        )
        top_indices = ranked_indices[:k]
        # Present selected pages in ascending document order for cleaner LLM reasoning
        top_indices.sort()
        return [self.document.pages[idx] for idx in top_indices]

    def format_context_for_claim(
        self,
        claim_text: str,
        top_k: int = 3,
    ) -> tuple[str, list[int]]:
        """Return `(structured_context, page_numbers)` for verifying a single claim."""
        pages = self.retrieve_pages_for_claim(claim_text, top_k=top_k)
        return self.format_pages(pages), [p.page_number for p in pages]

    def format_risk_context(self, top_k: int = 5) -> tuple[str, list[int]]:
        """Return intact pages most likely to contain fees, penalties, risks, or limitations."""
        if not self.document.pages:
            return "", []
        if self._bm25 is None:
            return self.get_full_context(), [p.page_number for p in self.document.pages]

        risk_query = (
            "penalty fee fine late buyout termination early notice cancellation "
            "deposit non-refundable nsf interest debt liability risk factor headwind "
            "limitation excluded observational randomized specificity ppv adverse "
            "restriction covenant waiver auto-renew"
        )
        pages = self.retrieve_pages_for_claim(risk_query, top_k=top_k)
        return self.format_pages(pages), [p.page_number for p in pages]

    def format_pages(self, pages: Sequence[ExtractedPage]) -> str:
        return "\n\n".join(self._page_blocks[p.page_number] for p in pages)
