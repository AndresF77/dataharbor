import base64
import logging

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from dataharbor_api.migrations import downgrade, upgrade
from tests.helpers import add_user, auth
from tests.test_pipelines import finish, pipelines_url, report
from tests.test_run_history import make_run


def incidents_url(demo, suffix: str = "") -> str:
    return f"/v1/workspaces/{demo['workspace_id']}/incidents{suffix}"


def list_incidents(client, demo, role="viewer", **params):
    return client.get(incidents_url(demo), params=params, headers=auth(demo["tokens"][role]))


def get_incident(client, demo, incident_id, role="viewer"):
    return client.get(incidents_url(demo, f"/{incident_id}"), headers=auth(demo["tokens"][role]))


def failed_run(client, demo, day, attempt=1, **kwargs):
    tasks = kwargs.pop("tasks", [("land_raw_orders", "failed")])
    return make_run(client, demo, day, attempt=attempt, outcome="failed", tasks=tasks, **kwargs)


def run_detail(client, demo, run_id):
    pipeline = client.get(pipelines_url(demo), headers=auth(demo["tokens"]["viewer"])).json()
    pid = pipeline["items"][0]["id"]
    return client.get(
        f"{pipelines_url(demo)}/{pid}/runs/{run_id}", headers=auth(demo["tokens"]["viewer"])
    ).json()


def test_no_incidents_without_failures(client, demo):
    make_run(client, demo, "2026-03-01", outcome="succeeded",
             tasks=[("land_raw_orders", "succeeded")])
    make_run(client, demo, "2026-03-02")  # still running

    response = list_incidents(client, demo)

    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None}


def test_failed_run_opens_an_incident(client, demo):
    run_id = failed_run(client, demo, "2026-03-01")

    [incident] = list_incidents(client, demo).json()["items"]
    assert incident["reference"] == "INC-1"
    assert incident["number"] == 1
    assert incident["status"] == "open"
    assert incident["title"] == "ingest_raw_sources failed"
    assert incident["pipeline_name"] == "ingest_raw_sources"
    assert incident["failure_count"] == 1
    assert incident["first_run_id"] == incident["last_run_id"] == run_id
    assert incident["first_failed_at"] == incident["last_failed_at"]
    assert incident["acknowledged_at"] is None
    assert incident["resolved_at"] is None
    assert incident["version"] == 1
    assert run_detail(client, demo, run_id)["incident_id"] == incident["id"]


def test_incident_detail_lists_failed_runs_and_tasks(client, demo):
    first = failed_run(
        client, demo, "2026-03-01",
        tasks=[("land_raw_orders", "failed"), ("land_raw_payments", "succeeded")],
    )
    second = make_run(client, demo, "2026-03-02", tasks=[("land_raw_customers", "failed")])
    pipeline_runs = f"{pipelines_url(demo)}/{run_detail(client, demo, first)['pipeline_id']}/runs"
    client.post(
        f"{pipeline_runs}/{second}/finish",
        json={"status": "failed", "error_summary": "customers file missing"},
        headers=auth(demo["tokens"]["engineer"]),
    )
    [summary] = list_incidents(client, demo).json()["items"]

    response = get_incident(client, demo, summary["id"])

    assert response.status_code == 200
    body = response.json()
    assert body["failure_count"] == 2
    assert body["runs_truncated"] is False
    assert [r["run_id"] for r in body["runs"]] == [second, first]
    newest, oldest = body["runs"]
    assert newest["business_date"] == "2026-03-02"
    assert newest["error_summary"] == "customers file missing"
    assert [t["task_id"] for t in newest["failed_tasks"]] == ["land_raw_customers"]
    assert [t["task_id"] for t in oldest["failed_tasks"]] == ["land_raw_orders"]
    assert body["acknowledged_by_user_id"] is None


def test_later_failures_join_the_unresolved_incident(client, demo):
    first = failed_run(client, demo, "2026-03-01")
    make_run(client, demo, "2026-03-02", outcome="succeeded")
    last = failed_run(client, demo, "2026-03-03")

    [incident] = list_incidents(client, demo).json()["items"]
    assert incident["failure_count"] == 2
    assert incident["first_run_id"] == first
    assert incident["last_run_id"] == last
    assert incident["version"] == 2
    assert incident["status"] == "open"


