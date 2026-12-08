"""Backfills: `/v1/workspaces/{workspace_id}/backfills`.

Before a pipeline re-runs a range of business dates, an engineer asks for a
preview (`POST …/backfills/preview`) and reviews what it would do. Nothing
runs and no run changes: the preview is computed from the run history and
stored as a `BF-n` request so it can be read back and reviewed later.
`POST …/backfills/{id}/start` then runs it (see "Starting" below).

For every business date in the inclusive range (at most 92, none in the
future, UTC) the runs of that date decide: a run still in progress blocks
the date, otherwise the run that finished last counts:

| Deciding run | Action | Reason |
|---|---|---|
| none | `run` | `never_run` |
| `failed` | `run` | `last_run_failed` |
| `succeeded` | `skip`, or `run` with `rerun_succeeded` | `already_succeeded` / `rerun_requested` |
| `running` | `blocked` | `run_in_progress` |

Each date also shows how many runs it has had and how many files are landed
for it in the datasets the pipeline has reported writing. The affected
datasets are those written datasets (distance 0) plus everything downstream
of them in the current lineage import, with distances. The preview names the
pipeline's unresolved incident, if any, and lists warnings
(`blocked_dates`, `nothing_to_run`, `no_written_datasets`, `no_lineage`).

`plan_sha256` is the SHA-256 of the per-date decisions (date, action,
reason, deciding run id), so a reviewer can tell whether the run history moved
since the preview was taken.

An `Idempotency-Key` header (printable ASCII, ≤128) makes a retried preview
safe: the same key with the same body from the same user returns the stored
request (`200`, `Idempotent-Replayed: true`) even if runs changed meanwhile;
the same key with another body is `409` with `details.reason`
`idempotency_key_reused`. Previews need the engineer role; viewers can list
and read them. Log lines carry ids and counts, never the free-text reason.

Starting: `POST …/backfills/{id}/start` with the preview's `plan_sha256`
(engineer). Under a lock on the pipeline row the plan is computed again from
the current runs; if its digest differs the start is refused (`409`
`plan_changed` with the dates that changed) and nothing is created. Otherwise
one `running` pipeline run with trigger `backfill` and the orchestrator run id
`backfill__BF-<n>__<date>` is created per `run` date, linked in
`backfill_runs`, and the backfill becomes `started`, all in one transaction.
The orchestrator (`python -m dataharbor_worker backfill`) starts those run
ids again, which returns the existing runs, so a retried or repeated worker
never runs a date twice. Starting again with the same digest returns the
backfill unchanged (`Idempotent-Replayed: true`); another digest is `409`
`stale_preview`; a preview without `run` dates is `409` `nothing_to_run`.
The detail lists the backfill's runs with their current status and counts
them in `progress`. Failed backfill runs open or join incidents like any run.
"""

import base64
import binascii
import hashlib
import json
import logging
import uuid
from collections import deque
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from dataharbor_api.auth import WorkspaceAccess, get_session, require_role
from dataharbor_api.errors import ApiError
from dataharbor_api.incidents import reference as incident_reference
from dataharbor_api.lineage import current_import
from dataharbor_api.models import (
    BackfillRequest,
    BackfillRun,
    BackfillStatus,
    Dataset,
    Incident,
    IncidentStatus,
    LandedFile,
    LineageEdge,
    Pipeline,
    PipelineRun,
    PipelineRunTask,
    Role,
    RunStatus,
    RunTrigger,
    Workspace,
)
from dataharbor_api.pipelines import load_pipeline

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/backfills", tags=["backfills"])

MAX_PARTITIONS = 92
IDEMPOTENCY_KEY_PATTERN = r"^[\x21-\x7e]{1,128}$"


class BackfillPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline_id: uuid.UUID
    business_date_from: date = Field(description="Inclusive")
    business_date_to: date = Field(description="Inclusive; not after today (UTC)")
    rerun_succeeded: bool = Field(
        default=False, description="Also run dates whose deciding run succeeded"
    )
    reason: str = Field(min_length=1, max_length=500, description="Why the dates need a backfill")

    @field_validator("reason")
    @classmethod
    def reason_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reason must not be blank")
        return value


class LatestRun(BaseModel):
    id: uuid.UUID
    external_run_id: str
    trigger: RunTrigger
    status: RunStatus


