"""Read dataset-level lineage out of a dbt `manifest.json`. No I/O, no database.

Only relations count: `model`, `seed` and `snapshot` nodes plus `source`
definitions. Tests, macros, exposures and the like are ignored. Each relation
maps to a DataHarbor dataset name:

- a model, seed or snapshot -> its dbt `name` (`stg_orders`);
- a source -> `<source_name>_<table name>` (`raw.orders` -> `raw_orders`);
- `meta.dataharbor_dataset` (on the node or in its `config.meta`) overrides both.

An edge is a dependency the manifest declares (`depends_on.nodes`), never an
inferred one. The manifest must be acyclic and two relations may not claim
the same dataset name.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

SUPPORTED_SCHEMA_VERSIONS = range(10, 13)  # dbt 1.6 - 1.9
MAX_RELATIONS = 5000
DATASET_NAME = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_SCHEMA_URL = re.compile(r"^https://schemas\.getdbt\.com/dbt/manifest/v(\d+)\.json$")
_NODE_TYPES = ("model", "seed", "snapshot")
_RELATION_PREFIXES = tuple(f"{kind}." for kind in (*_NODE_TYPES, "source"))


class ManifestError(ValueError):
    """The upload is not a usable dbt manifest. The message never echoes its content."""


@dataclass(frozen=True)
class Relation:
    unique_id: str
    resource_type: str
    dataset_name: str


@dataclass(frozen=True)
class ManifestGraph:
    sha256: str
    schema_version: int
    dbt_version: str
    project_name: str
    generated_at: datetime | None
    relations: list[Relation]  # sorted by unique_id
    edges: list[tuple[str, str]] = field(default_factory=list)  # (upstream, downstream) ids


def _text(value: object, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _schema_version(metadata: dict) -> int:
    url = metadata.get("dbt_schema_version")
    match = _SCHEMA_URL.match(url) if isinstance(url, str) else None
    if match is None:
        raise ManifestError("metadata.dbt_schema_version is not a dbt manifest schema")
    version = int(match.group(1))
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        supported = f"v{SUPPORTED_SCHEMA_VERSIONS.start}-v{SUPPORTED_SCHEMA_VERSIONS.stop - 1}"
        raise ManifestError(f"Manifest schema v{version} is not supported ({supported})")
    return version


def _override(entry: dict) -> object:
    meta = entry.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    config = entry.get("config")
    config = config if isinstance(config, dict) else {}
    config_meta = config.get("meta")
    config_meta = config_meta if isinstance(config_meta, dict) else {}
    return meta.get("dataharbor_dataset", config_meta.get("dataharbor_dataset"))


def _dataset_name(unique_id: str, entry: dict) -> str:
    override = _override(entry)
    if override is not None:
        name = override
    elif entry.get("resource_type") == "source":
        source, table = entry.get("source_name"), entry.get("name")
        if not isinstance(source, str) or not isinstance(table, str):
            raise ManifestError(f"{unique_id}: source_name and name are required")
        name = f"{source}_{table}".lower()
    else:
        name = entry.get("name")
        if not isinstance(name, str):
            raise ManifestError(f"{unique_id}: name is required")
        name = name.lower()
    if not isinstance(name, str) or not DATASET_NAME.match(name):
        raise ManifestError(f"{unique_id}: maps to an invalid dataset name")
    return name


def _section(manifest: dict, key: str) -> dict:
    section = manifest.get(key, {})
    if not isinstance(section, dict):
        raise ManifestError(f"{key} must be an object")
    return section


def _check_acyclic(ids: list[str], edges: list[tuple[str, str]]) -> None:
    children: dict[str, list[str]] = {i: [] for i in ids}
    indegree = dict.fromkeys(ids, 0)
    for upstream, downstream in edges:
        children[upstream].append(downstream)
        indegree[downstream] += 1
    ready = [i for i in ids if indegree[i] == 0]
    seen = 0
    while ready:
        node = ready.pop()
        seen += 1
        for child in children[node]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    if seen != len(ids):
        stuck = sorted(i for i in ids if indegree[i] > 0)
        raise ManifestError(f"Dependency cycle between {', '.join(stuck[:5])}")


def parse_manifest(data: bytes) -> ManifestGraph:
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ManifestError("The manifest is not valid UTF-8 JSON") from None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("metadata"), dict):
        raise ManifestError("The manifest has no metadata object")
    metadata = manifest["metadata"]
    schema_version = _schema_version(metadata)

    entries: dict[str, dict] = {}
    for key, wanted in (("nodes", _NODE_TYPES), ("sources", ("source",))):
        for unique_id, entry in _section(manifest, key).items():
            if not isinstance(entry, dict):
                raise ManifestError(f"{key} entries must be objects")
            if entry.get("resource_type") in wanted:
                if not unique_id.startswith(_RELATION_PREFIXES) or len(unique_id) > 255:
                    raise ManifestError("A relation has an invalid unique_id")
                entries[unique_id] = entry
    if len(entries) > MAX_RELATIONS:
        raise ManifestError(f"Manifests are limited to {MAX_RELATIONS} relations")

    relations: list[Relation] = []
    claimed: dict[str, str] = {}
    for unique_id in sorted(entries):
        entry = entries[unique_id]
        name = _dataset_name(unique_id, entry)
        if name in claimed:
            raise ManifestError(
                f"{claimed[name]} and {unique_id} both map to dataset {name}"
            )
        claimed[name] = unique_id
        relations.append(Relation(unique_id, entry["resource_type"], name))

    edges: set[tuple[str, str]] = set()
    for unique_id in sorted(entries):
        depends_on = entries[unique_id].get("depends_on") or {}
        parents = depends_on.get("nodes", []) if isinstance(depends_on, dict) else None
        if not isinstance(parents, list) or not all(isinstance(p, str) for p in parents):
            raise ManifestError(f"{unique_id}: depends_on.nodes must be a list of ids")
        for parent in parents:
            if not parent.startswith(_RELATION_PREFIXES):
                continue  # macros, metrics, …
            if parent not in entries:
                raise ManifestError(
                    f"{unique_id} depends on {parent[:120]}, which is not in the manifest"
                )
            if parent == unique_id:
                raise ManifestError(f"{unique_id} depends on itself")
            edges.add((parent, unique_id))
    ordered = sorted(edges)
    _check_acyclic(sorted(entries), ordered)

    return ManifestGraph(
        sha256=hashlib.sha256(data).hexdigest(),
        schema_version=schema_version,
        dbt_version=_text(metadata.get("dbt_version"), 32) or "unknown",
        project_name=_text(metadata.get("project_name"), 120) or "unknown",
        generated_at=_timestamp(metadata.get("generated_at")),
        relations=relations,
        edges=ordered,
    )
