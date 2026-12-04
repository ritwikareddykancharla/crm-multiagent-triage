"""Application configuration with PostgreSQL / SQLite fallback and LLM provider discovery."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

# Fixed reference timestamp for deterministic evaluation and return-window calculations.
# In production deployments, set USE_SYSTEM_CLOCK=true.
REFERENCE_NOW = datetime(2026, 12, 4, 18, 0, 0, tzinfo=UTC)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables with safe offline defaults."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "crm-multiagent-triage"
    environment: str = "development"
    database_url: str = "sqlite:///./crm_triage.db"
    use_system_clock: bool = False

    # Chaos / fault injection settings
    mcp_timeout_rate: float = 0.0
    mcp_fault_seed: int = 42
    max_mutation_retries: int = 4
    retry_backoff_base_ms: float = 15.0

    # LLM Provider credentials (optional; defaults to deterministic offline reasoning engine)
    llm_provider: str = "auto"  # auto | deterministic | anthropic | openai | bedrock | vertex
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-3-5-haiku-20241022"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    aws_bedrock_model_id: str | None = None
    aws_region: str = "us-east-1"
    vertex_project_id: str | None = None
    vertex_location: str = "us-central1"
    vertex_model: str = "gemini-2.0-flash"

    # Observability (LangFuse / OpenTelemetry optional export)
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    otel_service_name: str = "crm-multiagent-triage"

    def current_time(self) -> datetime:
        """Return reference clock for reproducible evals or UTC now in production."""
        if self.use_system_clock:
            return datetime.now(UTC)
        return REFERENCE_NOW


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
