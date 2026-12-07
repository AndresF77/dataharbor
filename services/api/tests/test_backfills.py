import logging
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from dataharbor_api.backfills import decide
from dataharbor_api.migrations import downgrade, upgrade
from tests.helpers import add_user, auth
from tests.test_landing import dataset_id, land
from tests.test_lineage import post_manifest, project
from tests.test_migrations import tables
from tests.test_pipelines import finish, pipeline_id, report, start
from tests.test_run_history import make_run

REASON = "Orders file for early March was re-delivered with corrected amounts"


def backfills_url(demo, suffix: str = "") -> str:
    return f"/v1/workspaces/{demo['workspace_id']}/backfills{suffix}"


def body(client, demo, start_day="2026-03-01", end_day="2026-03-05", **extra) -> dict:
    return {
        "pipeline_id": pipeline_id(client, demo),
        "business_date_from": start_day,
        "business_date_to": end_day,
        "reason": REASON,
        **extra,
    }


def preview(client, demo, payload=None, role="engineer", key=None, token=None):
    headers = auth(token or demo["tokens"][role])
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(
        backfills_url(demo, "/preview"), json=payload or body(client, demo), headers=headers
    )


def by_date(result: dict) -> dict[str, dict]:
    return {p["business_date"]: p for p in result["plan"]}


@pytest.fixture
def history(client, demo):
    """03-01 ok, 03-02 failed then retried ok, 03-03 failed, 03-04 running, 03-05 never run."""
    return {
        "mar01": make_run(client, demo, "2026-03-01", outcome="succeeded"),
        "mar02_failed": make_run(client, demo, "2026-03-02", outcome="failed"),
        "mar02_retry": make_run(client, demo, "2026-03-02", attempt=2, trigger="manual",
                                outcome="succeeded"),
        "mar03": make_run(client, demo, "2026-03-03", outcome="failed"),
        "mar04": make_run(client, demo, "2026-03-04"),
    }


# --- plan rules ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "rerun", "expected"),
    [
        (None, False, ("run", "never_run")),
        ("failed", False, ("run", "last_run_failed")),
        ("running", True, ("blocked", "run_in_progress")),
        ("succeeded", False, ("skip", "already_succeeded")),
        ("succeeded", True, ("run", "rerun_requested")),
    ],
)
def test_decide(status, rerun, expected):
    assert decide(status, rerun) == expected


def test_preview_decides_each_business_date(client, demo, history):
    response = preview(client, demo)

    assert response.status_code == 201
    result = response.json()
    assert result["reference"] == "BF-1"
    assert result["status"] == "previewed"
    assert result["pipeline_name"] == "ingest_raw_sources"
    assert result["reason"] == REASON
    assert result["rerun_succeeded"] is False
    plan = by_date(result)
    assert [(d, p["action"], p["reason"]) for d, p in plan.items()] == [
        ("2026-03-01", "skip", "already_succeeded"),
        ("2026-03-02", "skip", "already_succeeded"),
        ("2026-03-03", "run", "last_run_failed"),
        ("2026-03-04", "blocked", "run_in_progress"),
        ("2026-03-05", "run", "never_run"),
    ]
    assert plan["2026-03-02"]["latest_run"]["id"] == history["mar02_retry"]
    assert plan["2026-03-02"]["latest_run"]["trigger"] == "manual"
    assert plan["2026-03-02"]["previous_run_count"] == 2
    assert plan["2026-03-04"]["latest_run"]["status"] == "running"
    assert plan["2026-03-05"]["latest_run"] is None
    assert plan["2026-03-05"]["previous_run_count"] == 0
    assert result["counts"] == {"partitions": 5, "run": 2, "skip": 2, "blocked": 1}
    assert result["warnings"] == ["blocked_dates", "no_written_datasets"]
    assert result["affected_datasets"] == []
    assert result["open_incident"]["reference"] == "INC-1"
    assert result["open_incident"]["status"] == "open"
    assert len(result["plan_sha256"]) == 64


