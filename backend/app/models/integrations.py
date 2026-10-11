from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import OrgScopedMixin, TimestampMixin


class WebhookEndpoint(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "webhook_endpoints"

    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    events: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # ["*"] = all
    secret_enc: Mapped[str] = mapped_column(Text, nullable=False)  # Fernet-encrypted signing secret
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    disabled_reason: Mapped[str | None] = mapped_column(String(100))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class WebhookDelivery(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "webhook_deliveries"
    __table_args__ = (Index("ix_webhook_deliveries_due", "status", "next_attempt_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint_id: Mapped[int] = mapped_column(
        ForeignKey("webhook_endpoints.id", ondelete="CASCADE"), index=True
    )
    event: Mapped[str] = mapped_column(String(60), nullable=False)
    event_id: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")
    # pending | success | failed (gave up)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_code: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiKey(Base, TimestampMixin, OrgScopedMixin):
    """Read-only public API key. Only a hash is stored; the key is shown once at creation."""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GreenhouseConnection(Base, TimestampMixin, OrgScopedMixin):
    """One Greenhouse (Harvest v3, OAuth client credentials) connection per organization."""

    __tablename__ = "greenhouse_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    credentials_enc: Mapped[str] = mapped_column(Text, nullable=False)  # Fernet JSON {client_id, client_secret}
    hint: Mapped[str] = mapped_column(String(8), nullable=False, default="")  # last 4 chars of the secret
    sub_user_id: Mapped[str | None] = mapped_column(String(20))  # optional `sub` for the token request
    push_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    push_user_id: Mapped[str | None] = mapped_column(String(20))  # note author (Harvest `user_id`)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="idle")  # idle|syncing|ok|error
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_push_error: Mapped[str | None] = mapped_column(Text)
    last_stats: Mapped[dict | None] = mapped_column(JSON)
    connected_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class GreenhouseJobMap(Base, TimestampMixin, OrgScopedMixin):
    """Greenhouse job -> Intervue role. Only mapped jobs are imported."""

    __tablename__ = "greenhouse_job_maps"
    __table_args__ = (UniqueConstraint("org_id", "gh_job_id", name="uq_gh_job_maps_org_job"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    gh_job_id: Mapped[str] = mapped_column(String(20), nullable=False)
    gh_job_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), nullable=False, index=True)


class GreenhouseApplication(Base, TimestampMixin, OrgScopedMixin):
    """External-id mapping for idempotent re-sync.

    When the candidate is erased the row is kept as a tombstone: status 'erased', the Greenhouse
    application id only, every other column cleared (no personal data), so re-sync never
    resurrects them.
    """

    __tablename__ = "greenhouse_applications"
    __table_args__ = (UniqueConstraint("org_id", "gh_application_id", name="uq_gh_apps_org_app"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    gh_application_id: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="imported")  # imported|erased
    candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("candidates.id", ondelete="SET NULL"), index=True
    )
    gh_candidate_id: Mapped[str | None] = mapped_column(String(20))
    gh_job_id: Mapped[str | None] = mapped_column(String(20))
    last_stage: Mapped[str | None] = mapped_column(String(200))  # last Greenhouse stage seen
    resume_attachment_id: Mapped[str | None] = mapped_column(String(20))
    pushed_analysis_id: Mapped[int | None] = mapped_column(Integer)
