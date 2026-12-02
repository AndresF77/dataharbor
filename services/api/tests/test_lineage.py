import json
import logging
from datetime import UTC, datetime

import pytest

from dataharbor_api import lineage
from dataharbor_api.lineage_manifest import ManifestError, parse_manifest
from dataharbor_api.migrations import downgrade, upgrade
from tests.helpers import add_user, auth
from tests.test_landing import base, dataset_id
from tests.test_migrations import tables

SCHEMA_V12 = "https://schemas.getdbt.com/dbt/manifest/v12.json"


def model(name: str, *parents: str, kind: str = "model", **extra) -> tuple[str, dict]:
    return f"{kind}.dataharbor.{name}", {
        "resource_type": kind,
        "name": name,
        "depends_on": {"macros": ["macro.dbt.run_query"], "nodes": list(parents)},
        **extra,
    }


def source(table: str, source_name: str = "raw", **extra) -> tuple[str, dict]:
    return f"source.dataharbor.{source_name}.{table}", {
        "resource_type": "source",
        "source_name": source_name,
        "name": table,
        **extra,
    }


def manifest(*entries: tuple[str, dict], schema: str = SCHEMA_V12, **metadata) -> dict:
    nodes = {k: v for k, v in entries if v["resource_type"] != "source"}
    sources = {k: v for k, v in entries if v["resource_type"] == "source"}
    return {
        "metadata": {
            "dbt_schema_version": schema,
            "dbt_version": "1.9.1",
            "project_name": "dataharbor",
            "generated_at": "2026-11-24T14:33:03.053973Z",
            **metadata,
        },
        "nodes": nodes,
        "sources": sources,
        "macros": {"macro.dbt.run_query": {"resource_type": "macro"}},
    }


# Mirrors services/worker/dbt: three raw sources, two staging models, one mart, tests.
PROJECT = [
    source("customers"),
    source("orders"),
    source("payments"),
    model("stg_orders", "source.dataharbor.raw.orders"),
    model("stg_payments", "source.dataharbor.raw.payments", "model.dataharbor.stg_orders"),
    model("daily_revenue", "model.dataharbor.stg_orders", "model.dataharbor.stg_payments"),
    model("not_null_stg_orders_order_id", "model.dataharbor.stg_orders", kind="test"),
]


def encode(document: dict) -> bytes:
    return json.dumps(document).encode()


def project(*extra: tuple[str, dict]) -> bytes:
    return encode(manifest(*PROJECT, *extra))


# --- manifest parsing ---------------------------------------------------------


def test_parses_relations_and_declared_edges():
    graph = parse_manifest(project())

    assert [(r.unique_id, r.dataset_name) for r in graph.relations] == [
        ("model.dataharbor.daily_revenue", "daily_revenue"),
        ("model.dataharbor.stg_orders", "stg_orders"),
        ("model.dataharbor.stg_payments", "stg_payments"),
        ("source.dataharbor.raw.customers", "raw_customers"),
        ("source.dataharbor.raw.orders", "raw_orders"),
        ("source.dataharbor.raw.payments", "raw_payments"),
    ]
    assert graph.edges == [
        ("model.dataharbor.stg_orders", "model.dataharbor.daily_revenue"),
        ("model.dataharbor.stg_orders", "model.dataharbor.stg_payments"),
        ("model.dataharbor.stg_payments", "model.dataharbor.daily_revenue"),
        ("source.dataharbor.raw.orders", "model.dataharbor.stg_orders"),
        ("source.dataharbor.raw.payments", "model.dataharbor.stg_payments"),
    ]
    assert (graph.schema_version, graph.dbt_version, graph.project_name) == (
        12, "1.9.1", "dataharbor"
    )
    assert graph.generated_at == datetime(2026, 11, 24, 14, 33, 3, 53973, tzinfo=UTC)
    assert len(graph.sha256) == 64


