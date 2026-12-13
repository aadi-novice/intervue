"""Central application settings. All env access goes through this module."""

from functools import lru_cache
from typing import Annotated

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    environment: str = "development"

    # Database
    database_url: str = "postgresql+psycopg2://intervue:intervue123@localhost:5432/intervue_db"

    # HTTP
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    frontend_url: str = "http://localhost:3000"
    public_api_url: str = "http://localhost:8000"

    # Object storage (S3 API: AWS S3, R2, B2, MinIO)
    storage_backend: str = "s3"
    s3_bucket: str = "intervue-dev"
    s3_region: str = "us-east-1"
    s3_endpoint_url: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_presign_ttl_seconds: int = 900
    # Server-side encryption header sent on uploads: "" (default) sends none, which is right for
    # MinIO without KMS and Cloudflare R2 (always encrypted at rest) and for AWS S3 (encrypts all
    # new objects with SSE-S3 by default). Set AES256 or aws:kms to require it explicitly.
    s3_server_side_encryption: str = ""

    # LLM
    openai_api_key: str = ""
    # OpenRouter (or any OpenAI-compatible gateway). If only OPENROUTER_API_KEY is set the base URL defaults to OpenRouter.
    openrouter_api_key: str = Field("", validation_alias=AliasChoices("OPENROUTER_API_KEY", "OPENROUTER_APIKEY"))
    openrouter_model: str = ""  # when the gateway is OpenRouter, used for every chat purpose
    llm_base_url: str = ""
    llm_reasoning_effort: str = "low"  # OpenRouter only: minimal|low|medium|high ("" = model default)
    llm_max_output_tokens: int = 12000  # hard cap per chat call; gateways reserve credit for the full max otherwise
    model_resume_parse: str = "gpt-4.1-mini"
    model_analysis: str = "gpt-4.1-mini"
    model_rank: str = "gpt-4.1-mini"
    embedding_model: str = "text-embedding-3-small"
    # Spend guards, checked before every real provider call (cache hits are free). UTC day. 0 = no limit.
    ai_daily_budget_usd: float = 2.0  # per organization
    ai_global_daily_budget_usd: float = 0.0  # across all organizations (set on any public deployment)

    # Who may create an account: open | invite (needs a pending invitation for that email) | closed
    public_signup: str = "open"
    # Sign-up throttles (sliding window, 1 hour). Per client IP, plus a global ceiling that still holds if the
    # client-IP header is forged by someone calling the API host directly. 0 = no limit.
    register_rate_limit_per_hour: int = 5
    register_global_rate_limit_per_hour: int = 60
    # Request header carrying the real visitor IP, set by the edge in front of the API. Behind Vercel's /api
    # rewrite + Caddy, the TCP peer (and X-Forwarded-For, which Caddy rewrites) is Vercel's egress IP; Vercel
    # forwards the visitor's address in X-Real-IP, which Caddy passes through untouched. Empty = use the peer.
    client_ip_header: str = "x-real-ip"

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_task_always_eager: bool = False

    # Security
    internal_hmac_secret: str = "dev-internal-secret"
    jwt_private_key: str = ""
    jwt_public_key: str = ""
    jwt_access_ttl_minutes: int = 15
    jwt_refresh_ttl_days: int = 30
    cookie_secure: bool = False
    cookie_domain: str | None = None
    # Path the refresh cookie is scoped to. Behind the Next.js /api proxy use /api/auth.
    refresh_cookie_path: str = "/auth"
    token_encryption_key: str = ""

    # OAuth
    google_client_id: str = ""
    google_client_secret: str = ""
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""

    # Email
    email_backend: str = "console"  # console | smtp | ses
    email_from: str = "Intervue <no-reply@intervue.local>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: str | None = None

    # Bots / transcriber
    # Base URL of this API as reachable from bot containers and the transcriber.
    internal_api_url: str = "http://host.docker.internal:8000"
    bot_launcher: str = "docker"  # docker | ecs | pool
    bot_image: str = "intervue-notetaker-bot:latest"
    bot_name: str = "Intervue Notetaker"
    bot_queue_name: str = "intervue:bot_sessions"
    bot_docker_network: str | None = None
    bot_docker_mem_limit: str = "2g"
    bot_docker_extra_hosts: bool = True  # map host.docker.internal on Linux
    bot_default_consent: str = (
        "Hi! Intervue Notetaker is recording and transcribing this meeting so the hiring team "
        "can take notes. If you do not agree, please tell the interviewer."
    )
    bot_max_duration_min: int = 180
    bot_admission_timeout_min: int = 10
    bot_alone_timeout_sec: int = 120
    bot_stuck_after_minutes: int = 240
    ecs_cluster: str = ""
    ecs_task_definition: str = ""
    ecs_subnets: Annotated[list[str], NoDecode] = []
    ecs_security_groups: Annotated[list[str], NoDecode] = []
    ecs_container_name: str = "bot"
    bot_concurrency_per_org: int = 3
    bot_concurrency_global: int = 20
    transcriber_mode: str = "local"  # local | api
    transcriber_url: str = "http://localhost:8100"
    transcriber_api_key: str = "dev-transcriber-key"
    transcriber_callback_secret: str = "dev-transcriber-secret"

    # Ranking
    rank_shortlist_k: int = 50
    rank_concurrency: int = 8
    rank_debounce_seconds: int = 30
    cross_role_min_similarity: float = 0.30
    cross_role_strong_similarity: float = 0.42
    cross_role_max_matches: int = 5
    # Rate limits (per window); keyed by org (rank, analysis, bulk) or user (uploads)
    limit_rank_per_hour: int = 20
    limit_analysis_per_hour: int = 60
    limit_bulk_per_hour: int = 20
    limit_uploads_per_hour: int = 300

    # Compliance (M10a)
    ai_cache_retention_days: int = 30  # cached AI results contain candidate text
    export_retention_days: int = 7
    limit_export_per_hour: int = 3

    # Integrations (M10b)
    webhook_allow_private: bool = False  # dev only: allow localhost/private targets
    webhook_allow_insecure: bool = False  # dev only: allow http:// targets
    webhook_max_endpoints_per_org: int = 10
    webhook_max_attempts: int = 6
    webhook_disable_after_failures: int = 20
    api_rate_limit_per_hour: int = 600  # per public API key

    # Greenhouse ATS import (beat interval)
    greenhouse_sync_minutes: int = 30

    # Calendar auto-join
    calendar_sync_minutes: int = 5
    calendar_window_days: int = 14
    calendar_push_enabled: bool = True  # only takes effect when PUBLIC_API_URL is a public https URL

    # Observability
    sentry_dsn: str | None = None
    log_level: str = "INFO"

    @field_validator("ecs_subnets", "ecs_security_groups", mode="before")
    @classmethod
    def _split_csv(cls, v):
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
