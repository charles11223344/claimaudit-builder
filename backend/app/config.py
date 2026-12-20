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

    # Optional automatic fallback LLM (e.g. OpenRouter when Groq hits rate/quota limits)
    llm_fallback_base_url: str = "https://openrouter.ai/api/v1"
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = "openai/gpt-4o-mini"

    # Optional Nebius Token Factory open-model inference (OpenAI-compatible; key stays server-side)
    nebius_api_key: str = ""
    nebius_base_url: str = "https://api.tokenfactory.nebius.com/v1/"
    nebius_model: str = "meta-llama/Llama-3.3-70B-Instruct"

    # Hard guardrails tuned for 512 MB RAM hosts like Render Free Tier
    max_file_mb: int = 30
    max_pages: int = 30
    max_claims: int = 25

    # Deterministic verification settings
    quote_match_threshold: float = 85.0
    render_dpi: int = 150
    max_concurrent_verifications: int = 5

    # Shared and local audit-cache limits (count + encoded-byte cap)
    audit_cache_max_size: int = 20
    audit_cache_max_mb: int = 120
    compare_cache_max_mb: int = 60
    audit_cache_ttl_seconds: int = 3600

    # Public live-AI quota guardrails (prevent API bill spikes on public deployments)
    daily_live_limit_per_visitor: int = 3
    daily_global_live_limit: int = 50
    daily_ask_limit_per_visitor: int = 15
    daily_global_ask_limit: int = 200
    heavy_op_rate_limit_per_10m: int = 30
    trusted_proxy_hops: int = 1
    allowed_chrome_extension_ids: str = ""
    demo_samples_use_mock: bool = True
    owner_access_code: str = ""
    access_codes: str = ""
    upgrade_payment_url: str = ""

    # Anonymous text-free feedback labels (👍/👎 — never stores document or claim text)
    feedback_log_path: str = ""
    feedback_emit_stdout: bool = True
    feedback_webhook_url: str = ""

    # Optional, explicit-consent MerryShipmas registration
    shipmas_tracking_enabled: bool = False
    ms_ingest_key: str = ""
    shipmas_project_id: str = "claimaudit-builder-c9cdf8"
    shipmas_channel: str = "linq"

    # Optional Fetch.ai / Agentverse / ASI:One public discovery metadata (set only after registration)
    fetchai_agent_address: str = ""
    agentverse_agent_url: str = ""
    asione_agent_url: str = ""

    # Anonymous aggregate visitor counter (never stores raw IP or raw cookies)
    visitor_counter_enabled: bool = True
    visitor_stats_path: str = ""
    visitor_hash_salt: str = ""
    upstash_redis_rest_url: str = ""
    upstash_redis_rest_token: str = ""
    public_reports_dir: str = ""

    # 100% Air-Gapped / Local Privacy Mode (e.g. Ollama offline compose)
    offline_privacy_mode: bool = False
    disable_url_fetch: bool = False

    # Optional Web / Document Search (Serper Google Search, Keenable REST API, SEC EDGAR & arXiv)
    keenable_api_key: str = ""
    keenable_base_url: str = "https://api.keenable.ai"
    serper_api_key: str = ""
    serper_base_url: str = "https://google.serper.dev"

    # Paths
    sample_pdf_dir: Path = Path(__file__).resolve().parent / "sample_pdfs"

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024

    @property
    def audit_cache_max_bytes(self) -> int:
        return max(1, self.audit_cache_max_mb) * 1024 * 1024

    @property
    def compare_cache_max_bytes(self) -> int:
        return max(1, self.compare_cache_max_mb) * 1024 * 1024


settings = Settings()
