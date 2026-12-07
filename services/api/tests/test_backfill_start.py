"""Starting a previewed backfill: `POST …/backfills/{id}/start`."""

import logging
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from dataharbor_api.migrations import downgrade, upgrade
from tests import test_backfills
from tests.helpers import add_user, auth
from tests.test_backfills import REASON, backfills_url, body, by_date, preview
from tests.test_migrations import tables
from tests.test_pipelines import finish, pipeline_id, start
from tests.test_run_history import make_run

history = test_backfills.history  # the same run history fixture


def start_backfill(client, demo, created, role="engineer", digest=None, token=None):
    return client.post(
        backfills_url(demo, f"/{created['id']}/start"),
        json={"plan_sha256": digest or created["plan_sha256"]},
        headers=auth(token or demo["tokens"][role]),
    )


def all_runs(client, demo) -> list[dict]:
    response = client.get(
        f"/v1/workspaces/{demo['workspace_id']}/pipelines/{pipeline_id(client, demo)}/runs",
        params={"limit": 200},
        headers=auth(demo["tokens"]["viewer"]),
    )
    assert response.status_code == 200
    return response.json()["items"]


def detail(client, demo, created) -> dict:
    response = client.get(backfills_url(demo, f"/{created['id']}"),
                          headers=auth(demo["tokens"]["viewer"]))
    assert response.status_code == 200
    return response.json()


def engine_for(client):
    return create_engine(str(client.app.state.database.engine.url))


# --- starting --------------------------------------------------------------------------


def test_start_creates_one_backfill_run_per_run_date(client, demo, history):
    created = preview(client, demo).json()
    before = all_runs(client, demo)

    response = start_backfill(client, demo, created)

    assert response.status_code == 200
    assert "Idempotent-Replayed" not in response.headers
    result = response.json()
    assert result["status"] == "started"
    assert result["started_at"] is not None
    assert result["started_by_user_id"] is not None
    assert [(r["business_date"], r["external_run_id"], r["status"]) for r in result["runs"]] == [
        ("2026-03-03", "backfill__BF-1__2026-03-03", "running"),
        ("2026-03-05", "backfill__BF-1__2026-03-05", "running"),
    ]
    assert result["progress"] == {"running": 2, "succeeded": 0, "failed": 0}
    # The stored plan is the one that was reviewed.
    assert result["plan"] == created["plan"]
    assert result["plan_sha256"] == created["plan_sha256"]

    after = all_runs(client, demo)
    new = [r for r in after if r["id"] not in {b["id"] for b in before}]
    assert sorted((r["business_date"], r["trigger"], r["status"]) for r in new) == [
        ("2026-03-03", "backfill", "running"),
        ("2026-03-05", "backfill", "running"),
    ]
    assert detail(client, demo, created) == result


def test_previews_show_status_and_progress_only_once_started(client, demo, history):
    created = preview(client, demo).json()

    assert created["started_at"] is None
    assert created["runs"] == []
    assert created["progress"] is None
    start_backfill(client, demo, created)
    listed = client.get(backfills_url(demo), headers=auth(demo["tokens"]["viewer"])).json()
    assert listed["items"][0]["status"] == "started"


def test_starting_again_returns_the_same_backfill(client, demo, history):
    created = preview(client, demo).json()
    first = start_backfill(client, demo, created).json()
    count = len(all_runs(client, demo))

    again = start_backfill(client, demo, created)
    by_admin = start_backfill(client, demo, created, role="admin")

    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == first
    assert by_admin.json() == first
    assert len(all_runs(client, demo)) == count


def test_start_needs_the_reviewed_digest(client, demo, history):
    created = preview(client, demo).json()

    response = start_backfill(client, demo, created, digest="0" * 64)

    assert response.status_code == 409
    assert response.json()["error"]["details"] == {
        "reason": "stale_preview", "plan_sha256": created["plan_sha256"],
    }
    assert detail(client, demo, created)["status"] == "previewed"