class PartitionPlan(BaseModel):
    business_date: date
    action: str = Field(description="`run`, `skip` or `blocked`")
    reason: str = Field(
        description="`never_run`, `last_run_failed`, `already_succeeded`, `rerun_requested` "
        "or `run_in_progress`"
    )
    latest_run: LatestRun | None
    previous_run_count: int
    landed_file_count: int


class AffectedDataset(BaseModel):
    dataset_id: uuid.UUID
    name: str
    layer: str
    distance: int = Field(description="0 = written by the pipeline; n = n steps downstream")


class OpenIncident(BaseModel):
    id: uuid.UUID
    reference: str
    status: IncidentStatus


class BackfillStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$", description="The `plan_sha256` of the preview that was reviewed"
    )


class BackfillRunOut(BaseModel):
    business_date: date
    run_id: uuid.UUID
    external_run_id: str
    status: RunStatus
    finished_at: datetime | None


class BackfillProgress(BaseModel):
    running: int
    succeeded: int
    failed: int


class BackfillCounts(BaseModel):
    partitions: int
    run: int
    skip: int
    blocked: int


class BackfillSummary(BaseModel):
    id: uuid.UUID
    number: int
    reference: str
    status: BackfillStatus
    pipeline_id: uuid.UUID
    pipeline_name: str
    business_date_from: date
    business_date_to: date
    rerun_succeeded: bool
    counts: BackfillCounts
    requested_by_user_id: uuid.UUID | None
    created_at: datetime


class BackfillOut(BackfillSummary):
    reason: str
    plan: list[PartitionPlan]
    affected_datasets: list[AffectedDataset]
    lineage_import_id: uuid.UUID | None
    open_incident: OpenIncident | None
    warnings: list[str]
    plan_sha256: str
    started_at: datetime | None
    started_by_user_id: uuid.UUID | None
    runs: list[BackfillRunOut] = Field(description="One `backfill` run per `run` date once started")
    progress: BackfillProgress | None = Field(description="Run outcomes; null until started")


class BackfillPage(BaseModel):
    items: list[BackfillSummary]
    next_cursor: str | None


def reference(number: int) -> str:
    return f"BF-{number}"