def test_seeds_snapshots_and_meta_overrides_map_to_datasets():
    graph = parse_manifest(encode(manifest(
        model("country_codes", kind="seed"),
        model("customers_history", "source.dataharbor.crm.customers", kind="snapshot"),
        source("customers", source_name="crm", meta={"dataharbor_dataset": "raw_customers"}),
        model("fct_orders", "seed.dataharbor.country_codes",
              config={"meta": {"dataharbor_dataset": "orders_mart"}}),
    )))

    assert {r.unique_id: r.dataset_name for r in graph.relations} == {
        "seed.dataharbor.country_codes": "country_codes",
        "snapshot.dataharbor.customers_history": "customers_history",
        "source.dataharbor.crm.customers": "raw_customers",
        "model.dataharbor.fct_orders": "orders_mart",
    }
    assert ("seed.dataharbor.country_codes", "model.dataharbor.fct_orders") in graph.edges


def test_same_bytes_give_the_same_checksum_and_order():
    shuffled = encode(manifest(*reversed(PROJECT)))
    assert parse_manifest(shuffled).edges == parse_manifest(project()).edges
    assert parse_manifest(project()).sha256 == parse_manifest(project()).sha256


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\xff\xfe", "not valid UTF-8 JSON"),
        (b"{not json", "not valid UTF-8 JSON"),
        (b"[]", "no metadata"),
        (encode({"metadata": {}}), "not a dbt manifest schema"),
        (encode(manifest(schema="https://example.test/manifest/v12.json")), "not a dbt manifest"),
        (encode(manifest(schema="https://schemas.getdbt.com/dbt/manifest/v9.json")),
         "v9 is not supported"),
        (encode(manifest(schema="https://schemas.getdbt.com/dbt/manifest/v13.json")),
         "v13 is not supported"),
        (encode({**manifest(), "nodes": []}), "nodes must be an object"),
        (encode(manifest(model("stg_orders", "model.dataharbor.gone"))),
         "depends on model.dataharbor.gone, which is not in the manifest"),
        (encode(manifest(model("loop", "model.dataharbor.loop"))), "depends on itself"),
        (encode(manifest(model("aa", "model.dataharbor.bb"), model("bb", "model.dataharbor.aa"))),
         "Dependency cycle between model.dataharbor.aa, model.dataharbor.bb"),
        (encode(manifest(source("orders"), model("raw_orders"))),
         "both map to dataset raw_orders"),
        (encode(manifest(model("bad-name"))), "maps to an invalid dataset name"),
        (encode(manifest(model("x", meta={"dataharbor_dataset": 7}))), "invalid dataset name"),
        (encode(manifest(("model.dataharbor.x", {"resource_type": "model",
                                                 "depends_on": {"nodes": "y"}, "name": "xx"}))),
         "depends_on.nodes must be a list"),
    ],
)
def test_unusable_manifests_are_refused(data, message):
    with pytest.raises(ManifestError, match=message):
        parse_manifest(data)


def test_relation_limit(monkeypatch):
    monkeypatch.setattr("dataharbor_api.lineage_manifest.MAX_RELATIONS", 3)
    with pytest.raises(ManifestError, match="limited to 3 relations"):
        parse_manifest(project())


# --- API ----------------------------------------------------------------------


def imports_url(demo, suffix="") -> str:
    return f"/v1/workspaces/{demo['workspace_id']}/lineage/imports{suffix}"


def post_manifest(client, demo, data: bytes, role="engineer"):
    return client.post(
        imports_url(demo),
        content=data,
        headers={**auth(demo["tokens"][role]), "Content-Type": "application/json"},
    )


def graph(client, demo, role="viewer") -> dict:
    response = client.get(
        f"/v1/workspaces/{demo['workspace_id']}/lineage", headers=auth(demo["tokens"][role])
    )
    assert response.status_code == 200
    return response.json()


def named_edges(body: dict, names: dict[str, str]) -> set[tuple[str, str]]:
    return {(names[e["upstream_dataset_id"]], names[e["downstream_dataset_id"]])
            for e in body["edges"]}


def dataset_names(client, demo) -> dict[str, str]:
    items = client.get(base(demo), headers=auth(demo["tokens"]["viewer"])).json()["items"]
    return {d["id"]: d["name"] for d in items}


def around(client, demo, name: str, **params) -> dict:
    response = client.get(
        f"{base(demo)}/{dataset_id(client, demo, name)}/lineage",
        params=params,
        headers=auth(demo["tokens"]["viewer"]),
    )
    assert response.status_code == 200, response.text
    return response.json()