def test_start_is_refused_when_the_history_moved(client, demo, history):
    created = preview(client, demo).json()
    count = len(all_runs(client, demo))
    assert finish(client, demo, history["mar04"], "succeeded").status_code == 200

    response = start_backfill(client, demo, created)

    assert response.status_code == 409
    details = response.json()["error"]["details"]
    assert details["reason"] == "plan_changed"
    assert details["changed_dates"] == ["2026-03-04"]
    assert details["current_plan_sha256"] != created["plan_sha256"]
    assert len(all_runs(client, demo)) == count
    assert detail(client, demo, created)["status"] == "previewed"
    # A fresh preview of the same dates can be started.
    fresh = preview(client, demo).json()
    assert fresh["plan_sha256"] == details["current_plan_sha256"]
    assert start_backfill(client, demo, fresh).status_code == 200


def test_overlapping_backfills_run_each_date_once(client, demo, history):
    first = preview(client, demo).json()
    second = preview(client, demo, body(client, demo, start_day="2026-03-03")).json()
    assert start_backfill(client, demo, first).status_code == 200

    response = start_backfill(client, demo, second)

    assert response.status_code == 409
    assert response.json()["error"]["details"]["changed_dates"] == ["2026-03-03", "2026-03-05"]
    backfill_runs = [r for r in all_runs(client, demo) if r["trigger"] == "backfill"]
    assert sorted(r["business_date"] for r in backfill_runs) == ["2026-03-03", "2026-03-05"]
    # Previewed again now, the dates the first backfill is running are blocked.
    third = preview(client, demo, body(client, demo, start_day="2026-03-03")).json()
    assert [(p["business_date"], p["action"]) for p in third["plan"]] == [
        ("2026-03-03", "blocked"), ("2026-03-04", "blocked"), ("2026-03-05", "blocked"),
    ]


def test_a_preview_without_run_dates_cannot_start(client, demo):
    make_run(client, demo, "2026-03-01", outcome="succeeded")
    created = preview(client, demo, body(client, demo, end_day="2026-03-01")).json()

    response = start_backfill(client, demo, created)

    assert response.status_code == 409
    assert response.json()["error"]["details"] == {"reason": "nothing_to_run"}


def test_a_taken_run_id_creates_nothing(client, demo):
    created = preview(client, demo, body(client, demo, end_day="2026-03-02")).json()
    # Someone already used the id this backfill would give 03-02 — for another date,
    # so the plan itself did not change.
    taken = start(client, demo, external_run_id="backfill__BF-1__2026-03-02",
                  business_date="2026-02-01", trigger="manual")
    assert taken.status_code == 201

    response = start_backfill(client, demo, created)

    assert response.status_code == 409
    assert response.json()["error"]["details"] == {"reason": "run_id_taken"}
    assert detail(client, demo, created)["status"] == "previewed"
    assert [r["business_date"] for r in all_runs(client, demo)] == ["2026-02-01"]


def test_start_needs_engineer_in_the_workspace(client, demo, history):
    created = preview(client, demo).json()
    _, outsider = add_user(client, "outsider@example.test")

    assert client.post(backfills_url(demo, f"/{created['id']}/start"),
                       json={"plan_sha256": created["plan_sha256"]}).status_code == 401
    assert start_backfill(client, demo, created, role="viewer").status_code == 403
    assert start_backfill(client, demo, created, token=outsider).status_code == 404
    unknown = {**created, "id": str(uuid.uuid4())}
    assert start_backfill(client, demo, unknown).status_code == 404
    assert detail(client, demo, created)["status"] == "previewed"


@pytest.mark.parametrize(
    "payload",
    [{}, {"plan_sha256": "ABC"}, {"plan_sha256": "g" * 64},
     {"plan_sha256": "0" * 64, "dates": ["2026-03-03"]}],
)
def test_start_body_is_validated(client, demo, history, payload):
    created = preview(client, demo).json()

    response = client.post(backfills_url(demo, f"/{created['id']}/start"), json=payload,
                           headers=auth(demo["tokens"]["engineer"]))

    assert response.status_code == 422


# --- the runs ------------------------------------------------------------------------------


def test_the_orchestrator_picks_up_the_backfill_runs(client, demo, history):
    result = start_backfill(client, demo, preview(client, demo).json()).json()
    run = result["runs"][0]

    again = start(client, demo, external_run_id=run["external_run_id"],
                  business_date=run["business_date"], trigger="backfill")
    wrong = start(client, demo, external_run_id=run["external_run_id"],
                  business_date=run["business_date"], trigger="manual")

    assert again.status_code == 200
    assert again.json()["id"] == run["run_id"]
    assert wrong.status_code == 409


