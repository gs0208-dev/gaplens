from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings. The only place that reads environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://gaplens:change-me-local-only@localhost:5432/gaplens"
    cors_origins: list[str] = ["http://localhost:5173"]

    # No default on purpose: the app must not start with a guessable signing key.
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_issuer: str = "gaplens-api"
    jwt_audience: str = "gaplens-web"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    # Shared with the frontend host, which adds it to every proxied /api request (ADR-059).
    # Required in production; unset locally, where there is no proxy.
    origin_secret: SecretStr | None = Field(default=None, min_length=32)

    # Upload caps from docs/security.md. The text cap is also what keeps a whole document
    # inside a single LLM call (docs/ai-engineering.md).
    upload_max_bytes: int = 5 * 1024 * 1024
    upload_max_pages: int = 100
    upload_max_text_chars: int = 300_000
    # Every other /api/v1 body is small JSON; this caps it, Content-Length or not.
    request_max_bytes: int = Field(default=64 * 1024, gt=0)
    # Parsing untrusted bytes runs in a child process that is killed after this long, with
    # this much address space (ADR-051).
    parse_timeout_seconds: float = Field(default=30.0, gt=0)
    parse_memory_limit_mb: int = Field(default=512, gt=0)

    # The vector(384) column in document_chunks is tied to this model (docs/database.md).
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    # Where the model files live. None uses fastembed's default (a temporary folder). The Docker
    # image sets it to a folder filled at build time so no download happens while serving.
    embedding_cache_dir: str | None = None
    # A hostile file of thousands of tiny clauses must not become thousands of embeddings.
    max_chunks_per_document: int = 1000
    # A document still uploaded or processing after this long was abandoned (the process died).
    stuck_after_minutes: int = 15
    sweep_interval_minutes: int = 5

    # How many chunks a question gets, and the lowest score a chunk may have to be kept. 0.0 means
    # no cutoff. Do not pick a cutoff by guesswork: scores differ between models, and Sprint 4
    # chooses it from eval data (docs/ai-engineering.md).
    retrieval_top_k: int = 6
    retrieval_min_score: float = 0.0

    # The Anthropic API key is optional so the app (and the tests) start without one; a chat
    # request without it fails with a clear 503. Never log it. No sampling settings exist on
    # purpose: the model rejects temperature, top_p and top_k (ADR-038).
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    llm_timeout_seconds: float = 60.0
    chat_max_tokens: int = 2048
    # A chat answer is awaited by the browser, so the whole call (retries included) has one
    # deadline below what a host proxy will wait for (ADR-054).
    chat_deadline_seconds: float = Field(default=75.0, gt=0)
    # A report reads the whole document and writes up to 40 findings, so it gets more room and
    # time than a chat answer. Starting values, to be calibrated with the Sprint 4 evals.
    gap_report_max_tokens: int = 16000
    gap_report_timeout_seconds: float = 90.0
    # Model tokens (input plus output) one user may spend per UTC day, read from llm_calls.
    daily_token_budget: int = Field(default=500_000, gt=0)

    @field_validator("cors_origins")
    @classmethod
    def _explicit_origins(cls, origins: list[str]) -> list[str]:
        """Credentials are allowed for these origins, so each must be one exact origin."""
        for origin in origins:
            parts = urlsplit(origin)
            exact = parts.scheme in ("http", "https") and parts.netloc and "*" not in origin
            if not exact or parts.path or parts.query or parts.fragment:
                raise ValueError("CORS_ORIGINS entries must be exact origins like https://host")
        return origins

    @field_validator("origin_secret", mode="before")
    @classmethod
    def _empty_origin_secret_is_unset(cls, value: object) -> object:
        # .env.example ships the line empty, which means "no proxy".
        return None if value == "" else value

    @model_validator(mode="after")
    def _production_needs_origin_secret(self) -> "Settings":
        if self.app_env == "production" and self.origin_secret is None:
            raise ValueError("ORIGIN_SECRET is required when APP_ENV is production")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
