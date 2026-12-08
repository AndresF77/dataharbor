"""Recovery: restarts, model outages and retries leave consistent state behind.

State lives in the database, so a restarted API process answers replays the
same way; a summary model that times out, refuses connections or crashes
stores nothing and spends no budget, and the next call works once it is back.
"""

import logging

import pytest
from fastapi.testclient import TestClient

from dataharbor_api.config import Settings
from dataharbor_api.main import create_app
from dataharbor_api.run_summaries import MockSummaryModel, ModelUnavailable
from tests.helpers import auth
from tests.test_backfills import backfills_url, preview
from tests.test_incident_actions import act, only_incident
from tests.test_incident_summaries import ScriptedModel, draft, summaries_url
from tests.test_incidents import failed_run, get_incident
from tests.test_pipelines import finish, report
from tests.test_run_history import make_run


@pytest.fixture
def restart(database_url):
    """Builds a fresh API process on the same database."""
    clients = []

    def _restart():
        app = create_app(
            Settings(database_url=database_url, environment="test", object_store="memory")
        )
        test_client = TestClient(app)
        test_client.__enter__()
        clients.append(test_client)
        return test_client

    yield _restart
    for test_client in clients:
        test_client.__exit__(None, None, None)


@pytest.fixture
def incident(client, demo):
    failed_run(client, demo, "2026-03-01")
    failed_run(client, demo, "2026-03-02", tasks=[("land_raw_payments", "failed")])
    return only_incident(client, demo)


def test_restart_keeps_incidents_and_reuses_drafts(client, demo, incident, restart):
    summary = draft(client, demo, incident["id"]).json()

    after = restart()

    assert get_incident(after, demo, incident["id"]).json()["failure_count"] == 2
    again = draft(after, demo, incident["id"])
    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == summary["id"]


def test_restart_keeps_backfill_idempotency(client, demo, restart):
    make_run(client, demo, "2026-03-01", outcome="failed")
    first = preview(client, demo, key="replay-after-restart-1")
    assert first.status_code == 201

    after = restart()
    replay = preview(after, demo, key="replay-after-restart-1")

    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    listed = after.get(backfills_url(demo), headers=auth(demo["tokens"]["viewer"])).json()
    assert [item["id"] for item in listed["items"]] == [first.json()["id"]]


def test_run_finish_replayed_after_restart_counts_once(client, demo, restart):
    run_id = make_run(client, demo, "2026-03-01", tasks=[("land_raw_orders", "failed")])
    assert finish(client, demo, run_id, "failed").status_code == 200

    after = restart()
    replayed = finish(after, demo, run_id, "failed")
    repeated_task = report(after, demo, run_id, task_id="land_raw_orders", status="failed")

    assert replayed.status_code == 200
    assert repeated_task.status_code in (200, 201)
    assert only_incident(after, demo)["failure_count"] == 1


@pytest.mark.parametrize(
    "error",
    [
        ModelUnavailable("down"),
        TimeoutError("read timed out after 30s"),
        ConnectionRefusedError("connection refused"),
        RuntimeError("client bug while quoting land_raw_payments"),
    ],
    ids=["unavailable", "timeout", "refused", "bug"],
)
def test_any_model_failure_is_a_clean_503(client, demo, incident, error, caplog):
    client.app.state.summary_model = ScriptedModel(error=error)

    with caplog.at_level(logging.WARNING):
        response = draft(client, demo, incident["id"])

    assert response.status_code == 503
    assert response.json()["error"]["details"] == {"reason": "model_unavailable"}
    assert "summary model unavailable" in caplog.text
    assert str(error) not in caplog.text
    listed = client.get(summaries_url(demo, incident["id"]),
                        headers=auth(demo["tokens"]["viewer"])).json()
    assert listed["items"] == []


def test_model_comes_back_after_an_outage(client, demo, incident):
    client.app.state.settings.summary_daily_token_budget = 10_000
    client.app.state.summary_model = ScriptedModel(error=TimeoutError("slow"))
    for _ in range(5):
        assert draft(client, demo, incident["id"]).status_code == 503

    client.app.state.summary_model = MockSummaryModel()
    response = draft(client, demo, incident["id"])

    # Outages spent no budget, so the retry is neither refused nor double-stored.
    assert response.status_code == 201
    listed = client.get(summaries_url(demo, incident["id"]),
                        headers=auth(demo["tokens"]["viewer"])).json()
    assert [item["status"] for item in listed["items"]] == ["draft"]


def test_review_survives_a_restart_and_stays_final(client, demo, incident, restart):
    summary = draft(client, demo, incident["id"]).json()
    url = summaries_url(demo, incident["id"], f"/{summary['id']}/review")
    engineer = auth(demo["tokens"]["engineer"])
    assert client.post(url, json={"decision": "accept"}, headers=engineer).status_code == 200

    after = restart()

    again = after.post(url, json={"decision": "dismiss"}, headers=engineer)
    assert again.status_code == 409
    assert again.json()["error"]["details"]["reason"] == "summary_not_draft"


def test_incident_actions_after_restart_need_the_current_version(client, demo, incident, restart):
    acknowledged = act(client, demo, incident["id"], "acknowledge", incident["version"])
    assert acknowledged.status_code == 200

    after = restart()

    stale = act(after, demo, incident["id"], "resolve", incident["version"])
    assert stale.status_code == 409
    assert stale.json()["error"]["details"]["reason"] == "stale_version"
    current = acknowledged.json()["version"]
    assert act(after, demo, incident["id"], "resolve", current).status_code == 200