def _encode_cursor(number: int) -> str:
    return base64.urlsafe_b64encode(f"bf|{number}".encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        prefix, number = raw.split("|")
        if prefix != "bf" or not number.isdigit():
            raise ValueError(raw)
        return int(number)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise HTTPException(422, "Invalid cursor") from None


def _sha256(value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def request_digest(body: BackfillPreviewIn) -> str:
    return _sha256(
        {
            "pipeline_id": str(body.pipeline_id),
            "from": body.business_date_from.isoformat(),
            "to": body.business_date_to.isoformat(),
            "rerun_succeeded": body.rerun_succeeded,
            "reason": body.reason,
        }
    )


def plan_digest(pipeline_id: uuid.UUID, plan: list[dict]) -> str:
    """Digest of the per-date decisions; equal digests mean the same plan."""
    return _sha256(
        {
            "pipeline_id": str(pipeline_id),
            "dates": [
                [
                    p["business_date"],
                    p["action"],
                    p["reason"],
                    p["latest_run"]["id"] if p["latest_run"] else None,
                ]
                for p in plan
            ],
        }
    )


def decide(latest_status: str | None, rerun_succeeded: bool) -> tuple[str, str]:
    """(action, reason) for one business date given the status of its deciding run."""
    if latest_status is None:
        return "run", "never_run"
    if latest_status == RunStatus.FAILED.value:
        return "run", "last_run_failed"
    if latest_status == RunStatus.RUNNING.value:
        return "blocked", "run_in_progress"
    if rerun_succeeded:
        return "run", "rerun_requested"
    return "skip", "already_succeeded"


def _deciding_run(runs: list[PipelineRun]) -> PipelineRun | None:
    """A run still in progress, else the run that finished last.

    Finish times are set by the API to the microsecond; start times come from
    the database clock, which SQLite keeps to the second.
    """
    running = [r for r in runs if r.status == RunStatus.RUNNING.value]
    if running:
        return running[-1]
    if not runs:
        return None
    return max(runs, key=lambda r: (_naive(r.finished_at), str(r.id)))


def _naive(value: datetime | None) -> datetime:
    if value is None:  # only running runs have no finish time
        return datetime.min
    return value.replace(tzinfo=None) if value.tzinfo is not None else value


def _business_dates(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def _validate_range(body: BackfillPreviewIn) -> list[date]:
    if body.business_date_from > body.business_date_to:
        raise HTTPException(422, "business_date_from is after business_date_to")
    if body.business_date_to > datetime.now(timezone.utc).date():
        raise HTTPException(
            422, "business_date_to is in the future; only past dates can be backfilled"
        )
    days = (body.business_date_to - body.business_date_from).days + 1
    if days > MAX_PARTITIONS:
        raise HTTPException(
            422, f"A backfill covers at most {MAX_PARTITIONS} business dates; this range has {days}"
        )
    return _business_dates(body.business_date_from, body.business_date_to)


def _build_plan(
    session: Session, pipeline: Pipeline, dates: list[date], rerun_succeeded: bool,
    written: list[uuid.UUID],
) -> list[dict]:
    runs = session.scalars(
        select(PipelineRun)
        .where(
            PipelineRun.pipeline_id == pipeline.id,
            PipelineRun.business_date >= dates[0],
            PipelineRun.business_date <= dates[-1],
        )
        .order_by(PipelineRun.business_date, PipelineRun.started_at, PipelineRun.id)
    ).all()
    by_date: dict[date, list[PipelineRun]] = {}
    for run in runs:
        by_date.setdefault(run.business_date, []).append(run)

    landed: dict[date, int] = {}
    if written:
        landed = dict(
            session.execute(
                select(LandedFile.business_date, func.count())
                .where(
                    LandedFile.dataset_id.in_(written),
                    LandedFile.business_date >= dates[0],
                    LandedFile.business_date <= dates[-1],
                )
                .group_by(LandedFile.business_date)
            ).tuples().all()
        )

    plan = []
    for day in dates:
        day_runs = by_date.get(day, [])
        latest = _deciding_run(day_runs)
        action, reason = decide(latest.status if latest else None, rerun_succeeded)
        plan.append(
            {
                "business_date": day.isoformat(),
                "action": action,
                "reason": reason,
                "latest_run": (
                    {
                        "id": str(latest.id),
                        "external_run_id": latest.external_run_id,
                        "trigger": latest.trigger,
                        "status": latest.status,
                    }
                    if latest
                    else None
                ),
                "previous_run_count": len(day_runs),
                "landed_file_count": landed.get(day, 0),
            }
        )
    return plan


def _written_datasets(session: Session, pipeline: Pipeline) -> list[uuid.UUID]:
    """Datasets the pipeline's runs have reported a task for (observed, not guessed)."""
    return [
        dataset_id
        for dataset_id in session.scalars(
            select(PipelineRunTask.dataset_id)
            .join(PipelineRun, PipelineRun.id == PipelineRunTask.run_id)
            .join(Dataset, Dataset.id == PipelineRunTask.dataset_id)
            .where(
                PipelineRun.pipeline_id == pipeline.id,
                Dataset.workspace_id == pipeline.workspace_id,
            )
            .distinct()
        )
        if dataset_id is not None
    ]


def _affected(
    session: Session, workspace_id: uuid.UUID, written: list[uuid.UUID]
) -> tuple[list[dict], uuid.UUID | None]:
    distance = {dataset_id: 0 for dataset_id in written}
    lineage = current_import(session, workspace_id)
    if lineage is not None and written:
        downstream: dict[uuid.UUID, list[uuid.UUID]] = {}
        for up, down in session.execute(
            select(LineageEdge.upstream_dataset_id, LineageEdge.downstream_dataset_id).where(
                LineageEdge.import_id == lineage.id
            )
        ).all():
            downstream.setdefault(up, []).append(down)
        queue = deque(written)
        while queue:
            node = queue.popleft()
            for other in downstream.get(node, []):
                if other not in distance:
                    distance[other] = distance[node] + 1
                    queue.append(other)
    datasets = {}
    if distance:
        datasets = {
            d.id: d
            for d in session.scalars(
                select(Dataset).where(
                    Dataset.workspace_id == workspace_id, Dataset.id.in_(list(distance))
                )
            ).all()
        }
    affected = sorted(
        (
            {
                "dataset_id": str(d.id),
                "name": d.name,
                "layer": d.layer,
                "distance": distance[d.id],
            }
            for d in datasets.values()
        ),
        key=lambda a: (a["distance"], a["name"]),
    )
    return affected, lineage.id if lineage is not None else None


def _warnings(
    plan: list[dict], written: list[uuid.UUID], lineage_id: uuid.UUID | None
) -> list[str]:
    warnings = []
    if any(p["action"] == "blocked" for p in plan):
        warnings.append("blocked_dates")
    if not any(p["action"] == "run" for p in plan):
        warnings.append("nothing_to_run")
    if not written:
        warnings.append("no_written_datasets")
    elif lineage_id is None:
        warnings.append("no_lineage")
    return warnings


def _open_incident(session: Session, pipeline_id: uuid.UUID) -> OpenIncident | None:
    incident = session.scalar(
        select(Incident).where(
            Incident.pipeline_id == pipeline_id,
            Incident.status != IncidentStatus.RESOLVED.value,
        )
    )
    if incident is None:
        return None
    return OpenIncident(
        id=incident.id,
        reference=incident_reference(incident.number),
        status=IncidentStatus(incident.status),
    )


def _summary(row: BackfillRequest, pipeline_name: str) -> dict:
    return {
        "id": row.id,
        "number": row.number,
        "reference": reference(row.number),
        "status": BackfillStatus(row.status),
        "pipeline_id": row.pipeline_id,
        "pipeline_name": pipeline_name,
        "business_date_from": row.business_date_from,
        "business_date_to": row.business_date_to,
        "rerun_succeeded": row.rerun_succeeded,
        "counts": BackfillCounts(
            partitions=row.partition_count,
            run=row.run_count,
            skip=row.skip_count,
            blocked=row.blocked_count,
        ),
        "requested_by_user_id": row.requested_by_user_id,
        "created_at": row.created_at,
    }


def external_run_id(number: int, day: date) -> str:
    """The orchestrator run id of a backfill's run for one date; the worker starts it again."""
    return f"backfill__{reference(number)}__{day.isoformat()}"


def _runs(session: Session, row: BackfillRequest) -> list[BackfillRunOut]:
    rows = session.execute(
        select(BackfillRun.business_date, PipelineRun)
        .join(PipelineRun, PipelineRun.id == BackfillRun.run_id)
        .where(BackfillRun.backfill_id == row.id)
        .order_by(BackfillRun.business_date)
    ).all()
    return [
        BackfillRunOut(
            business_date=day,
            run_id=run.id,
            external_run_id=run.external_run_id,
            status=RunStatus(run.status),
            finished_at=run.finished_at,
        )
        for day, run in rows
    ]


def _detail(session: Session, row: BackfillRequest, pipeline_name: str) -> BackfillOut:
    runs = _runs(session, row)
    progress = None
    if row.status == BackfillStatus.STARTED.value:
        statuses = [r.status for r in runs]
        progress = BackfillProgress(
            running=statuses.count(RunStatus.RUNNING),
            succeeded=statuses.count(RunStatus.SUCCEEDED),
            failed=statuses.count(RunStatus.FAILED),
        )
    return BackfillOut(
        **_summary(row, pipeline_name),
        reason=row.reason,
        plan=[PartitionPlan(**p) for p in row.plan],
        affected_datasets=[AffectedDataset(**a) for a in row.affected_datasets],
        lineage_import_id=row.lineage_import_id,
        open_incident=_open_incident(session, row.pipeline_id),
        warnings=list(row.warnings),
        plan_sha256=row.plan_sha256,
        started_at=row.started_at,
        started_by_user_id=row.started_by_user_id,
        runs=runs,
        progress=progress,
    )


def _by_key(session: Session, access: WorkspaceAccess, key: str) -> BackfillRequest | None:
    return session.scalar(
        select(BackfillRequest).where(
            BackfillRequest.workspace_id == access.workspace.id,
            BackfillRequest.requested_by_user_id == access.user.id,
            BackfillRequest.idempotency_key == key,
        )
    )


@router.post("/preview", response_model=BackfillOut, status_code=201)
def preview_backfill(
    body: BackfillPreviewIn,
    response: Response,
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", pattern=IDEMPOTENCY_KEY_PATTERN
    ),
    access: WorkspaceAccess = Depends(require_role(Role.ENGINEER)),
    session: Session = Depends(get_session),
) -> BackfillOut:
    """Compute and store what a backfill of the date range would do. Nothing is run."""
    digest = request_digest(body)
    pipeline = load_pipeline(session, access.workspace.id, body.pipeline_id)

    def replay(row: BackfillRequest) -> BackfillOut:
        if row.request_sha256 != digest:
            raise ApiError(
                409,
                "This Idempotency-Key was already used for a different preview",
                {"reason": "idempotency_key_reused", "backfill_id": str(row.id)},
            )
        response.status_code = 200
        response.headers["Idempotent-Replayed"] = "true"
        return _detail(session, row, pipeline.name)

    if idempotency_key is not None:
        existing = _by_key(session, access, idempotency_key)
        if existing is not None:
            return replay(existing)

    dates = _validate_range(body)
    written = _written_datasets(session, pipeline)
    plan = _build_plan(session, pipeline, dates, body.rerun_succeeded, written)
    affected, lineage_id = _affected(session, access.workspace.id, written)
    actions = [p["action"] for p in plan]

    # The workspace row lock serialises numbering, as for incidents.
    session.execute(
        select(Workspace.id).where(Workspace.id == access.workspace.id).with_for_update()
    )
    last_number = session.scalar(
        select(func.max(BackfillRequest.number)).where(
            BackfillRequest.workspace_id == access.workspace.id
        )
    )
    row = BackfillRequest(
        workspace_id=access.workspace.id,
        pipeline_id=pipeline.id,
        number=(last_number or 0) + 1,
        status=BackfillStatus.PREVIEWED.value,
        business_date_from=body.business_date_from,
        business_date_to=body.business_date_to,
        rerun_succeeded=body.rerun_succeeded,
        reason=body.reason,
        partition_count=len(plan),
        run_count=actions.count("run"),
        skip_count=actions.count("skip"),
        blocked_count=actions.count("blocked"),
        plan=plan,
        affected_datasets=affected,
        warnings=_warnings(plan, written, lineage_id),
        lineage_import_id=lineage_id,
        plan_sha256=plan_digest(pipeline.id, plan),
        request_sha256=digest,
        idempotency_key=idempotency_key,
        requested_by_user_id=access.user.id,
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        # The same key arrived twice at once; the first insert wins.
        session.rollback()
        existing = _by_key(session, access, idempotency_key) if idempotency_key else None
        if existing is None:
            raise
        return replay(existing)
    session.refresh(row)
    logger.info(
        "backfill previewed backfill=%s number=%s pipeline=%s dates=%s run=%s skip=%s blocked=%s",
        row.id, row.number, pipeline.id, row.partition_count, row.run_count, row.skip_count,
        row.blocked_count,
    )
    return _detail(session, row, pipeline.name)


@router.get("", response_model=BackfillPage)
def list_backfills(
    pipeline_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=128),
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
) -> BackfillPage:
    """Backfill requests, newest first; pass `next_cursor` back for more."""
    query = (
        select(BackfillRequest, Pipeline.name)
        .join(Pipeline, Pipeline.id == BackfillRequest.pipeline_id)
        .where(BackfillRequest.workspace_id == access.workspace.id)
    )
    if pipeline_id is not None:
        query = query.where(BackfillRequest.pipeline_id == pipeline_id)
    if cursor is not None:
        query = query.where(BackfillRequest.number < _decode_cursor(cursor))
    rows = session.execute(query.order_by(BackfillRequest.number.desc()).limit(limit + 1)).all()
    page = rows[:limit]
    return BackfillPage(
        items=[BackfillSummary(**_summary(row, name)) for row, name in page],
        next_cursor=_encode_cursor(page[-1][0].number) if len(rows) > limit else None,
    )


@router.get("/{backfill_id}", response_model=BackfillOut)
def get_backfill(
    backfill_id: uuid.UUID,
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
) -> BackfillOut:
    row = session.execute(
        select(BackfillRequest, Pipeline.name)
        .join(Pipeline, Pipeline.id == BackfillRequest.pipeline_id)
        .where(
            BackfillRequest.id == backfill_id,
            BackfillRequest.workspace_id == access.workspace.id,
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Backfill not found")
    return _detail(session, row[0], row[1])


def _load_backfill(
    session: Session, workspace_id: uuid.UUID, backfill_id: uuid.UUID, *, lock: bool = False
) -> BackfillRequest:
    query = select(BackfillRequest).where(
        BackfillRequest.id == backfill_id, BackfillRequest.workspace_id == workspace_id
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = session.scalar(query)
    if row is None:
        raise HTTPException(404, "Backfill not found")
    return row


@router.post("/{backfill_id}/start", response_model=BackfillOut)
def start_backfill(
    backfill_id: uuid.UUID,
    body: BackfillStartIn,
    response: Response,
    access: WorkspaceAccess = Depends(require_role(Role.ENGINEER)),
    session: Session = Depends(get_session),
) -> BackfillOut:
    """Create one `backfill` run per `run` date of the reviewed preview, exactly once.

    The plan is computed again under a lock on the pipeline row; it must still
    have the digest of the preview (`plan_changed` otherwise), so nothing runs
    that was not reviewed. Starting an already started backfill with the same
    digest returns it unchanged (`Idempotent-Replayed: true`).
    """
    row = _load_backfill(session, access.workspace.id, backfill_id)
    # Pipeline row first, then the backfill: every start of this pipeline queues
    # here, so two backfills over the same dates cannot both create runs.
    pipeline = session.scalar(
        select(Pipeline).where(Pipeline.id == row.pipeline_id).with_for_update()
    )
    assert pipeline is not None, "backfills reference their pipeline by foreign key"
    row = _load_backfill(session, access.workspace.id, backfill_id, lock=True)

    if body.plan_sha256 != row.plan_sha256:
        raise ApiError(
            409,
            "This is not the plan of the preview; read the backfill again and review it",
            {"reason": "stale_preview", "plan_sha256": row.plan_sha256},
        )
    if row.status == BackfillStatus.STARTED.value:
        session.rollback()
        response.headers["Idempotent-Replayed"] = "true"
        return _detail(session, row, pipeline.name)
    if row.run_count == 0:
        raise ApiError(409, "The preview has no dates to run", {"reason": "nothing_to_run"})

    dates = _business_dates(row.business_date_from, row.business_date_to)
    written = _written_datasets(session, pipeline)
    plan = _build_plan(session, pipeline, dates, row.rerun_succeeded, written)
    current = plan_digest(pipeline.id, plan)
    if current != row.plan_sha256:
        session.rollback()
        changed = [
            new["business_date"]
            for old, new in zip(row.plan, plan, strict=True)
            if (old["action"], old["reason"], (old["latest_run"] or {}).get("id"))
            != (new["action"], new["reason"], (new["latest_run"] or {}).get("id"))
        ]
        raise ApiError(
            409,
            "The run history changed since the preview; preview the dates again",
            {"reason": "plan_changed", "current_plan_sha256": current, "changed_dates": changed},
        )

    try:
        for entry in plan:
            if entry["action"] != "run":
                continue
            day = date.fromisoformat(entry["business_date"])
            run = PipelineRun(
                pipeline_id=pipeline.id,
                external_run_id=external_run_id(row.number, day),
                trigger=RunTrigger.BACKFILL.value,
                business_date=day,
                status=RunStatus.RUNNING.value,
                started_by_user_id=access.user.id,
            )
            session.add(run)
            session.flush()
            session.add(BackfillRun(backfill_id=row.id, business_date=day, run_id=run.id))
        row.status = BackfillStatus.STARTED.value
        row.started_at = datetime.now(timezone.utc)
        row.started_by_user_id = access.user.id
        session.commit()
    except IntegrityError:
        # A run id of this backfill was already used outside it; nothing is kept.
        session.rollback()
        raise ApiError(
            409,
            "A run with one of this backfill's run ids already exists",
            {"reason": "run_id_taken"},
        ) from None
    session.refresh(row)
    logger.info(
        "backfill started backfill=%s number=%s pipeline=%s runs=%s",
        row.id, row.number, pipeline.id, row.run_count,
    )
    return _detail(session, row, pipeline.name)
