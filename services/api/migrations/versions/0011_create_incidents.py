"""create incidents

`incidents` records pipeline failures that need a person. A failed run opens
one for its pipeline; later failed runs of the same pipeline join the
unresolved incident instead of opening another (partial unique index
`uq_incidents_one_unresolved_per_pipeline`). `number` is a per-workspace
sequence. CHECKs tie the status to its timestamps: `acknowledged_at` is set
for every status except `open`, `resolved_at` exactly when resolved.

`incident_runs` lists the failed runs counted in an incident; the run id is
the primary key, so a run is never counted twice or in two incidents.

Rollback drops both tables. Runs and their history are untouched; a later
upgrade starts with no incidents (past failures are not re-opened).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNRESOLVED = sa.text("status <> 'resolved'")


def upgrade() -> None:
    op.create_table(
        "incidents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("pipeline_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("first_run_id", sa.Uuid(), nullable=False),
        sa.Column("last_run_id", sa.Uuid(), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("first_failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("number >= 1", name="number_positive"),
        sa.CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved')", name="status_valid"
        ),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 200", name="title_length"),
        sa.CheckConstraint("failure_count >= 1", name="failure_count_positive"),
        sa.CheckConstraint("last_failed_at >= first_failed_at", name="failure_times_ordered"),
        sa.CheckConstraint(
            "(status = 'open') = (acknowledged_at IS NULL)", name="acknowledged_unless_open"
        ),
        sa.CheckConstraint(
            "(status = 'resolved') = (resolved_at IS NOT NULL)", name="resolved_iff_resolved_at"
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_incidents_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id"],
            ["pipelines.id"],
            name="fk_incidents_pipeline_id_pipelines",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["first_run_id"],
            ["pipeline_runs.id"],
            name="fk_incidents_first_run_id_pipeline_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["last_run_id"],
            ["pipeline_runs.id"],
            name="fk_incidents_last_run_id_pipeline_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["acknowledged_by_user_id"],
            ["users.id"],
            name="fk_incidents_acknowledged_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_user_id"],
            ["users.id"],
            name="fk_incidents_resolved_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_incidents"),
        sa.UniqueConstraint("workspace_id", "number", name="uq_incidents_workspace_id"),
    )
    op.create_index(
        "uq_incidents_one_unresolved_per_pipeline",
        "incidents",
        ["pipeline_id"],
        unique=True,
        sqlite_where=UNRESOLVED,
        postgresql_where=UNRESOLVED,
    )
    op.create_index(
        "ix_incidents_workspace_status", "incidents", ["workspace_id", "status", "number"]
    )
    op.create_table(
        "incident_runs",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column(
            "linked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["pipeline_runs.id"],
            name="fk_incident_runs_run_id_pipeline_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name="fk_incident_runs_incident_id_incidents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", name="pk_incident_runs"),
    )
    op.create_index("ix_incident_runs_incident_id", "incident_runs", ["incident_id"])


def downgrade() -> None:
    op.drop_index("ix_incident_runs_incident_id", table_name="incident_runs")
    op.drop_table("incident_runs")
    op.drop_index("ix_incidents_workspace_status", table_name="incidents")
    op.drop_index("uq_incidents_one_unresolved_per_pipeline", table_name="incidents")
    op.drop_table("incidents")