def test_progress_follows_the_runs_and_failures_join_the_incident(client, demo, history):
    created = preview(client, demo).json()
    runs = {r["business_date"]: r["run_id"] for r in start_backfill(client, demo, created)
            .json()["runs"]}

    assert finish(client, demo, runs["2026-03-03"], "succeeded").status_code == 200
    assert finish(client, demo, runs["2026-03-05"], "failed",
                  error_summary="orders file missing").status_code == 200

    result = detail(client, demo, created)
    assert result["progress"] == {"running": 0, "succeeded": 1, "failed": 1}
    assert [(r["business_date"], r["status"]) for r in result["runs"]] == [
        ("2026-03-03", "succeeded"), ("2026-03-05", "failed"),
    ]
    assert all(r["finished_at"] for r in result["runs"])
    incidents = client.get(f"/v1/workspaces/{demo['workspace_id']}/incidents",
                           headers=auth(demo["tokens"]["viewer"])).json()["items"]
    assert [(i["reference"], i["failure_count"]) for i in incidents] == [("INC-1", 3)]


def test_a_finished_backfill_is_not_run_again(client, demo, history):
    created = preview(client, demo).json()
    for run in start_backfill(client, demo, created).json()["runs"]:
        assert finish(client, demo, run["run_id"], "succeeded").status_code == 200

    again = preview(client, demo).json()

    assert [(p["business_date"], p["action"]) for p in again["plan"]] == [
        ("2026-03-01", "skip"), ("2026-03-02", "skip"), ("2026-03-03", "skip"),
        ("2026-03-04", "blocked"), ("2026-03-05", "skip"),
    ]
    assert by_date(again)["2026-03-05"]["latest_run"]["trigger"] == "backfill"
    assert start_backfill(client, demo, again).json()["error"]["details"] == {
        "reason": "nothing_to_run",
    }


def test_start_logs_ids_not_the_reason(client, demo, history, caplog):
    created = preview(client, demo).json()

    with caplog.at_level(logging.INFO, logger="dataharbor_api.backfills"):
        start_backfill(client, demo, created)

    assert f"backfill started backfill={created['id']}" in caplog.text
    assert REASON not in caplog.text


# --- schema ----------------------------------------------------------------------------------


def test_started_status_needs_a_start_time(client, demo, history):
    created = preview(client, demo).json()
    engine = engine_for(client)
    try:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text("UPDATE backfill_requests SET status = 'started' WHERE id = :id"),
                {"id": uuid.UUID(created["id"]).hex},
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text("UPDATE backfill_requests SET status = 'done', "
                     "started_at = CURRENT_TIMESTAMP WHERE id = :id"),
                {"id": uuid.UUID(created["id"]).hex},
            )
    finally:
        engine.dispose()


def test_a_run_belongs_to_one_backfill(client, demo, history):
    first = preview(client, demo).json()
    second = preview(client, demo).json()
    run = start_backfill(client, demo, first).json()["runs"][0]
    engine = engine_for(client)
    try:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("PRAGMA foreign_keys = ON"))
            connection.execute(
                text("INSERT INTO backfill_runs (backfill_id, business_date, run_id) "
                     "VALUES (:b, :d, :r)"),
                {"b": uuid.UUID(second["id"]).hex, "d": run["business_date"],
                 "r": uuid.UUID(run["run_id"]).hex},
            )
    finally:
        engine.dispose()


def test_migration_0013_rolls_back_only_before_any_start(client, demo, database_url, history):
    created = preview(client, demo).json()
    downgrade(database_url, "0012")
    assert "backfill_runs" not in tables(database_url)
    assert "backfill_requests" in tables(database_url)
    upgrade(database_url)
    assert "backfill_runs" in tables(database_url)
    assert detail(client, demo, created)["status"] == "previewed"

    start_backfill(client, demo, created)
    with pytest.raises(RuntimeError, match="1 backfill"):
        downgrade(database_url, "0012")
    assert detail(client, demo, created)["status"] == "started"
