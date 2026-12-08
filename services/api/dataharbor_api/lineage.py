"""Dataset lineage from dbt manifests.

Routes (viewers read, engineers import):

- `POST /v1/workspaces/{ws}/lineage/imports` — the raw body is a dbt
  `manifest.json` (≤ 20 MiB). Its relations are matched to registered
  datasets by name (see `lineage_manifest`), declared dependencies between
  matched datasets become edges, and the import becomes the current lineage.
  `201` for a new import; `200` with `replayed: true` when the manifest and
  its matches equal the current import. Unusable manifests → `422`.
- `GET /v1/workspaces/{ws}/lineage/imports` — import history, newest first.
- `GET /v1/workspaces/{ws}/lineage` — the current graph: matched datasets and edges.
- `GET /v1/workspaces/{ws}/datasets/{id}/lineage?direction=&depth=` — the
  datasets upstream and/or downstream of one dataset, with their distance.

Relations without a registered dataset are reported as `unmatched`; edges
touching them are not stored, so lineage only links datasets the workspace
knows, through dependencies the manifest declares.
"""

import enum
import logging
import uuid
from collections import deque
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from dataharbor_api.auth import WorkspaceAccess, get_session, require_role
from dataharbor_api.contracts import read_body
from dataharbor_api.datasets import load_dataset
from dataharbor_api.lineage_manifest import ManifestError, ManifestGraph, parse_manifest
from dataharbor_api.models import Dataset, LineageEdge, LineageImport, Role, Workspace

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/workspaces/{workspace_id}", tags=["lineage"])

MAX_MANIFEST_BYTES = 20 * 1024 * 1024


class RelationOut(BaseModel):
    unique_id: str
    resource_type: str
    dataset_name: str


class ImportOut(BaseModel):
    id: uuid.UUID
    sequence: int
    manifest_sha256: str
    schema_version: int
    dbt_version: str
    project_name: str
    generated_at: datetime | None
    node_count: int = Field(description="Relations: models, seeds, snapshots and sources")
    matched_count: int = Field(description="Relations with a registered dataset of the same name")
    edge_count: int
    unmatched: list[RelationOut]
    imported_by_user_id: uuid.UUID | None
    created_at: datetime
    replayed: bool | None = None


class ImportPage(BaseModel):
    items: list[ImportOut]


class NodeOut(BaseModel):
    dataset_id: uuid.UUID
    name: str
    layer: str
    dbt_unique_id: str


class EdgeOut(BaseModel):
    upstream_dataset_id: uuid.UUID
    downstream_dataset_id: uuid.UUID


class GraphOut(BaseModel):
    current_import: ImportOut | None
    nodes: list[NodeOut]
    edges: list[EdgeOut]


class Direction(str, enum.Enum):
    UPSTREAM = "upstream"
    DOWNSTREAM = "downstream"
    BOTH = "both"


class RelatedOut(BaseModel):
    dataset_id: uuid.UUID
    name: str
    layer: str
    distance: int = Field(description="Number of edges from the requested dataset")


class DatasetLineageOut(BaseModel):
    dataset_id: uuid.UUID
    current_import_id: uuid.UUID | None
    in_manifest: bool
    direction: Direction
    depth: int
    upstream: list[RelatedOut]
    downstream: list[RelatedOut]
    edges: list[EdgeOut]
    truncated: bool = Field(description="More datasets lie beyond `depth`")


async def read_manifest(request: Request) -> bytes:
    return await read_body(request, MAX_MANIFEST_BYTES, "manifest")


def _out(row: LineageImport, replayed: bool | None = None) -> ImportOut:
    return ImportOut(
        id=row.id,
        sequence=row.sequence,
        manifest_sha256=row.manifest_sha256,
        schema_version=row.schema_version,
        dbt_version=row.dbt_version,
        project_name=row.project_name,
        generated_at=row.generated_at,
        node_count=row.node_count,
        matched_count=row.matched_count,
        edge_count=row.edge_count,
        unmatched=[
            RelationOut(**{k: n[k] for k in ("unique_id", "resource_type", "dataset_name")})
            for n in row.nodes
            if n["dataset_id"] is None
        ],
        imported_by_user_id=row.imported_by_user_id,
        created_at=row.created_at,
        replayed=replayed,
    )


