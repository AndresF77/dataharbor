"""Failure incidents: `/v1/workspaces/{workspace_id}/incidents`.

Incidents are opened by the API itself, never by a client: when a run is
finished as `failed` (`POST …/pipelines/{id}/runs/{run_id}/finish`),
`record_failed_run` runs in the same transaction as the status change.

- No unresolved incident for the pipeline → a new `open` incident with the
  next per-workspace number.
- An `open` or `acknowledged` incident exists → the run joins it:
  `failure_count` + 1, `last_run_id`/`last_failed_at` move forward and the
  incident's `version` goes up. Its status does not change.
- Replaying the finish call changes nothing (the run is already finished and
  a run can be counted in one incident only).

The workspace row is locked while an incident is chosen or created, so two
failures finishing at once cannot open two incidents for one pipeline or
take the same number; the partial unique index backs this up.

People move an incident forward with the `version` they last read:
`POST …/incidents/{id}/acknowledge` (open → acknowledged) and
`POST …/incidents/{id}/resolve` (open or acknowledged → resolved; resolving
an open incident acknowledges it in the same step). Both need the engineer
role, lock the incident row and answer 409 with `details.reason`
`stale_version` (someone else changed it, including a new failure joining) or
`invalid_transition` (resolved incidents are final; a failure after that opens
a new incident). Viewers can list and read incidents. Run error summaries and task messages
come from the orchestrator (bounded to 500 characters, stored as text); the
log lines here carry ids and counts only.
"""

