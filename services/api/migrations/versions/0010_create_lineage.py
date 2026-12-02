"""create lineage imports and edges

`lineage_imports` records each dbt manifest imported into a workspace: its
SHA-256, dbt/schema version, project, generation time, the relations it
declared (with the dataset each matched, or null) and counts. `sequence`
counts imports per workspace (unique); the highest is the current lineage.

`lineage_edges` holds the declared dependencies between registered datasets
for one import (unique per import and dataset pair, never a self-edge).
Rollback drops both tables only.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "lineage_imports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("dbt_version", sa.String(length=32), nullable=False),
        sa.Column("project_name", sa.String(length=120), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("node_count", sa.Integer(), nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("edge_count", sa.Integer(), nullable=False),
        sa.Column("nodes", sa.JSON(), nullable=False),
        sa.Column("imported_by_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("length(manifest_sha256) = 64", name="manifest_sha256_length"),
        sa.CheckConstraint("sequence >= 1", name="sequence_positive"),
        sa.CheckConstraint("schema_version >= 1", name="schema_version_positive"),
        sa.CheckConstraint(
            "node_count >= 0 AND matched_count >= 0 AND matched_count <= node_count "
            "AND edge_count >= 0",
            name="counts_valid",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_lineage_imports_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["imported_by_user_id"],
            ["users.id"],
            name="fk_lineage_imports_imported_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_lineage_imports"),
        sa.UniqueConstraint("workspace_id", "sequence", name="uq_lineage_imports_workspace_id"),
    )
    op.create_table(
        "lineage_edges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("upstream_dataset_id", sa.Uuid(), nullable=False),
        sa.Column("downstream_dataset_id", sa.Uuid(), nullable=False),
        sa.Column("upstream_node", sa.String(length=255), nullable=False),
        sa.Column("downstream_node", sa.String(length=255), nullable=False),
        sa.CheckConstraint("upstream_dataset_id <> downstream_dataset_id", name="not_self"),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["lineage_imports.id"],
            name="fk_lineage_edges_import_id_lineage_imports",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["upstream_dataset_id"],
            ["datasets.id"],
            name="fk_lineage_edges_upstream_dataset_id_datasets",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["downstream_dataset_id"],
            ["datasets.id"],
            name="fk_lineage_edges_downstream_dataset_id_datasets",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_lineage_edges"),
        sa.UniqueConstraint(
            "import_id",
            "upstream_dataset_id",
            "downstream_dataset_id",
            name="uq_lineage_edges_import_id",
        ),
    )
    op.create_index(
        "ix_lineage_edges_upstream_dataset_id", "lineage_edges", ["upstream_dataset_id"]
    )
    op.create_index(
        "ix_lineage_edges_downstream_dataset_id", "lineage_edges", ["downstream_dataset_id"]
    )
    op.create_index(
        "ix_lineage_edges_downstream", "lineage_edges", ["import_id", "downstream_dataset_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_lineage_edges_downstream", table_name="lineage_edges")
    op.drop_index("ix_lineage_edges_downstream_dataset_id", table_name="lineage_edges")
    op.drop_index("ix_lineage_edges_upstream_dataset_id", table_name="lineage_edges")
    op.drop_table("lineage_edges")
    op.drop_table("lineage_imports")