def current_import(session: Session, workspace_id: uuid.UUID) -> LineageImport | None:
    return session.scalar(
        select(LineageImport)
        .where(LineageImport.workspace_id == workspace_id)
        .order_by(LineageImport.sequence.desc())
        .limit(1)
    )


def _match(session: Session, workspace_id: uuid.UUID, graph: ManifestGraph) -> list[dict]:
    names = [r.dataset_name for r in graph.relations]
    ids: dict[str, uuid.UUID] = {}
    if names:
        ids = dict(
            session.execute(
                select(Dataset.name, Dataset.id).where(
                    Dataset.workspace_id == workspace_id, Dataset.name.in_(names)
                )
            ).tuples().all()
        )
    return [
        {
            "unique_id": r.unique_id,
            "resource_type": r.resource_type,
            "dataset_name": r.dataset_name,
            "dataset_id": str(ids[r.dataset_name]) if r.dataset_name in ids else None,
        }
        for r in graph.relations
    ]


@router.post("/lineage/imports", response_model=ImportOut, status_code=201)
def import_manifest(
    response: Response,
    access: WorkspaceAccess = Depends(require_role(Role.ENGINEER)),
    data: bytes = Depends(read_manifest),
    session: Session = Depends(get_session),
) -> ImportOut:
    """Import a dbt `manifest.json` (raw request body) as the workspace's current lineage."""
    try:
        graph = parse_manifest(data)
    except ManifestError as exc:
        raise HTTPException(422, str(exc)) from None

    # Serialise imports per workspace on PostgreSQL; the unique sequence covers SQLite.
    session.scalar(
        select(Workspace.id).where(Workspace.id == access.workspace.id).with_for_update()
    )
    nodes = _match(session, access.workspace.id, graph)
    current = current_import(session, access.workspace.id)
    if current is not None and current.manifest_sha256 == graph.sha256 and current.nodes == nodes:
        response.status_code = 200
        return _out(current, replayed=True)

    dataset_of = {n["unique_id"]: n["dataset_id"] for n in nodes}
    edges = [
        (up, down)
        for up, down in graph.edges
        if dataset_of[up] is not None and dataset_of[down] is not None
    ]
    sequence = (
        session.scalar(
            select(func.max(LineageImport.sequence)).where(
                LineageImport.workspace_id == access.workspace.id
            )
        )
        or 0
    ) + 1
    row = LineageImport(
        workspace_id=access.workspace.id,
        sequence=sequence,
        manifest_sha256=graph.sha256,
        schema_version=graph.schema_version,
        dbt_version=graph.dbt_version,
        project_name=graph.project_name,
        generated_at=graph.generated_at,
        node_count=len(nodes),
        matched_count=sum(1 for n in nodes if n["dataset_id"] is not None),
        edge_count=len(edges),
        nodes=nodes,
        imported_by_user_id=access.user.id,
    )
    session.add(row)
    session.flush()
    session.add_all(
        LineageEdge(
            import_id=row.id,
            upstream_dataset_id=uuid.UUID(dataset_of[up]),
            downstream_dataset_id=uuid.UUID(dataset_of[down]),
            upstream_node=up,
            downstream_node=down,
        )
        for up, down in edges
    )
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Another lineage import finished first; retry") from None
    session.refresh(row)
    logger.info(
        "lineage import %s workspace=%s sha256=%s relations=%d matched=%d edges=%d",
        row.id, access.workspace.id, row.manifest_sha256, row.node_count, row.matched_count,
        row.edge_count,
    )
    return _out(row)


@router.get("/lineage/imports", response_model=ImportPage)
def list_imports(
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
    limit: int = Query(default=20, ge=1, le=100),
) -> ImportPage:
    rows = session.scalars(
        select(LineageImport)
        .where(LineageImport.workspace_id == access.workspace.id)
        .order_by(LineageImport.sequence.desc())
        .limit(limit)
    ).all()
    return ImportPage(items=[_out(r) for r in rows])


def _edges(session: Session, row: LineageImport) -> list[tuple[uuid.UUID, uuid.UUID]]:
    return [
        (up, down)
        for up, down in session.execute(
            select(LineageEdge.upstream_dataset_id, LineageEdge.downstream_dataset_id)
            .where(LineageEdge.import_id == row.id)
            .order_by(LineageEdge.upstream_node, LineageEdge.downstream_node)
        ).all()
    ]