def test_running_retry_blocks_a_date_that_failed_before(client, demo):
    make_run(client, demo, "2026-03-01", outcome="failed")
    retry = make_run(client, demo, "2026-03-01", attempt=2, trigger="manual")

    [day] = preview(client, demo, body(client, demo, end_day="2026-03-01")).json()["plan"]

    assert (day["action"], day["reason"]) == ("blocked", "run_in_progress")
    assert day["latest_run"]["id"] == retry


def test_rerun_succeeded_changes_the_plan_and_its_digest(client, demo, history):
    first = preview(client, demo).json()
    second = preview(client, demo, body(client, demo, rerun_succeeded=True)).json()

    assert [(p["action"], p["reason"]) for p in second["plan"][:2]] == [
        ("run", "rerun_requested"), ("run", "rerun_requested"),
    ]
    assert second["counts"] == {"partitions": 5, "run": 4, "skip": 0, "blocked": 1}
    assert second["plan_sha256"] != first["plan_sha256"]


def test_same_history_gives_the_same_digest(client, demo, history):
    first = preview(client, demo).json()
    second = preview(client, demo, body(client, demo, reason="Second look")).json()

    assert second["reference"] == "BF-2"
    assert second["plan_sha256"] == first["plan_sha256"]
    make_run(client, demo, "2026-03-05", outcome="succeeded")
    assert preview(client, demo).json()["plan_sha256"] != first["plan_sha256"]


def test_nothing_to_run_is_a_warning(client, demo):
    make_run(client, demo, "2026-03-01", outcome="succeeded")

    result = preview(client, demo, body(client, demo, end_day="2026-03-01")).json()

    assert result["counts"] == {"partitions": 1, "run": 0, "skip": 1, "blocked": 0}
    assert result["warnings"] == ["nothing_to_run", "no_written_datasets"]
    assert result["open_incident"] is None


def test_preview_changes_no_runs(client, demo, history):
    before = client.get(
        f"/v1/workspaces/{demo['workspace_id']}/pipelines/{pipeline_id(client, demo)}/runs",
        headers=auth(demo["tokens"]["viewer"]),
    ).json()

    preview(client, demo, body(client, demo, rerun_succeeded=True))

    after = client.get(
        f"/v1/workspaces/{demo['workspace_id']}/pipelines/{pipeline_id(client, demo)}/runs",
        headers=auth(demo["tokens"]["viewer"]),
    ).json()
    assert after == before


# --- affected datasets -------------------------------------------------------------


def run_writing(client, demo, day, dataset="raw_orders", outcome="succeeded"):
    started = start(client, demo, external_run_id=f"scheduled__{day}", business_date=day)
    run_id = started.json()["id"]
    response = report(client, demo, run_id, task_id="land_raw_orders", status="succeeded",
                      dataset_id=dataset_id(client, demo, dataset))
    assert response.status_code == 201
    assert finish(client, demo, run_id, outcome).status_code == 200
    return run_id


def test_affected_datasets_follow_current_lineage(client, demo):
    run_writing(client, demo, "2026-03-01")
    assert land(client, demo).status_code == 201  # raw_orders, 2026-03-01
    assert post_manifest(client, demo, project()).status_code == 201

    result = preview(client, demo, body(client, demo, end_day="2026-03-02")).json()

    assert [(a["name"], a["layer"], a["distance"]) for a in result["affected_datasets"]] == [
        ("raw_orders", "raw", 0),
        ("stg_orders", "staging", 1),
        ("daily_revenue", "mart", 2),
        ("stg_payments", "staging", 2),
    ]
    assert result["lineage_import_id"] is not None
    assert [p["landed_file_count"] for p in result["plan"]] == [1, 0]
    assert result["warnings"] == []


