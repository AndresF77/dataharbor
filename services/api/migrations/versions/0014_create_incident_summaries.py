"""create incident summaries

`incident_summaries` keeps model-written run summaries of incidents as
drafts for review. Each row stores the redacted evidence it was based on
(`evidence` + `evidence_sha256`), the model name/version and prompt version,
token counts, and either the cited `headline`/`points` or, for a reply that
failed the checks, `error_codes` only. CHECKs tie the status to those
columns and to `reviewed_at`.

Rollback drops the table; summaries are drafts derived from runs and
incidents, so nothing else depends on them.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "incident_summaries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("incident_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=50), nullable=False),
        sa.Column("prompt_version", sa.String(length=50), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("evidence_sha256", sa.String(length=64), nullable=False),
        sa.Column("headline", sa.JSON(), nullable=True),
        sa.Column("points", sa.JSON(), nullable=True),
        sa.Column("error_codes", sa.JSON(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft', 'accepted', 'dismissed', 'failed')", name="status_valid"
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (headline IS NULL)", name="headline_unless_failed"
        ),
        sa.CheckConstraint("(status = 'failed') = (points IS NULL)", name="points_unless_failed"),
        sa.CheckConstraint(
            "(status = 'failed') = (error_codes IS NOT NULL)", name="error_codes_iff_failed"
        ),
        sa.CheckConstraint(
            "(status IN ('accepted', 'dismissed')) = (reviewed_at IS NOT NULL)",
            name="reviewed_iff_reviewed_at",
        ),
        sa.CheckConstraint("length(evidence_sha256) = 64", name="evidence_sha256_length"),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0", name="tokens_non_negative"
        ),
        sa.CheckConstraint("incident_version >= 1", name="incident_version_positive"),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_incident_summaries_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name="fk_incident_summaries_incident_id_incidents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_incident_summaries_created_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_user_id"],
            ["users.id"],
            name="fk_incident_summaries_reviewed_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_incident_summaries"),
    )
    op.create_index(
        "ix_incident_summaries_incident", "incident_summaries", ["incident_id", "created_at"]
    )
    op.create_index(
        "ix_incident_summaries_workspace_created",
        "incident_summaries",
        ["workspace_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_incident_summaries_workspace_created", table_name="incident_summaries")
    op.drop_index("ix_incident_summaries_incident", table_name="incident_summaries")
    op.drop_table("incident_summaries")
