"""ORM models. Every tenant-owned table references `workspaces.id`."""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from dataharbor_api.db import Base


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 1 AND 120", name="name_length"),
        CheckConstraint("length(slug) BETWEEN 3 AND 40", name="slug_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Role(str, enum.Enum):
    """Workspace roles, lowest to highest. Each role includes the ones below it."""

    VIEWER = "viewer"
    ENGINEER = "engineer"
    ADMIN = "admin"

    @property
    def rank(self) -> int:
        return list(Role).index(self)

    def includes(self, other: "Role") -> bool:
        return self.rank >= other.rank


ROLE_VALUES = ", ".join(f"'{role.value}'" for role in Role)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("length(email) BETWEEN 3 AND 254", name="email_length"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("length(display_name) BETWEEN 1 AND 120", name="display_name_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ApiToken(Base):
    """Bearer tokens. Only the SHA-256 of the token is stored."""

    __tablename__ = "api_tokens"
    __table_args__ = (
        CheckConstraint("length(token_hash) = 64", name="token_hash_length"),
        CheckConstraint("length(label) BETWEEN 1 AND 80", name="label_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (CheckConstraint(f"role IN ({ROLE_VALUES})", name="role_valid"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Layer(str, enum.Enum):
    """Where a dataset sits in the warehouse: landed, cleaned or business-facing."""

    RAW = "raw"
    STAGING = "staging"
    MART = "mart"


LAYER_VALUES = ", ".join(f"'{layer.value}'" for layer in Layer)


class Dataset(Base):
    """A dataset registered in a workspace. `version` guards concurrent edits."""

    __tablename__ = "datasets"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 2 AND 63", name="name_length"),
        CheckConstraint(f"layer IN ({LAYER_VALUES})", name="layer_valid"),
        CheckConstraint("length(description) <= 2000", name="description_length"),
        CheckConstraint(
            "freshness_sla_minutes IS NULL OR freshness_sla_minutes BETWEEN 1 AND 525600",
            name="freshness_sla_range",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        UniqueConstraint("workspace_id", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(63))
    layer: Mapped[str] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(String(2000), default="")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    freshness_sla_minutes: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class IngestionContract(Base):
    """One published version of a raw dataset's source contract. Rows are never edited."""

    __tablename__ = "ingestion_contracts"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("format IN ('csv', 'jsonl')", name="format_valid"),
        UniqueConstraint("dataset_id", "version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)
    format: Mapped[str] = mapped_column(String(8))
    columns: Mapped[list] = mapped_column(JSON)
    primary_key: Mapped[list] = mapped_column(JSON)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LandedFile(Base):
    """A source file stored in the landing bucket after passing its contract.

    The object key is derived from the SHA-256, and `(dataset_id, sha256)`
    is unique, so re-sending identical bytes never lands a second copy.
    Rows are never edited.
    """

    __tablename__ = "landed_files"
    __table_args__ = (
        CheckConstraint("length(sha256) = 64", name="sha256_length"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("record_count >= 0", name="record_count_nonnegative"),
        CheckConstraint("contract_version >= 1", name="contract_version_positive"),
        CheckConstraint("length(original_filename) BETWEEN 1 AND 255", name="filename_length"),
        UniqueConstraint("dataset_id", "sha256"),
        UniqueConstraint("object_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE")
    )
    contract_version: Mapped[int] = mapped_column(Integer)
    business_date: Mapped[date] = mapped_column(Date)
    original_filename: Mapped[str] = mapped_column(String(255))
    object_key: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    record_count: Mapped[int] = mapped_column(Integer)
    landed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    landed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PipelineKind(str, enum.Enum):
    INGESTION = "ingestion"
    TRANSFORMATION = "transformation"


class RunTrigger(str, enum.Enum):
    SCHEDULED = "scheduled"
    MANUAL = "manual"
    BACKFILL = "backfill"


class RunStatus(str, enum.Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class TaskStatus(str, enum.Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


def _values(enum_type: type[enum.Enum]) -> str:
    return ", ".join(f"'{member.value}'" for member in enum_type)


class Pipeline(Base):
    """An orchestrated job, e.g. the Airflow DAG that lands the raw sources."""

    __tablename__ = "pipelines"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 2 AND 63", name="name_length"),
        CheckConstraint(f"kind IN ({_values(PipelineKind)})", name="kind_valid"),
        CheckConstraint("length(dag_id) BETWEEN 1 AND 250", name="dag_id_length"),
        CheckConstraint("length(description) <= 2000", name="description_length"),
        UniqueConstraint("workspace_id", "name"),
        UniqueConstraint("workspace_id", "dag_id", name="uq_pipelines_workspace_id_dag_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(63))
    kind: Mapped[str] = mapped_column(String(16))
    dag_id: Mapped[str] = mapped_column(String(250))
    schedule: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(2000), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PipelineRun(Base):
    """One execution of a pipeline for a business date.

    `id` is DataHarbor's stable run ID; `external_run_id` is the orchestrator's
    (Airflow `dag_run_id`) and is unique per pipeline, so a retried "start"
    returns the same run. A run moves from `running` to `succeeded` or
    `failed` exactly once and is never edited afterwards.
    """

    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint("length(external_run_id) BETWEEN 1 AND 250", name="external_run_id_length"),
        CheckConstraint(f"trigger IN ({_values(RunTrigger)})", name="trigger_valid"),
        CheckConstraint(f"status IN ({_values(RunStatus)})", name="status_valid"),
        CheckConstraint(
            "(status = 'running') = (finished_at IS NULL)", name="finished_iff_terminal"
        ),
        CheckConstraint(
            "error_summary IS NULL OR length(error_summary) <= 500", name="error_summary_length"
        ),
        UniqueConstraint("pipeline_id", "external_run_id"),
        Index("ix_pipeline_runs_history", "pipeline_id", "business_date", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipelines.id", ondelete="CASCADE")
    )
    external_run_id: Mapped[str] = mapped_column(String(250))
    trigger: Mapped[str] = mapped_column(String(16))
    business_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default=RunStatus.RUNNING.value)
    started_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    error_summary: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PipelineRunTask(Base):
    """The recorded outcome of one task in a run. Written once, never edited."""

    __tablename__ = "pipeline_run_tasks"
    __table_args__ = (
        CheckConstraint("length(task_id) BETWEEN 1 AND 250", name="task_id_length"),
        CheckConstraint(f"status IN ({_values(TaskStatus)})", name="status_valid"),
        CheckConstraint("length(message) <= 500", name="message_length"),
        UniqueConstraint("run_id", "task_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipeline_runs.id", ondelete="CASCADE")
    )
    task_id: Mapped[str] = mapped_column(String(250))
    status: Mapped[str] = mapped_column(String(16))
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="SET NULL")
    )
    landed_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("landed_files.id", ondelete="SET NULL")
    )
    message: Mapped[str] = mapped_column(String(500), default="")
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FreshnessSignal(str, enum.Enum):
    """What counts as "the dataset was updated"."""

    LANDED_FILE = "landed_file"  # a file landed for the dataset (raw sources)
    PIPELINE_RUN = "pipeline_run"  # a run of the given pipeline succeeded


class FreshnessRule(Base):
    """How old a dataset may get before it is flagged. One rule per dataset.

    The dataset becomes `warning` once its last update is older than
    `warn_after_minutes` (optional) and `stale` once it is older than
    `error_after_minutes`. `version` guards concurrent edits.
    """

    __tablename__ = "freshness_rules"
    __table_args__ = (
        CheckConstraint(f"signal IN ({_values(FreshnessSignal)})", name="signal_valid"),
        CheckConstraint(
            "(signal = 'pipeline_run') = (pipeline_id IS NOT NULL)", name="pipeline_iff_run_signal"
        ),
        CheckConstraint("error_after_minutes BETWEEN 1 AND 525600", name="error_after_range"),
        CheckConstraint(
            "warn_after_minutes IS NULL OR "
            "(warn_after_minutes >= 1 AND warn_after_minutes < error_after_minutes)",
            name="warn_before_error",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        UniqueConstraint("dataset_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE")
    )
    signal: Mapped[str] = mapped_column(String(16))
    pipeline_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("pipelines.id", ondelete="RESTRICT"), index=True
    )
    warn_after_minutes: Mapped[int | None] = mapped_column(Integer)
    error_after_minutes: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class QualityCheck(str, enum.Enum):
    NOT_NULL = "not_null"
    UNIQUE = "unique"
    ACCEPTED_VALUES = "accepted_values"
    VALUE_RANGE = "value_range"
    ROW_COUNT = "row_count"


class Severity(str, enum.Enum):
    """`error` failures fail the file's quality status; `warn` failures only warn."""

    WARN = "warn"
    ERROR = "error"


class ResultStatus(str, enum.Enum):
    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"  # the check could not run, e.g. its column is not in the file's contract


class QualityRule(Base):
    """A named data quality check on a raw dataset's landed files.

    `params` holds the check's `values`, `min` and `max`. `version` goes up on
    every change, and results record the version they were evaluated with.
    """

    __tablename__ = "quality_rules"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 2 AND 63", name="name_length"),
        CheckConstraint(f"check_kind IN ({_values(QualityCheck)})", name="check_kind_valid"),
        CheckConstraint(f"severity IN ({_values(Severity)})", name="severity_valid"),
        CheckConstraint("length(description) <= 500", name="description_length"),
        CheckConstraint("version >= 1", name="version_positive"),
        UniqueConstraint("dataset_id", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(63))
    check_kind: Mapped[str] = mapped_column(String(16))
    columns: Mapped[list] = mapped_column(JSON)
    params: Mapped[dict] = mapped_column(JSON)
    severity: Mapped[str] = mapped_column(String(8))
    description: Mapped[str] = mapped_column(String(500), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class QualityResult(Base):
    """One rule version evaluated on one landed file. Written once, never edited.

    The rule's name, check and severity are copied so the history survives a
    deleted rule (`rule_id` then becomes null). Only counts and record numbers
    are stored, never values.
    """

    __tablename__ = "quality_results"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(ResultStatus)})", name="status_valid"),
        CheckConstraint(f"check_kind IN ({_values(QualityCheck)})", name="check_kind_valid"),
        CheckConstraint(f"severity IN ({_values(Severity)})", name="severity_valid"),
        CheckConstraint("rule_version >= 1", name="rule_version_positive"),
        CheckConstraint(
            "checked_records >= 0 AND failing_records >= 0 "
            "AND failing_records <= checked_records",
            name="record_counts_valid",
        ),
        CheckConstraint("status <> 'pass' OR failing_records = 0", name="pass_has_no_failures"),
        CheckConstraint("length(message) <= 500", name="message_length"),
        UniqueConstraint("landed_file_id", "rule_id", "rule_version"),
        Index("ix_quality_results_dataset_history", "dataset_id", "evaluated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE")
    )
    landed_file_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("landed_files.id", ondelete="CASCADE")
    )
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("quality_rules.id", ondelete="SET NULL"), index=True
    )
    rule_name: Mapped[str] = mapped_column(String(63))
    rule_version: Mapped[int] = mapped_column(Integer)
    check_kind: Mapped[str] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(8))
    checked_records: Mapped[int] = mapped_column(Integer)
    failing_records: Mapped[int] = mapped_column(Integer)
    sample_records: Mapped[list] = mapped_column(JSON)
    message: Mapped[str] = mapped_column(String(500), default="")
    evaluated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LineageImport(Base):
    """One dbt manifest imported into a workspace. The highest `sequence` is the current lineage.

    `nodes` lists every relation the manifest declared — `unique_id`,
    `resource_type`, `dataset_name` and the matched `dataset_id` (null when no
    dataset with that name is registered) — so an import can be audited later.
    """

    __tablename__ = "lineage_imports"
    __table_args__ = (
        CheckConstraint("length(manifest_sha256) = 64", name="manifest_sha256_length"),
        CheckConstraint("schema_version >= 1", name="schema_version_positive"),
        CheckConstraint(
            "node_count >= 0 AND matched_count >= 0 AND matched_count <= node_count "
            "AND edge_count >= 0",
            name="counts_valid",
        ),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
        UniqueConstraint("workspace_id", "sequence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    sequence: Mapped[int] = mapped_column(Integer)
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    schema_version: Mapped[int] = mapped_column(Integer)
    dbt_version: Mapped[str] = mapped_column(String(32))
    project_name: Mapped[str] = mapped_column(String(120))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    node_count: Mapped[int] = mapped_column(Integer)
    matched_count: Mapped[int] = mapped_column(Integer)
    edge_count: Mapped[int] = mapped_column(Integer)
    nodes: Mapped[list] = mapped_column(JSON)
    imported_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LineageEdge(Base):
    """A dependency between two registered datasets, as declared in one import's manifest."""

    __tablename__ = "lineage_edges"
    __table_args__ = (
        CheckConstraint("upstream_dataset_id <> downstream_dataset_id", name="not_self"),
        UniqueConstraint("import_id", "upstream_dataset_id", "downstream_dataset_id"),
        Index("ix_lineage_edges_downstream", "import_id", "downstream_dataset_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("lineage_imports.id", ondelete="CASCADE")
    )
    upstream_dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    downstream_dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    upstream_node: Mapped[str] = mapped_column(String(255))
    downstream_node: Mapped[str] = mapped_column(String(255))



class IncidentStatus(str, enum.Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class Incident(Base):
    """A pipeline failure that needs a person's attention.

    A failed run opens one for its pipeline. While that incident is not
    resolved, later failed runs of the same pipeline join it (a partial unique
    index allows one unresolved incident per pipeline), so a broken nightly
    job is one incident with several occurrences, not one per night.
    `number` is a per-workspace sequence (`INC-1`, `INC-2`, ...).
    """

    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint(f"status IN ({_values(IncidentStatus)})", name="status_valid"),
        CheckConstraint("length(title) BETWEEN 1 AND 200", name="title_length"),
        CheckConstraint("failure_count >= 1", name="failure_count_positive"),
        CheckConstraint("last_failed_at >= first_failed_at", name="failure_times_ordered"),
        CheckConstraint(
            "(status = 'open') = (acknowledged_at IS NULL)", name="acknowledged_unless_open"
        ),
        CheckConstraint(
            "(status = 'resolved') = (resolved_at IS NOT NULL)", name="resolved_iff_resolved_at"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        UniqueConstraint("workspace_id", "number"),
        Index(
            "uq_incidents_one_unresolved_per_pipeline",
            "pipeline_id",
            unique=True,
            sqlite_where=text("status <> 'resolved'"),
            postgresql_where=text("status <> 'resolved'"),
        ),
        Index("ix_incidents_workspace_status", "workspace_id", "status", "number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipelines.id", ondelete="CASCADE")
    )
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default=IncidentStatus.OPEN.value)
    title: Mapped[str] = mapped_column(String(200))
    first_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipeline_runs.id", ondelete="CASCADE")
    )
    last_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipeline_runs.id", ondelete="CASCADE")
    )
    failure_count: Mapped[int] = mapped_column(Integer, default=1)
    first_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class IncidentRun(Base):
    """A failed run counted in an incident. A run belongs to at most one incident."""

    __tablename__ = "incident_runs"

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipeline_runs.id", ondelete="CASCADE"), primary_key=True
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SummaryStatus(str, enum.Enum):
    DRAFT = "draft"
    ACCEPTED = "accepted"
    DISMISSED = "dismissed"
    FAILED = "failed"


class IncidentSummaryDraft(Base):
    """A model-written run summary of an incident, kept as a draft for a person to review.

    `evidence` is the numbered, redacted evidence the model was given and
    `evidence_sha256` its digest; `headline`/`points` cite evidence ids only.
    A reply that failed the checks is kept as `failed` with its reason codes
    (never its text) so token use stays accounted for. Accepting or
    dismissing a draft is the only change after it is written.
    """

    __tablename__ = "incident_summaries"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(SummaryStatus)})", name="status_valid"),
        CheckConstraint(
            "(status = 'failed') = (headline IS NULL)", name="headline_unless_failed"
        ),
        CheckConstraint("(status = 'failed') = (points IS NULL)", name="points_unless_failed"),
        CheckConstraint(
            "(status = 'failed') = (error_codes IS NOT NULL)", name="error_codes_iff_failed"
        ),
        CheckConstraint(
            "(status IN ('accepted', 'dismissed')) = (reviewed_at IS NOT NULL)",
            name="reviewed_iff_reviewed_at",
        ),
        CheckConstraint("length(evidence_sha256) = 64", name="evidence_sha256_length"),
        CheckConstraint("input_tokens >= 0 AND output_tokens >= 0", name="tokens_non_negative"),
        CheckConstraint("incident_version >= 1", name="incident_version_positive"),
        Index("ix_incident_summaries_incident", "incident_id", "created_at"),
        Index("ix_incident_summaries_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("incidents.id", ondelete="CASCADE")
    )
    incident_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    model_name: Mapped[str] = mapped_column(String(100))
    model_version: Mapped[str] = mapped_column(String(50))
    prompt_version: Mapped[str] = mapped_column(String(50))
    evidence: Mapped[list] = mapped_column(JSON)
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    headline: Mapped[dict | None] = mapped_column(JSON)
    points: Mapped[list | None] = mapped_column(JSON)
    error_codes: Mapped[list | None] = mapped_column(JSON)
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BackfillStatus(str, enum.Enum):
    PREVIEWED = "previewed"
    STARTED = "started"


class BackfillRequest(Base):
    """A previewed backfill: which business dates of a pipeline would run again, and why.

    The preview is stored as computed (`plan`, `affected_datasets`) together
    with `plan_sha256`, a digest of the per-date decisions, so the plan a
    person reviewed can be compared with the runs as they are later.
    `number` is a per-workspace sequence (`BF-1`, `BF-2`, ...). A preview
    sent again with the same `Idempotency-Key` by the same user returns the
    stored row instead of a second one.
    """

    __tablename__ = "backfill_requests"
    __table_args__ = (
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint(f"status IN ({_values(BackfillStatus)})", name="status_valid"),
        CheckConstraint(
            "(status = 'started') = (started_at IS NOT NULL)", name="started_iff_status"
        ),
        CheckConstraint("business_date_to >= business_date_from", name="date_range_ordered"),
        CheckConstraint("partition_count BETWEEN 1 AND 92", name="partition_count_range"),
        CheckConstraint(
            "run_count >= 0 AND skip_count >= 0 AND blocked_count >= 0 "
            "AND run_count + skip_count + blocked_count = partition_count",
            name="counts_add_up",
        ),
        CheckConstraint("length(reason) BETWEEN 1 AND 500", name="reason_length"),
        CheckConstraint("length(plan_sha256) = 64", name="plan_sha256_length"),
        CheckConstraint("length(request_sha256) = 64", name="request_sha256_length"),
        CheckConstraint(
            "idempotency_key IS NULL OR length(idempotency_key) BETWEEN 1 AND 128",
            name="idempotency_key_length",
        ),
        UniqueConstraint("workspace_id", "number"),
        UniqueConstraint(
            "workspace_id",
            "requested_by_user_id",
            "idempotency_key",
            name="uq_backfill_requests_idempotency",
        ),
        Index("ix_backfill_requests_pipeline", "pipeline_id", "number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipelines.id", ondelete="CASCADE")
    )
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default=BackfillStatus.PREVIEWED.value)
    business_date_from: Mapped[date] = mapped_column(Date)
    business_date_to: Mapped[date] = mapped_column(Date)
    rerun_succeeded: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(String(500))
    partition_count: Mapped[int] = mapped_column(Integer)
    run_count: Mapped[int] = mapped_column(Integer)
    skip_count: Mapped[int] = mapped_column(Integer)
    blocked_count: Mapped[int] = mapped_column(Integer)
    plan: Mapped[list] = mapped_column(JSON)
    affected_datasets: Mapped[list] = mapped_column(JSON)
    warnings: Mapped[list] = mapped_column(JSON)
    lineage_import_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("lineage_imports.id", ondelete="SET NULL")
    )
    plan_sha256: Mapped[str] = mapped_column(String(64))
    request_sha256: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class BackfillRun(Base):
    """The `backfill` pipeline run a started backfill created for one business date."""

    __tablename__ = "backfill_runs"
    __table_args__ = (UniqueConstraint("run_id"),)

    backfill_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("backfill_requests.id", ondelete="CASCADE"), primary_key=True
    )
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("pipeline_runs.id", ondelete="CASCADE")
    )