def test_written_datasets_without_lineage_warn(client, demo):
    run_writing(client, demo, "2026-03-01")

    result = preview(client, demo, body(client, demo, end_day="2026-03-01")).json()

    assert [(a["name"], a["distance"]) for a in result["affected_datasets"]] == [
        ("raw_orders", 0)
    ]
    assert result["lineage_import_id"] is None
    assert "no_lineage" in result["warnings"]


# --- validation and access ---------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"business_date_from": "2026-03-05", "business_date_to": "2026-03-01"}, "after"),
        ({"business_date_from": "2026-01-01", "business_date_to": "2026-04-03"}, "at most 92"),
    ],
)
def test_preview_range_is_bounded(client, demo, overrides, message):
    response = preview(client, demo, {**body(client, demo), **overrides})

    assert response.status_code == 422
    assert message in response.json()["error"]["message"]


def test_preview_allows_exactly_92_dates(client, demo):
    response = preview(client, demo, body(client, demo, "2026-01-01", "2026-04-02"))

    assert response.status_code == 201
    assert response.json()["counts"]["partitions"] == 92
    assert len(response.json()["plan"]) == 92


def test_future_dates_cannot_be_backfilled(client, demo):
    today = datetime.now(timezone.utc).date()
    tomorrow = today + timedelta(days=1)

    assert preview(client, demo, body(client, demo, today.isoformat(), today.isoformat())
                   ).status_code == 201
    response = preview(client, demo, body(client, demo, today.isoformat(), tomorrow.isoformat()))
    assert response.status_code == 422
    assert "future" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"reason": ""},
        {"reason": "   "},
        {"reason": "x" * 501},
        {"business_date_from": "2026-02-30"},
        {"pipeline_id": "not-a-uuid"},
        {"run_now": True},
    ],
)
def test_preview_body_is_validated(client, demo, overrides):
    response = preview(client, demo, {**body(client, demo), **overrides})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


def test_unknown_pipeline_is_not_found(client, demo):
    response = preview(client, demo, {**body(client, demo), "pipeline_id": str(uuid.uuid4())})

    assert response.status_code == 404


def test_preview_needs_engineer(client, demo):
    _, outsider = add_user(client, "outsider@example.test")

    assert client.post(backfills_url(demo, "/preview"), json=body(client, demo)).status_code == 401
    assert preview(client, demo, role="viewer").status_code == 403
    assert preview(client, demo, token=outsider).status_code == 404
    assert preview(client, demo, role="admin").status_code == 201


def test_viewers_read_previews_and_outsiders_cannot(client, demo):
    created = preview(client, demo).json()
    _, outsider = add_user(client, "outsider@example.test")

    listed = client.get(backfills_url(demo), headers=auth(demo["tokens"]["viewer"]))
    detail = client.get(backfills_url(demo, f"/{created['id']}"),
                        headers=auth(demo["tokens"]["viewer"]))

    assert listed.status_code == 200
    assert [i["id"] for i in listed.json()["items"]] == [created["id"]]
    assert detail.json() == created
    assert client.get(backfills_url(demo), headers=auth(outsider)).status_code == 404
    assert client.get(backfills_url(demo, f"/{created['id']}"),
                      headers=auth(outsider)).status_code == 404
    assert client.get(backfills_url(demo, f"/{uuid.uuid4()}"),
                      headers=auth(demo["tokens"]["viewer"])).status_code == 404


# --- idempotency -------------------------------------------------------------------


def test_same_key_and_body_returns_the_stored_preview(client, demo, history):
    first = preview(client, demo, key="bf-2026-03-early")
    make_run(client, demo, "2026-03-05", outcome="succeeded")  # history moves on
    again = preview(client, demo, key="bf-2026-03-early")

    assert first.status_code == 201
    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == first.json()
    listed = client.get(backfills_url(demo), headers=auth(demo["tokens"]["viewer"])).json()
    assert len(listed["items"]) == 1


