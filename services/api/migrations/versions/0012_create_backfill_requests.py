"""create backfill requests

`backfill_requests` stores backfill previews: a pipeline, an inclusive range
of at most 92 business dates, whether dates that already succeeded run
again, and the plan computed from the run history at that moment (one entry
per date: run, skip or blocked, with the reason), the datasets it would
touch and `plan_sha256` over the per-date decisions. `number` is a
per-workspace sequence (`BF-n`). The unique key on workspace, requesting
user and `idempotency_key` makes a repeated preview return the stored row.

Rollback drops the table. Runs, incidents and lineage are untouched.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "backfill_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("pipeline_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("business_date_from", sa.Date(), nullable=False),
        sa.Column("business_date_to", sa.Date(), nullable=False),
        sa.Column("rerun_succeeded", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("partition_count", sa.Integer(), nullable=False),
        sa.Column("run_count", sa.Integer(), nullable=False),
        sa.Column("skip_count", sa.Integer(), nullable=False),
        sa.Column("blocked_count", sa.Integer(), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("affected_datasets", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("lineage_import_id", sa.Uuid(), nullable=True),
        sa.Column("plan_sha256", sa.String(length=64), nullable=False),
        sa.Column("request_sha256", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("requested_by_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("number >= 1", name="number_positive"),
        sa.CheckConstraint("status IN ('previewed')", name="status_valid"),
        sa.CheckConstraint("business_date_to >= business_date_from", name="date_range_ordered"),
        sa.CheckConstraint("partition_count BETWEEN 1 AND 92", name="partition_count_range"),
        sa.CheckConstraint(
            "run_count >= 0 AND skip_count >= 0 AND blocked_count >= 0 "
            "AND run_count + skip_count + blocked_count = partition_count",
            name="counts_add_up",
        ),
        sa.CheckConstraint("length(reason) BETWEEN 1 AND 500", name="reason_length"),
        sa.CheckConstraint("length(plan_sha256) = 64", name="plan_sha256_length"),
        sa.CheckConstraint("length(request_sha256) = 64", name="request_sha256_length"),
        sa.CheckConstraint(
            "idempotency_key IS NULL OR length(idempotency_key) BETWEEN 1 AND 128",
            name="idempotency_key_length",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_backfill_requests_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id"],
            ["pipelines.id"],
            name="fk_backfill_requests_pipeline_id_pipelines",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["lineage_import_id"],
            ["lineage_imports.id"],
            name="fk_backfill_requests_lineage_import_id_lineage_imports",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"],
            ["users.id"],
            name="fk_backfill_requests_requested_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_backfill_requests"),
        sa.UniqueConstraint("workspace_id", "number", name="uq_backfill_requests_workspace_id"),
        sa.UniqueConstraint(
            "workspace_id",
            "requested_by_user_id",
            "idempotency_key",
            name="uq_backfill_requests_idempotency",
        ),
    )
    op.create_index(
        "ix_backfill_requests_pipeline", "backfill_requests", ["pipeline_id", "number"]
    )


def downgrade() -> None:
    op.drop_index("ix_backfill_requests_pipeline", table_name="backfill_requests")
    op.drop_table("backfill_requests")
