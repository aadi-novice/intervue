"""greenhouse ATS integration

Revision ID: a10009000009
Revises: a10008000008
Create Date: 2026-10-11 20:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a10009000009"
down_revision: Union[str, Sequence[str], None] = "a10008000008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TZ = sa.DateTime(timezone=True)


def _ts():
    return [
        sa.Column("created_at", TZ, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", TZ, nullable=False, server_default=sa.text("now()")),
    ]


def _org(unique: bool = False):
    return sa.Column(
        "org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False, unique=unique,
    )


def upgrade() -> None:
    op.create_table(
        "greenhouse_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        _org(unique=True),
        sa.Column("credentials_enc", sa.Text(), nullable=False),
        sa.Column("hint", sa.String(8), nullable=False, server_default=""),
        sa.Column("sub_user_id", sa.String(20)),
        sa.Column("push_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("push_user_id", sa.String(20)),
        sa.Column("status", sa.String(12), nullable=False, server_default="idle"),
        sa.Column("last_sync_at", TZ),
        sa.Column("last_error", sa.Text()),
        sa.Column("last_push_error", sa.Text()),
        sa.Column("last_stats", sa.JSON()),
        sa.Column("connected_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        *_ts(),
    )

    op.create_table(
        "greenhouse_job_maps",
        sa.Column("id", sa.Integer(), primary_key=True),
        _org(),
        sa.Column("gh_job_id", sa.String(20), nullable=False),
        sa.Column("gh_job_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=False),
        *_ts(),
        sa.UniqueConstraint("org_id", "gh_job_id", name="uq_gh_job_maps_org_job"),
    )
    op.create_index("ix_greenhouse_job_maps_org_id", "greenhouse_job_maps", ["org_id"])
    op.create_index("ix_greenhouse_job_maps_role_id", "greenhouse_job_maps", ["role_id"])

    op.create_table(
        "greenhouse_applications",
        sa.Column("id", sa.Integer(), primary_key=True),
        _org(),
        sa.Column("gh_application_id", sa.String(20), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="imported"),
        sa.Column("candidate_id", sa.Integer(), sa.ForeignKey("candidates.id", ondelete="SET NULL")),
        sa.Column("gh_candidate_id", sa.String(20)),
        sa.Column("gh_job_id", sa.String(20)),
        sa.Column("last_stage", sa.String(200)),
        sa.Column("resume_attachment_id", sa.String(20)),
        sa.Column("pushed_analysis_id", sa.Integer()),
        *_ts(),
        sa.UniqueConstraint("org_id", "gh_application_id", name="uq_gh_apps_org_app"),
    )
    op.create_index("ix_greenhouse_applications_org_id", "greenhouse_applications", ["org_id"])
    op.create_index("ix_greenhouse_applications_candidate_id", "greenhouse_applications", ["candidate_id"])


def downgrade() -> None:
    op.drop_table("greenhouse_applications")
    op.drop_table("greenhouse_job_maps")
    op.drop_table("greenhouse_connections")