def test_same_key_with_another_body_conflicts(client, demo):
    first = preview(client, demo, key="bf-1").json()

    response = preview(client, demo, body(client, demo, rerun_succeeded=True), key="bf-1")

    assert response.status_code == 409
    assert response.json()["error"]["details"] == {
        "reason": "idempotency_key_reused", "backfill_id": first["id"],
    }


def test_keys_belong_to_one_user(client, demo):
    mine = preview(client, demo, key="shared-key").json()
    theirs = preview(client, demo, role="admin", key="shared-key")

    assert theirs.status_code == 201
    assert theirs.json()["id"] != mine["id"]


def test_previews_without_key_are_separate(client, demo):
    first = preview(client, demo).json()
    second = preview(client, demo).json()

    assert (first["reference"], second["reference"]) == ("BF-1", "BF-2")


@pytest.mark.parametrize("key", ["", "has space", "x" * 129])
def test_idempotency_key_format(client, demo, key):
    headers = {**auth(demo["tokens"]["engineer"]), "Idempotency-Key": key}

    response = client.post(
        backfills_url(demo, "/preview"), json=body(client, demo), headers=headers
    )

    assert response.status_code == 422


# --- listing -----------------------------------------------------------------------


def test_list_pages_newest_first(client, demo):
    for _ in range(3):
        preview(client, demo)
    viewer = auth(demo["tokens"]["viewer"])

    page = client.get(backfills_url(demo), params={"limit": 2}, headers=viewer).json()
    rest = client.get(backfills_url(demo), params={"limit": 2, "cursor": page["next_cursor"]},
                      headers=viewer).json()

    assert [i["reference"] for i in page["items"]] == ["BF-3", "BF-2"]
    assert [i["reference"] for i in rest["items"]] == ["BF-1"]
    assert rest["next_cursor"] is None
    assert "plan" not in page["items"][0]
    assert page["items"][0]["counts"]["partitions"] == 5


def test_list_filters_by_pipeline_and_rejects_bad_cursors(client, demo):
    preview(client, demo)
    viewer = auth(demo["tokens"]["viewer"])

    mine = client.get(backfills_url(demo), params={"pipeline_id": pipeline_id(client, demo)},
                      headers=viewer).json()
    other = client.get(backfills_url(demo), params={"pipeline_id": str(uuid.uuid4())},
                       headers=viewer).json()

    assert len(mine["items"]) == 1
    assert other["items"] == []
    assert client.get(backfills_url(demo), params={"cursor": "bm9wZQ"},
                      headers=viewer).status_code == 422


def test_logs_carry_ids_not_the_reason(client, demo, caplog):
    with caplog.at_level(logging.INFO, logger="dataharbor_api.backfills"):
        created = preview(client, demo).json()

    assert created["id"] in caplog.text
    assert REASON not in caplog.text


# --- schema --------------------------------------------------------------------------


def test_counts_must_add_up(client, demo):
    created = preview(client, demo).json()
    engine = create_engine(str(client.app.state.database.engine.url))
    try:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text("UPDATE backfill_requests SET skip_count = skip_count + 1 WHERE id = :id"),
                {"id": uuid.UUID(created["id"]).hex},
            )
    finally:
        engine.dispose()


def test_migration_0012_rolls_back(database_url):
    upgrade(database_url)
    assert "backfill_requests" in tables(database_url)

    downgrade(database_url, "0011")
    assert "backfill_requests" not in tables(database_url)
    assert "incidents" in tables(database_url)

    upgrade(database_url)
    assert "backfill_requests" in tables(database_url)


def test_plan_dates_are_calendar_days():
    from dataharbor_api.backfills import _business_dates

    days = _business_dates(date(2024, 2, 27), date(2024, 3, 1))

    assert [d.isoformat() for d in days] == [
        "2024-02-27", "2024-02-28", "2024-02-29", "2024-03-01",
    ]