import base64
import binascii
import logging
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dataharbor_api.auth import WorkspaceAccess, get_session, require_role
from dataharbor_api.errors import ApiError
from dataharbor_api.models import (
    Incident,
    IncidentRun,
    IncidentStatus,
    Pipeline,
    PipelineRun,
    PipelineRunTask,
    Role,
    RunTrigger,
    TaskStatus,
    Workspace,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/incidents", tags=["incidents"])

MAX_DETAIL_RUNS = 100


class IncidentSummary(BaseModel):
    id: uuid.UUID
    number: int
    reference: str = Field(description="`INC-<number>`")
    status: IncidentStatus
    title: str
    pipeline_id: uuid.UUID
    pipeline_name: str
    failure_count: int
    first_run_id: uuid.UUID
    last_run_id: uuid.UUID
    first_failed_at: datetime
    last_failed_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    version: int


class IncidentPage(BaseModel):
    items: list[IncidentSummary]
    next_cursor: str | None


class FailedTask(BaseModel):
    task_id: str
    dataset_id: uuid.UUID | None
    message: str


class IncidentRunOut(BaseModel):
    run_id: uuid.UUID
    external_run_id: str
    trigger: RunTrigger
    business_date: date
    error_summary: str | None
    finished_at: datetime | None
    failed_tasks: list[FailedTask]


class IncidentOut(IncidentSummary):
    acknowledged_by_user_id: uuid.UUID | None
    resolved_by_user_id: uuid.UUID | None
    runs: list[IncidentRunOut] = Field(description=f"Newest first, at most {MAX_DETAIL_RUNS}")
    runs_truncated: bool


class IncidentChange(BaseModel):
    version: int = Field(ge=1, description="The incident version this change is based on")


# Which statuses each action may start from.
_ALLOWED_FROM = {
    IncidentStatus.ACKNOWLEDGED: {IncidentStatus.OPEN},
    IncidentStatus.RESOLVED: {IncidentStatus.OPEN, IncidentStatus.ACKNOWLEDGED},
}


def reference(number: int) -> str:
    return f"INC-{number}"


def encode_cursor(number: int) -> str:
    return base64.urlsafe_b64encode(f"inc|{number}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        prefix, number = raw.split("|")
        if prefix != "inc" or not number.isdigit():
            raise ValueError(raw)
        return int(number)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise HTTPException(422, "Invalid cursor") from None


def record_failed_run(session: Session, pipeline: Pipeline, run: PipelineRun) -> Incident:
    """Open an incident for a failed run, or add the run to the pipeline's unresolved one.

    Must be called in the transaction that marks the run `failed` (after
    `finished_at` is set); the caller commits.
    """
    assert run.finished_at is not None
    session.execute(
        select(Workspace.id).where(Workspace.id == pipeline.workspace_id).with_for_update()
    )
    incident = session.scalar(
        select(Incident)
        .where(
            Incident.pipeline_id == pipeline.id,
            Incident.status != IncidentStatus.RESOLVED.value,
        )
        .with_for_update()
    )
    if incident is None:
        last_number = session.scalar(
            select(func.max(Incident.number)).where(Incident.workspace_id == pipeline.workspace_id)
        )
        incident = Incident(
            workspace_id=pipeline.workspace_id,
            pipeline_id=pipeline.id,
            number=(last_number or 0) + 1,
            status=IncidentStatus.OPEN.value,
            title=f"{pipeline.name} failed",
            first_run_id=run.id,
            last_run_id=run.id,
            failure_count=1,
            first_failed_at=run.finished_at,
            last_failed_at=run.finished_at,
            version=1,
        )
        session.add(incident)
        session.flush()
        action = "opened"
    else:
        incident.failure_count += 1
        # Two failures can finish at nearly the same time and take the lock in
        # either order; the latest finish stays "last".
        if _naive(run.finished_at) >= _naive(incident.last_failed_at):
            incident.last_run_id = run.id
            incident.last_failed_at = run.finished_at
        incident.version += 1
        action = "joined"
    session.add(IncidentRun(run_id=run.id, incident_id=incident.id))
    session.flush()
    logger.info(
        "incident %s incident=%s number=%s pipeline=%s run=%s failures=%s",
        action, incident.id, incident.number, pipeline.id, run.id, incident.failure_count,
    )
    return incident


def _naive(value: datetime) -> datetime:
    """Comparable form: SQLite hands back naive UTC datetimes, PostgreSQL aware ones."""
    return value.replace(tzinfo=None) if value.tzinfo is not None else value


def incident_for_run(session: Session, run_id: uuid.UUID) -> uuid.UUID | None:
    return session.scalar(select(IncidentRun.incident_id).where(IncidentRun.run_id == run_id))


def _summary(incident: Incident, pipeline_name: str) -> dict:
    return {
        "id": incident.id,
        "number": incident.number,
        "reference": reference(incident.number),
        "status": IncidentStatus(incident.status),
        "title": incident.title,
        "pipeline_id": incident.pipeline_id,
        "pipeline_name": pipeline_name,
        "failure_count": incident.failure_count,
        "first_run_id": incident.first_run_id,
        "last_run_id": incident.last_run_id,
        "first_failed_at": incident.first_failed_at,
        "last_failed_at": incident.last_failed_at,
        "acknowledged_at": incident.acknowledged_at,
        "resolved_at": incident.resolved_at,
        "version": incident.version,
    }


def load_incident(
    session: Session, workspace_id: uuid.UUID, incident_id: uuid.UUID
) -> tuple[Incident, str]:
    row = session.execute(
        select(Incident, Pipeline.name)
        .join(Pipeline, Pipeline.id == Incident.pipeline_id)
        .where(Incident.id == incident_id, Incident.workspace_id == workspace_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Incident not found")
    return row[0], row[1]


@router.get("", response_model=IncidentPage)
def list_incidents(
    status: list[IncidentStatus] | None = Query(
        default=None, description="Repeat to combine; default: every status"
    ),
    pipeline_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=128),
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
) -> IncidentPage:
    """Incidents, newest number first; pass `next_cursor` back for more."""
    query = (
        select(Incident, Pipeline.name)
        .join(Pipeline, Pipeline.id == Incident.pipeline_id)
        .where(Incident.workspace_id == access.workspace.id)
    )
    if status:
        query = query.where(Incident.status.in_([s.value for s in status]))
    if pipeline_id is not None:
        query = query.where(Incident.pipeline_id == pipeline_id)
    if cursor is not None:
        query = query.where(Incident.number < decode_cursor(cursor))
    rows = session.execute(query.order_by(Incident.number.desc()).limit(limit + 1)).all()
    page = rows[:limit]
    items = [IncidentSummary(**_summary(incident, name)) for incident, name in page]
    next_cursor = encode_cursor(page[-1][0].number) if len(rows) > limit else None
    return IncidentPage(items=items, next_cursor=next_cursor)


@router.get("/{incident_id}", response_model=IncidentOut)
def get_incident(
    incident_id: uuid.UUID,
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
) -> IncidentOut:
    """One incident with its failed runs (newest business date first) and their failed tasks."""
    incident, pipeline_name = load_incident(session, access.workspace.id, incident_id)
    return _detail(session, incident, pipeline_name)


def _detail(session: Session, incident: Incident, pipeline_name: str) -> IncidentOut:
    runs = session.scalars(
        select(PipelineRun)
        .join(IncidentRun, IncidentRun.run_id == PipelineRun.id)
        .where(IncidentRun.incident_id == incident.id)
        .order_by(
            PipelineRun.business_date.desc(), PipelineRun.finished_at.desc(), PipelineRun.id
        )
        .limit(MAX_DETAIL_RUNS + 1)
    ).all()
    shown = runs[:MAX_DETAIL_RUNS]
    failed: dict[uuid.UUID, list[FailedTask]] = {run.id: [] for run in shown}
    if shown:
        tasks = session.scalars(
            select(PipelineRunTask)
            .where(
                PipelineRunTask.run_id.in_(list(failed)),
                PipelineRunTask.status == TaskStatus.FAILED.value,
            )
            .order_by(PipelineRunTask.recorded_at, PipelineRunTask.task_id)
        ).all()
        for task in tasks:
            failed[task.run_id].append(
                FailedTask(task_id=task.task_id, dataset_id=task.dataset_id, message=task.message)
            )
    return IncidentOut(
        **_summary(incident, pipeline_name),
        acknowledged_by_user_id=incident.acknowledged_by_user_id,
        resolved_by_user_id=incident.resolved_by_user_id,
        runs=[
            IncidentRunOut(
                run_id=run.id,
                external_run_id=run.external_run_id,
                trigger=RunTrigger(run.trigger),
                business_date=run.business_date,
                error_summary=run.error_summary,
                finished_at=run.finished_at,
                failed_tasks=failed[run.id],
            )
            for run in shown
        ],
        runs_truncated=len(runs) > MAX_DETAIL_RUNS,
    )


def _change_status(
    session: Session,
    access: WorkspaceAccess,
    incident_id: uuid.UUID,
    body: IncidentChange,
    target: IncidentStatus,
) -> IncidentOut:
    row = session.execute(
        select(Incident, Pipeline.name)
        .join(Pipeline, Pipeline.id == Incident.pipeline_id)
        .where(Incident.id == incident_id, Incident.workspace_id == access.workspace.id)
        .with_for_update(of=Incident)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Incident not found")
    incident, pipeline_name = row
    current = IncidentStatus(incident.status)
    if body.version != incident.version:
        raise ApiError(
            409,
            f"Incident was changed by someone else (current version {incident.version})",
            {"reason": "stale_version", "status": current.value,
             "current_version": incident.version},
        )
    if current not in _ALLOWED_FROM[target]:
        raise ApiError(
            409,
            f"An incident that is {current.value} cannot become {target.value}",
            {"reason": "invalid_transition", "status": current.value,
             "current_version": incident.version},
        )
    now = datetime.now(timezone.utc)
    if incident.acknowledged_at is None:
        incident.acknowledged_at = now
        incident.acknowledged_by_user_id = access.user.id
    if target is IncidentStatus.RESOLVED:
        incident.resolved_at = now
        incident.resolved_by_user_id = access.user.id
    incident.status = target.value
    incident.version += 1
    session.commit()
    # Read back, so the response shows timestamps exactly as later reads do.
    session.refresh(incident)
    logger.info(
        "incident %s incident=%s number=%s user=%s version=%s",
        target.value, incident.id, incident.number, access.user.id, incident.version,
    )
    return _detail(session, incident, pipeline_name)


@router.post("/{incident_id}/acknowledge", response_model=IncidentOut)
def acknowledge_incident(
    incident_id: uuid.UUID,
    body: IncidentChange,
    access: WorkspaceAccess = Depends(require_role(Role.ENGINEER)),
    session: Session = Depends(get_session),
) -> IncidentOut:
    """Someone is looking at it: `open` → `acknowledged`. Later failures still join it."""
    return _change_status(session, access, incident_id, body, IncidentStatus.ACKNOWLEDGED)


@router.post("/{incident_id}/resolve", response_model=IncidentOut)
def resolve_incident(
    incident_id: uuid.UUID,
    body: IncidentChange,
    access: WorkspaceAccess = Depends(require_role(Role.ENGINEER)),
    session: Session = Depends(get_session),
) -> IncidentOut:
    """Fixed: `open`/`acknowledged` → `resolved` (final). The next failure opens a new incident."""
    return _change_status(session, access, incident_id, body, IncidentStatus.RESOLVED)
