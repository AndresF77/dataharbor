import json
import logging
import uuid

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError

from dataharbor_api.migrations import downgrade, upgrade
from dataharbor_api.models import IncidentSummaryDraft
from dataharbor_api.run_summaries import MockSummaryModel, ModelReply, ModelUnavailable
from tests.helpers import add_user, auth
from tests.test_incident_actions import act, only_incident
from tests.test_incidents import failed_run
from tests.test_pipelines import finish, report
from tests.test_run_history import make_run


def summaries_url(demo, incident_id, suffix=""):
    return f"/v1/workspaces/{demo['workspace_id']}/incidents/{incident_id}/summaries{suffix}"


def draft(client, demo, incident_id, role="engineer"):
    return client.post(summaries_url(demo, incident_id), headers=auth(demo["tokens"][role]))


def review(client, demo, incident_id, summary_id, decision, role="engineer"):
    return client.post(
        summaries_url(demo, incident_id, f"/{summary_id}/review"),
        json={"decision": decision},
        headers=auth(demo["tokens"][role]),
    )


class ScriptedModel:
    """Returns a fixed reply (or raises) and counts calls."""

    name = "scripted"
    version = "1"

    def __init__(self, raw=None, error=None, tokens=(100, 20)):
        self.raw, self.error, self.tokens, self.calls = raw, error, tokens, 0

    def summarize(self, request):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return ModelReply(self.raw, *self.tokens)


@pytest.fixture
def incident(client, demo):
    first = make_run(client, demo, "2026-03-01",
                     tasks=[("land_raw_orders", "succeeded")])
    report(client, demo, first, task_id="land_raw_payments", status="failed",
           message="timeout talking to postgresql://etl:hunter2@db/wh")
    finish(client, demo, first, "failed", error_summary="payments landing failed password=hunter2")
    failed_run(client, demo, "2026-03-02", tasks=[("land_raw_payments", "failed")])
    return only_incident(client, demo)


def test_engineer_drafts_a_cited_summary(client, demo, incident):
    response = draft(client, demo, incident["id"])

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["incident_reference"] == "INC-1"
    assert body["incident_version"] == 2
    assert body["outdated"] is False
    assert body["model"] == {"name": "mock-summarizer", "version": "1"}
    assert body["prompt_version"] == "run-summary.v1"
    assert body["headline"]["citations"] == ["E1"]
    assert body["points"] == [
        {"text": "Task land_raw_payments failed on business dates 2026-03-01, 2026-03-02.",
         "citations": ["E3", "E5"]},
    ]
    assert [e["kind"] for e in body["evidence"]] == ["incident", "run", "task", "run", "task"]
    assert body["evidence"][1]["run_id"] == incident["last_run_id"]
    assert body["evidence"][2]["task_id"] == "land_raw_payments"
    assert body["error_codes"] is None
    assert body["input_tokens"] > 0 and body["output_tokens"] > 0
    assert body["reviewed_at"] is None
    stored = json.dumps(body["evidence"])
    assert "hunter2" not in stored and "[redacted]" in stored
    read = client.get(summaries_url(demo, incident["id"], f"/{body['id']}"),
                      headers=auth(demo["tokens"]["viewer"]))
    assert read.json() == body


def test_same_evidence_reuses_the_draft(client, demo, incident):
    first = draft(client, demo, incident["id"]).json()
    model = ScriptedModel(raw="unused")

    again = draft(client, demo, incident["id"])

    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == first
    client.app.state.summary_model = model
    assert draft(client, demo, incident["id"]).status_code == 502  # other model → new call
    assert model.calls == 1


def test_new_failure_means_new_evidence_and_an_outdated_draft(client, demo, incident):
    first = draft(client, demo, incident["id"]).json()
    failed_run(client, demo, "2026-03-03", tasks=[("land_raw_orders", "failed")])

    second = draft(client, demo, incident["id"])

    assert second.status_code == 201
    assert second.json()["evidence_sha256"] != first["evidence_sha256"]
    assert second.json()["incident_version"] == 3
    items = client.get(summaries_url(demo, incident["id"]),
                       headers=auth(demo["tokens"]["viewer"])).json()
    assert items["truncated"] is False
    assert [(i["id"], i["outdated"]) for i in items["items"]] == [
        (second.json()["id"], False), (first["id"], True),
    ]
    refused = review(client, demo, incident["id"], first["id"], "accept")
    assert refused.status_code == 409
    assert refused.json()["error"]["details"]["reason"] == "summary_outdated"
    assert review(client, demo, incident["id"], first["id"], "dismiss").status_code == 200


def test_review_accepts_or_dismisses_a_draft_once(client, demo, incident):
    summary = draft(client, demo, incident["id"]).json()

    accepted = review(client, demo, incident["id"], summary["id"], "accept", role="admin")

    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["reviewed_at"] is not None
    assert accepted.json()["reviewed_by_user_id"] is not None
    again = review(client, demo, incident["id"], summary["id"], "dismiss")
    assert again.status_code == 409
    assert again.json()["error"]["details"] == {"reason": "summary_not_draft", "status": "accepted"}
    # An accepted summary of the same evidence is still reused.
    assert draft(client, demo, incident["id"]).json()["id"] == summary["id"]


def test_accepting_changes_nothing_else(client, demo, incident):
    summary = draft(client, demo, incident["id"]).json()
    review(client, demo, incident["id"], summary["id"], "accept")

    after = only_incident(client, demo)
    assert after == incident