def _datasets(session: Session, workspace_id: uuid.UUID, ids: set[uuid.UUID]) -> dict:
    if not ids:
        return {}
    rows = session.scalars(
        select(Dataset).where(Dataset.workspace_id == workspace_id, Dataset.id.in_(ids))
    ).all()
    return {d.id: d for d in rows}


@router.get("/lineage", response_model=GraphOut)
def workspace_lineage(
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
) -> GraphOut:
    row = current_import(session, access.workspace.id)
    if row is None:
        return GraphOut(current_import=None, nodes=[], edges=[])
    matched = {uuid.UUID(n["dataset_id"]): n["unique_id"] for n in row.nodes if n["dataset_id"]}
    datasets = _datasets(session, access.workspace.id, set(matched))
    nodes = sorted(
        (
            NodeOut(dataset_id=d.id, name=d.name, layer=d.layer, dbt_unique_id=matched[d.id])
            for d in datasets.values()
        ),
        key=lambda n: n.name,
    )
    edges = [
        EdgeOut(upstream_dataset_id=up, downstream_dataset_id=down)
        for up, down in _edges(session, row)
    ]
    return GraphOut(current_import=_out(row), nodes=nodes, edges=edges)


def _walk(start: uuid.UUID, neighbours: dict[uuid.UUID, list[uuid.UUID]], depth: int
          ) -> tuple[dict[uuid.UUID, int], bool]:
    """Breadth-first distances up to `depth`, and whether more datasets lie beyond it."""
    distance = {start: 0}
    truncated = False
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for other in neighbours.get(node, []):
            if other in distance:
                continue
            if distance[node] == depth:
                truncated = True
                continue
            distance[other] = distance[node] + 1
            queue.append(other)
    del distance[start]
    return distance, truncated


@router.get("/datasets/{dataset_id}/lineage", response_model=DatasetLineageOut)
def dataset_lineage(
    dataset_id: uuid.UUID,
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
    direction: Direction = Direction.BOTH,
    depth: int = Query(default=3, ge=1, le=10),
) -> DatasetLineageOut:
    dataset = load_dataset(session, access.workspace.id, dataset_id)
    row = current_import(session, access.workspace.id)
    edges = _edges(session, row) if row is not None else []
    in_manifest = row is not None and any(
        n["dataset_id"] == str(dataset.id) for n in row.nodes
    )

    parents: dict[uuid.UUID, list[uuid.UUID]] = {}
    children: dict[uuid.UUID, list[uuid.UUID]] = {}
    for up, down in edges:
        parents.setdefault(down, []).append(up)
        children.setdefault(up, []).append(down)

    found: dict[str, dict[uuid.UUID, int]] = {"upstream": {}, "downstream": {}}
    truncated = False
    if direction in (Direction.UPSTREAM, Direction.BOTH):
        found["upstream"], more = _walk(dataset.id, parents, depth)
        truncated |= more
    if direction in (Direction.DOWNSTREAM, Direction.BOTH):
        found["downstream"], more = _walk(dataset.id, children, depth)
        truncated |= more
    shown = {dataset.id} | set(found["upstream"]) | set(found["downstream"])

    datasets = _datasets(
        session, access.workspace.id, set(found["upstream"]) | set(found["downstream"])
    )

    def related(side: str) -> list[RelatedOut]:
        return sorted(
            (
                RelatedOut(dataset_id=i, name=datasets[i].name, layer=datasets[i].layer,
                           distance=d)
                for i, d in found[side].items()
                if i in datasets
            ),
            key=lambda r: (r.distance, r.name),
        )

    return DatasetLineageOut(
        dataset_id=dataset.id,
        current_import_id=row.id if row is not None else None,
        in_manifest=in_manifest,
        direction=direction,
        depth=depth,
        upstream=related("upstream"),
        downstream=related("downstream"),
        edges=[
            EdgeOut(upstream_dataset_id=up, downstream_dataset_id=down)
            for up, down in edges
            if up in shown and down in shown
        ],
        truncated=truncated,
    )
