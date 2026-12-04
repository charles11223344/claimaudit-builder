"""Application configuration, environment variables, and safety guardrails."""

from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM configuration (OpenAI-compatible)
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    mock_llm: bool = False

    # Hard guardrails (stateless MVP limits)
    max_file_mb: int = 10
    max_pages: int = 30
    max_claims: int = 25

    # Deterministic verification settings
    quote_match_threshold: float = 85.0
    render_dpi: int = 150
    max_concurrent_verifications: int = 5

    # Ephemeral in-memory LRU cache limits
    audit_cache_max_size: int = 20
    audit_cache_ttl_seconds: int = 3600

    # Paths
    sample_pdf_dir: Path = Path(__file__).resolve().parent / "sample_pdfs"

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024


settings = Settings()