def side(body: dict, key: str) -> list[tuple[str, int]]:
    return [(r["name"], r["distance"]) for r in body[key]]


FULL_EDGES = {
    ("raw_orders", "stg_orders"),
    ("raw_payments", "stg_payments"),
    ("stg_orders", "stg_payments"),
    ("stg_orders", "daily_revenue"),
    ("stg_payments", "daily_revenue"),
}


def test_import_matches_datasets_and_builds_the_graph(client, demo, caplog):
    secret = model("customer_ltv", "model.dataharbor.daily_revenue",
                   description="internal margin notes")
    with caplog.at_level(logging.INFO, logger="dataharbor_api"):
        response = post_manifest(client, demo, project(secret))

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["sequence"] == 1
    assert (body["node_count"], body["matched_count"], body["edge_count"]) == (7, 6, 5)
    assert body["unmatched"] == [{"unique_id": "model.dataharbor.customer_ltv",
                                  "resource_type": "model", "dataset_name": "customer_ltv"}]
    assert body["replayed"] is None
    assert body["project_name"] == "dataharbor" and body["dbt_version"] == "1.9.1"
    assert "internal margin notes" not in caplog.text
    assert body["manifest_sha256"] in caplog.text

    current = graph(client, demo)
    names = dataset_names(client, demo)
    assert current["current_import"]["id"] == body["id"]
    assert [n["name"] for n in current["nodes"]] == [
        "daily_revenue", "raw_customers", "raw_orders", "raw_payments", "stg_orders",
        "stg_payments",
    ]
    assert {n["name"]: n["dbt_unique_id"] for n in current["nodes"]}["raw_orders"] == (
        "source.dataharbor.raw.orders"
    )
    assert named_edges(current, names) == FULL_EDGES


def test_same_manifest_is_a_replay(client, demo):
    first = post_manifest(client, demo, project()).json()
    again = post_manifest(client, demo, project())

    assert again.status_code == 200
    assert again.json()["id"] == first["id"]
    assert again.json()["replayed"] is True
    history = client.get(imports_url(demo), headers=auth(demo["tokens"]["viewer"])).json()
    assert len(history["items"]) == 1


def test_a_newly_registered_dataset_is_matched_on_reimport(client, demo):
    post_manifest(client, demo, project(model("customer_ltv", "model.dataharbor.daily_revenue")))
    created = client.post(
        base(demo), json={"name": "customer_ltv", "layer": "mart"},
        headers=auth(demo["tokens"]["engineer"]),
    )
    assert created.status_code == 201

    response = post_manifest(
        client, demo, project(model("customer_ltv", "model.dataharbor.daily_revenue"))
    )
    assert response.status_code == 201
    assert response.json()["sequence"] == 2
    assert response.json()["unmatched"] == []
    assert ("daily_revenue", "customer_ltv") in named_edges(
        graph(client, demo), dataset_names(client, demo)
    )


def test_newest_import_replaces_the_graph(client, demo):
    post_manifest(client, demo, project())
    # stg_payments no longer reads stg_orders
    smaller = encode(manifest(
        *PROJECT[:4],
        model("stg_payments", "source.dataharbor.raw.payments"),
        PROJECT[5],
    ))
    second = post_manifest(client, demo, smaller)
    assert second.status_code == 201

    assert named_edges(graph(client, demo), dataset_names(client, demo)) == FULL_EDGES - {
        ("stg_orders", "stg_payments")
    }
    history = client.get(imports_url(demo), headers=auth(demo["tokens"]["viewer"])).json()
    assert [i["sequence"] for i in history["items"]] == [2, 1]
    limited = client.get(imports_url(demo), params={"limit": 1},
                         headers=auth(demo["tokens"]["viewer"])).json()
    assert [i["sequence"] for i in limited["items"]] == [2]


