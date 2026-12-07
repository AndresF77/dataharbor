"""start backfills

A previewed backfill can now be started. `backfill_requests` gains
`started_at` / `started_by_user_id` and the status `started`; a CHECK ties
the status to `started_at`. `backfill_runs` links each business date the
backfill runs to the `backfill` pipeline run created for it: one row per
backfill and date, and a run belongs to at most one backfill.

Rollback is refused while a backfill has been started (its runs would lose
their link); otherwise it drops `backfill_runs` and the new columns.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("backfill_requests") as batch:
        batch.add_column(sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("started_by_user_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            op.f("fk_backfill_requests_started_by_user_id_users"),
            "users",
            ["started_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.drop_constraint(op.f("ck_backfill_requests_status_valid"), type_="check")
        batch.create_check_constraint(
            op.f("ck_backfill_requests_status_valid"), "status IN ('previewed', 'started')"
        )
        batch.create_check_constraint(
            op.f("ck_backfill_requests_started_iff_status"),
            "(status = 'started') = (started_at IS NOT NULL)",
        )

    op.create_table(
        "backfill_runs",
        sa.Column("backfill_id", sa.Uuid(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["backfill_id"],
            ["backfill_requests.id"],
            name=op.f("fk_backfill_runs_backfill_id_backfill_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["pipeline_runs.id"],
            name=op.f("fk_backfill_runs_run_id_pipeline_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("backfill_id", "business_date", name=op.f("pk_backfill_runs")),
        sa.UniqueConstraint("run_id", name=op.f("uq_backfill_runs_run_id")),
    )


def downgrade() -> None:
    started = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM backfill_requests WHERE status = 'started'")
    )
    if started:
        raise RuntimeError(
            f"{started} backfill(s) were started; rolling back 0013 would orphan their runs"
        )
    op.drop_table("backfill_runs")
    with op.batch_alter_table("backfill_requests") as batch:
        batch.drop_constraint(op.f("ck_backfill_requests_started_iff_status"), type_="check")
        batch.drop_constraint(op.f("ck_backfill_requests_status_valid"), type_="check")
        batch.create_check_constraint(
            op.f("ck_backfill_requests_status_valid"), "status IN ('previewed')"
        )
        batch.drop_constraint(
            op.f("fk_backfill_requests_started_by_user_id_users"), type_="foreignkey"
        )
        batch.drop_column("started_by_user_id")
        batch.drop_column("started_at")