@pytest.mark.parametrize(
    ("raw", "codes"),
    [
        ("Sure! Here is the summary.", ["invalid_json"]),
        ('{"headline": {"text": "ok", "citations": ["E1"]}, "points": []}', ["invalid_shape"]),
        (json.dumps({"headline": {"text": "ok", "citations": ["E1"]},
                     "points": [{"text": "Run 9 failed", "citations": ["E42"]}]}),
         ["uncited_number", "unknown_citation"]),
    ],
)
def test_invalid_model_output_is_stored_as_failed(client, demo, incident, raw, codes, caplog):
    client.app.state.summary_model = ScriptedModel(raw=raw)

    with caplog.at_level(logging.INFO):
        response = draft(client, demo, incident["id"])

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "bad_gateway"
    assert error["details"]["reason"] == "model_output_invalid"
    assert error["details"]["codes"] == codes
    stored = client.get(summaries_url(demo, incident["id"], f"/{error['details']['summary_id']}"),
                        headers=auth(demo["tokens"]["viewer"])).json()
    assert stored["status"] == "failed"
    assert stored["error_codes"] == codes
    assert stored["headline"] is None and stored["points"] is None
    assert (stored["input_tokens"], stored["output_tokens"]) == (100, 20)
    assert raw not in caplog.text
    assert review(client, demo, incident["id"], stored["id"], "accept").status_code == 409


def test_failed_reply_is_not_reused(client, demo, incident):
    model = ScriptedModel(raw="nope")
    client.app.state.summary_model = model
    draft(client, demo, incident["id"])
    draft(client, demo, incident["id"])
    assert model.calls == 2


def test_model_unavailable_stores_nothing(client, demo, incident):
    client.app.state.summary_model = ScriptedModel(error=ModelUnavailable("down"))

    response = draft(client, demo, incident["id"])

    assert response.status_code == 503
    assert response.json()["error"]["details"] == {"reason": "model_unavailable"}
    listed = client.get(summaries_url(demo, incident["id"]), headers=auth(demo["tokens"]["viewer"]))
    assert listed.json()["items"] == []


def test_summaries_turned_off(client, demo, incident):
    client.app.state.summary_model = None
    response = draft(client, demo, incident["id"])
    assert response.status_code == 503
    assert response.json()["error"]["details"]["reason"] == "model_unavailable"


def test_daily_token_budget_is_enforced(client, demo, incident):
    client.app.state.settings.summary_daily_token_budget = 1_000
    model = ScriptedModel(raw="bad", tokens=(600, 100))
    client.app.state.summary_model = model

    assert draft(client, demo, incident["id"]).status_code == 502  # 700 used
    refused = draft(client, demo, incident["id"])

    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "too_many_requests"
    assert refused.json()["error"]["details"]["reason"] == "budget_exceeded"
    assert refused.json()["error"]["details"]["used"] == 700
    assert model.calls == 1


def test_roles_and_workspace_scope(client, demo, incident):
    assert draft(client, demo, incident["id"], role="viewer").status_code == 403
    summary = draft(client, demo, incident["id"]).json()
    assert review(client, demo, incident["id"], summary["id"], "accept",
                  role="viewer").status_code == 403
    assert client.post(summaries_url(demo, incident["id"])).status_code == 401

    _, outsider = add_user(client, "outsider@example.com")
    assert client.get(summaries_url(demo, incident["id"]),
                      headers=auth(outsider)).status_code == 404
    assert client.get(summaries_url(demo, uuid.uuid4()),
                      headers=auth(demo["tokens"]["viewer"])).status_code == 404
    assert client.get(summaries_url(demo, incident["id"], f"/{uuid.uuid4()}"),
                      headers=auth(demo["tokens"]["viewer"])).status_code == 404


def test_review_body_is_strict(client, demo, incident):
    summary = draft(client, demo, incident["id"]).json()
    url = summaries_url(demo, incident["id"], f"/{summary['id']}/review")
    for body in ({"decision": "approve"}, {"decision": "accept", "status": "accepted"}, {}):
        response = client.post(url, json=body, headers=auth(demo["tokens"]["engineer"]))
        assert response.status_code == 422


def test_logs_carry_ids_not_text(client, demo, incident, caplog):
    with caplog.at_level(logging.INFO):
        summary = draft(client, demo, incident["id"]).json()
    assert f"summary drafted summary={summary['id']}" in caplog.text
    assert "land_raw_payments" not in caplog.text
    assert summary["headline"]["text"] not in caplog.text


def test_resolved_incident_can_still_be_summarised(client, demo, incident):
    act(client, demo, incident["id"], "resolve", incident["version"])
    response = draft(client, demo, incident["id"])
    assert response.status_code == 201
    assert "is resolved" in response.json()["evidence"][0]["text"]


def test_database_checks_tie_status_to_columns(client, demo, incident, database_url):
    summary = draft(client, demo, incident["id"]).json()
    with client.app.state.database.new_session() as session:
        row = session.get(IncidentSummaryDraft, uuid.UUID(summary["id"]))
        row.status = "failed"
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        row = session.get(IncidentSummaryDraft, uuid.UUID(summary["id"]))
        row.status = "accepted"  # without reviewed_at
        with pytest.raises(IntegrityError):
            session.commit()


def test_migration_0014_down_and_up(client, demo, incident, database_url):
    draft(client, demo, incident["id"])

    def tables():
        engine = create_engine(database_url)
        try:
            return set(inspect(engine).get_table_names())
        finally:
            engine.dispose()

    downgrade(database_url, "0013")
    assert "incident_summaries" not in tables()
    assert "incidents" in tables()
    upgrade(database_url)
    assert "incident_summaries" in tables()
    assert client.get(summaries_url(demo, incident["id"]),
                      headers=auth(demo["tokens"]["viewer"])).json()["items"] == []


def test_mock_is_the_default_model(client):
    assert isinstance(client.app.state.summary_model, MockSummaryModel)