def test_dataset_lineage_walks_up_and_down_with_distances(client, demo):
    post_manifest(client, demo, project())

    revenue = around(client, demo, "daily_revenue", direction="upstream")
    assert side(revenue, "upstream") == [
        ("stg_orders", 1), ("stg_payments", 1), ("raw_orders", 2), ("raw_payments", 2)
    ]
    assert revenue["downstream"] == [] and revenue["truncated"] is False
    assert revenue["in_manifest"] is True
    assert len(revenue["edges"]) == 5

    shallow = around(client, demo, "daily_revenue", direction="upstream", depth=1)
    assert side(shallow, "upstream") == [("stg_orders", 1), ("stg_payments", 1)]
    assert shallow["truncated"] is True
    names = dataset_names(client, demo)
    assert named_edges(shallow, names) == {
        ("stg_orders", "stg_payments"), ("stg_orders", "daily_revenue"),
        ("stg_payments", "daily_revenue"),
    }

    orders = around(client, demo, "raw_orders", direction="downstream")
    assert side(orders, "downstream") == [
        ("stg_orders", 1), ("daily_revenue", 2), ("stg_payments", 2)
    ]

    both = around(client, demo, "stg_payments")
    assert side(both, "upstream") == [("raw_payments", 1), ("stg_orders", 1), ("raw_orders", 2)]
    assert side(both, "downstream") == [("daily_revenue", 1)]
    assert both["direction"] == "both" and both["depth"] == 3

    customers = around(client, demo, "raw_customers")
    assert customers["upstream"] == customers["downstream"] == []
    assert customers["in_manifest"] is True


def test_lineage_before_any_import_is_empty(client, demo):
    assert graph(client, demo) == {"current_import": None, "nodes": [], "edges": []}
    body = around(client, demo, "stg_orders")
    assert body["current_import_id"] is None
    assert body["in_manifest"] is False
    assert body["upstream"] == body["downstream"] == body["edges"] == []


def test_dataset_outside_the_manifest(client, demo):
    post_manifest(client, demo, encode(manifest(*PROJECT[:4])))
    body = around(client, demo, "daily_revenue")
    assert body["in_manifest"] is False
    assert body["upstream"] == []


def test_unusable_manifest_is_a_422_and_stores_nothing(client, demo):
    response = post_manifest(client, demo, encode(manifest(schema="v12")))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"

    empty = post_manifest(client, demo, b"")
    assert empty.status_code == 422
    assert graph(client, demo)["current_import"] is None


def test_manifest_size_limit(client, demo, monkeypatch):
    monkeypatch.setattr(lineage, "MAX_MANIFEST_BYTES", 100)
    response = post_manifest(client, demo, project())
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_roles_and_membership(client, demo):
    assert post_manifest(client, demo, project(), role="viewer").status_code == 403
    assert client.post(imports_url(demo), content=project()).status_code == 401

    _, outsider = add_user(client, "outsider@example.test")
    headers = auth(outsider)
    assert client.get(imports_url(demo), headers=headers).status_code == 404
    assert client.get(f"/v1/workspaces/{demo['workspace_id']}/lineage",
                      headers=headers).status_code == 404
    assert client.post(imports_url(demo), content=project(), headers=headers).status_code == 404

    created = client.post("/v1/workspaces", json={"name": "Other", "slug": "other-team"},
                          headers=headers)
    assert created.status_code == 201
    stranger = f"/v1/workspaces/{created.json()['id']}/datasets/" + dataset_id(
        client, demo, "stg_orders"
    ) + "/lineage"
    assert client.get(stranger, headers=headers).status_code == 404


def test_import_into_an_empty_workspace_matches_nothing(client, demo):
    _, token = add_user(client, "solo@example.test")
    workspace = client.post("/v1/workspaces", json={"name": "Solo", "slug": "solo-team"},
                            headers=auth(token)).json()
    response = client.post(
        f"/v1/workspaces/{workspace['id']}/lineage/imports", content=project(),
        headers=auth(token),
    )
    assert response.status_code == 201
    assert (response.json()["matched_count"], response.json()["edge_count"]) == (0, 0)
    assert len(response.json()["unmatched"]) == 6
    # the demo workspace is untouched
    assert graph(client, demo)["current_import"] is None


def test_downgrade_0010_drops_lineage_tables_only(database_url):
    upgrade(database_url)
    assert {"lineage_imports", "lineage_edges"} <= tables(database_url)
    downgrade(database_url, "0009")

    remaining = tables(database_url)
    assert not {"lineage_imports", "lineage_edges"} & remaining
    assert {"quality_rules", "quality_results", "datasets"} <= remaining