def test_replayed_finish_does_not_count_twice(client, demo):
    run_id = failed_run(client, demo, "2026-03-01")

    again = finish(client, demo, run_id, "failed")

    assert again.status_code == 200
    [incident] = list_incidents(client, demo).json()["items"]
    assert incident["failure_count"] == 1
    assert again.json()["incident_id"] == incident["id"]


def test_succeeded_run_has_no_incident(client, demo):
    run_id = make_run(client, demo, "2026-03-01", outcome="succeeded")

    assert run_detail(client, demo, run_id)["incident_id"] is None


def test_resolved_incident_is_not_reused(client, demo):
    failed_run(client, demo, "2026-03-01")
    with client.app.state.database.new_session() as session:
        session.execute(text(
            "UPDATE incidents SET status = 'resolved', acknowledged_at = CURRENT_TIMESTAMP, "
            "resolved_at = CURRENT_TIMESTAMP"
        ))
        session.commit()

    run_id = failed_run(client, demo, "2026-03-02")

    newest, oldest = list_incidents(client, demo).json()["items"]
    assert (newest["reference"], newest["status"]) == ("INC-2", "open")
    assert newest["first_run_id"] == run_id
    assert (oldest["reference"], oldest["status"]) == ("INC-1", "resolved")
    assert oldest["failure_count"] == 1


def test_list_filters_by_status_and_pipeline(client, demo):
    failed_run(client, demo, "2026-03-01")
    with client.app.state.database.new_session() as session:
        session.execute(text(
            "UPDATE incidents SET status = 'resolved', acknowledged_at = CURRENT_TIMESTAMP, "
            "resolved_at = CURRENT_TIMESTAMP"
        ))
        session.commit()
    failed_run(client, demo, "2026-03-02")
    pid = run_detail(client, demo, failed_run(client, demo, "2026-03-03"))["pipeline_id"]

    def refs(**params):
        return [i["reference"] for i in list_incidents(client, demo, **params).json()["items"]]

    assert refs() == ["INC-2", "INC-1"]
    assert refs(status="open") == ["INC-2"]
    assert refs(status="resolved") == ["INC-1"]
    assert refs(status=["open", "acknowledged"]) == ["INC-2"]
    assert refs(pipeline_id=pid) == ["INC-2", "INC-1"]
    assert refs(pipeline_id="00000000-0000-0000-0000-000000000000") == []
    assert list_incidents(client, demo, status="closed").status_code == 422


def test_list_pages_by_number(client, demo):
    for day in ("2026-03-01", "2026-03-02", "2026-03-03"):
        failed_run(client, demo, day)
        with client.app.state.database.new_session() as session:
            session.execute(text(
                "UPDATE incidents SET status = 'resolved', acknowledged_at = CURRENT_TIMESTAMP, "
                "resolved_at = CURRENT_TIMESTAMP WHERE status <> 'resolved'"
            ))
            session.commit()

    first = list_incidents(client, demo, limit=2).json()
    second = list_incidents(client, demo, limit=2, cursor=first["next_cursor"]).json()

    assert [i["number"] for i in first["items"]] == [3, 2]
    assert [i["number"] for i in second["items"]] == [1]
    assert second["next_cursor"] is None


@pytest.mark.parametrize(
    "cursor",
    [
        "not-base64!",
        base64.urlsafe_b64encode(b"inc|x").decode(),
        base64.urlsafe_b64encode(b"2").decode(),
    ],
)
def test_invalid_cursor_is_rejected(client, demo, cursor):
    assert list_incidents(client, demo, cursor=cursor).status_code == 422


def test_incidents_are_workspace_scoped(client, demo):
    failed_run(client, demo, "2026-03-01")
    [incident] = list_incidents(client, demo).json()["items"]
    _, outsider = add_user(client, "olga.outsider@example.test")
    other = client.post(
        "/v1/workspaces", json={"slug": "other-team", "name": "Other team"}, headers=auth(outsider)
    ).json()

    assert client.get(incidents_url(demo)).status_code == 401
    assert client.get(incidents_url(demo), headers=auth(outsider)).status_code == 404
    assert client.get(
        f"/v1/workspaces/{other['id']}/incidents/{incident['id']}", headers=auth(outsider)
    ).status_code == 404
    assert client.get(
        f"/v1/workspaces/{other['id']}/incidents", headers=auth(outsider)
    ).json()["items"] == []
    assert get_incident(client, demo, "00000000-0000-0000-0000-000000000000").status_code == 404


def test_clients_cannot_open_incidents(client, demo):
    response = client.post(incidents_url(demo), json={}, headers=auth(demo["tokens"]["admin"]))

    assert response.status_code == 405


def test_incident_logs_ids_not_messages(client, demo, caplog):
    run_id = make_run(client, demo, "2026-03-01", tasks=[("land_raw_orders", "failed")])
    secret_text = "password=hunter2 in connection string"
    caplog.set_level(logging.INFO, logger="dataharbor_api")

    finish(client, demo, run_id, "failed", error_summary=secret_text)

    messages = [r.getMessage() for r in caplog.records if r.name == "dataharbor_api.incidents"]
    assert len(messages) == 1
    assert "incident opened" in messages[0] and run_id in messages[0]
    assert all(secret_text not in r.getMessage() for r in caplog.records)


def test_report_after_failure_keeps_incident(client, demo):
    run_id = failed_run(client, demo, "2026-03-01")

    late = report(client, demo, run_id, task_id="land_raw_payments", status="failed")

    assert late.status_code == 409
    [incident] = list_incidents(client, demo).json()["items"]
    assert incident["failure_count"] == 1


# --- schema ---------------------------------------------------------------


def _engine(database_url):
    upgrade(database_url)
    return create_engine(database_url)


def _seed_incident_rows(connection):
    connection.execute(text("PRAGMA foreign_keys = OFF"))


INSERT = (
    "INSERT INTO incidents (id, workspace_id, pipeline_id, number, status, title, first_run_id, "
    "last_run_id, failure_count, first_failed_at, last_failed_at, acknowledged_at, resolved_at, "
    "version) VALUES (:id, 'w', :pipeline, :number, :status, 't', 'r', 'r', 1, "
    "'2026-03-01 00:00:00', '2026-03-01 00:00:00', :ack, :resolved, 1)"
)


@pytest.mark.parametrize(
    ("status", "ack", "resolved"),
    [
        ("open", "2026-03-01 01:00:00", None),
        ("acknowledged", None, None),
        ("resolved", "2026-03-01 01:00:00", None),
        ("acknowledged", "2026-03-01 01:00:00", "2026-03-01 02:00:00"),
        ("closed", None, None),
    ],
)
def test_incident_status_checks(database_url, status, ack, resolved):
    engine = _engine(database_url)
    try:
        with engine.connect() as connection:
            _seed_incident_rows(connection)
            with pytest.raises(IntegrityError):
                connection.execute(text(INSERT), {
                    "id": "i1", "pipeline": "p", "number": 1, "status": status,
                    "ack": ack, "resolved": resolved,
                })
    finally:
        engine.dispose()


def test_one_unresolved_incident_per_pipeline(database_url):
    engine = _engine(database_url)
    try:
        with engine.connect() as connection:
            _seed_incident_rows(connection)
            row = {"pipeline": "p", "ack": None, "resolved": None, "status": "open"}
            connection.execute(text(INSERT), {**row, "id": "i1", "number": 1})
            with pytest.raises(IntegrityError):
                connection.execute(text(INSERT), {**row, "id": "i2", "number": 2})
            connection.rollback()
            _seed_incident_rows(connection)
            done = {"ack": "2026-03-01 01:00:00", "resolved": "2026-03-01 02:00:00",
                    "status": "resolved", "pipeline": "p"}
            connection.execute(text(INSERT), {**done, "id": "i1", "number": 1})
            connection.execute(text(INSERT), {**done, "id": "i2", "number": 2})
            connection.execute(text(INSERT), {**row, "id": "i3", "number": 3})
            with pytest.raises(IntegrityError):
                connection.execute(text(INSERT), {**done, "id": "i4", "number": 3})
    finally:
        engine.dispose()


def test_downgrade_0011_drops_incident_tables_only(database_url):
    upgrade(database_url)
    downgrade(database_url, "0010")

    engine = create_engine(database_url)
    try:
        remaining = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert not {"incidents", "incident_runs"} & remaining
    assert {"pipeline_runs", "pipeline_run_tasks", "lineage_edges"} <= remaining
    upgrade(database_url)
