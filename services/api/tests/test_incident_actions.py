import logging

import pytest

from tests.helpers import add_user, auth
from tests.test_incidents import failed_run, get_incident, incidents_url, list_incidents


def act(client, demo, incident_id, action, version, role="engineer"):
    return client.post(
        incidents_url(demo, f"/{incident_id}/{action}"),
        json={"version": version},
        headers=auth(demo["tokens"][role]),
    )


def only_incident(client, demo):
    [incident] = list_incidents(client, demo).json()["items"]
    return incident


def test_acknowledge_open_incident(client, demo):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)

    response = act(client, demo, incident["id"], "acknowledge", 1)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "acknowledged"
    assert body["version"] == 2
    assert body["acknowledged_at"] is not None
    assert body["acknowledged_by_user_id"] is not None
    assert body["resolved_at"] is None
    assert len(body["runs"]) == 1
    assert get_incident(client, demo, incident["id"]).json() == body


def test_resolve_acknowledged_incident(client, demo):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)
    acknowledged = act(client, demo, incident["id"], "acknowledge", 1).json()

    response = act(client, demo, incident["id"], "resolve", 2, role="admin")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "resolved"
    assert body["version"] == 3
    assert body["acknowledged_at"] == acknowledged["acknowledged_at"]
    assert body["acknowledged_by_user_id"] == acknowledged["acknowledged_by_user_id"]
    assert body["resolved_by_user_id"] != body["acknowledged_by_user_id"]
    assert body["resolved_at"] is not None


def test_resolving_an_open_incident_acknowledges_it_too(client, demo):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)

    body = act(client, demo, incident["id"], "resolve", 1).json()

    assert body["status"] == "resolved"
    assert body["acknowledged_at"] == body["resolved_at"]
    assert body["acknowledged_by_user_id"] == body["resolved_by_user_id"]


def test_failure_after_resolving_opens_a_new_incident(client, demo):
    failed_run(client, demo, "2026-03-01")
    first = only_incident(client, demo)
    act(client, demo, first["id"], "resolve", 1)

    failed_run(client, demo, "2026-03-02")

    newest, oldest = list_incidents(client, demo).json()["items"]
    assert (newest["reference"], newest["status"], newest["version"]) == ("INC-2", "open", 1)
    assert (oldest["reference"], oldest["status"]) == ("INC-1", "resolved")
    assert oldest["failure_count"] == 1


def test_stale_version_is_refused_without_change(client, demo):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)
    failed_run(client, demo, "2026-03-02")  # joins: version 2

    response = act(client, demo, incident["id"], "acknowledge", 1)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "conflict"
    assert error["details"] == {
        "reason": "stale_version", "status": "open", "current_version": 2,
    }
    assert get_incident(client, demo, incident["id"]).json()["status"] == "open"


@pytest.mark.parametrize(
    ("steps", "action", "status"),
    [
        (["acknowledge"], "acknowledge", "acknowledged"),
        (["resolve"], "acknowledge", "resolved"),
        (["resolve"], "resolve", "resolved"),
    ],
)
def test_invalid_transitions_are_refused(client, demo, steps, action, status):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)
    version = 1
    for step in steps:
        version = act(client, demo, incident["id"], step, version).json()["version"]

    response = act(client, demo, incident["id"], action, version)

    assert response.status_code == 409
    assert response.json()["error"]["details"] == {
        "reason": "invalid_transition", "status": status, "current_version": version,
    }
    assert get_incident(client, demo, incident["id"]).json()["version"] == version


def test_viewer_cannot_change_incidents(client, demo):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)

    for action in ("acknowledge", "resolve"):
        assert act(client, demo, incident["id"], action, 1, role="viewer").status_code == 403
    assert only_incident(client, demo)["status"] == "open"


def test_actions_are_workspace_scoped(client, demo):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)
    _, outsider = add_user(client, "olga.outsider@example.test")
    other = client.post(
        "/v1/workspaces", json={"slug": "other-team", "name": "Other team"}, headers=auth(outsider)
    ).json()

    assert client.post(
        incidents_url(demo, f"/{incident['id']}/acknowledge"), json={"version": 1}
    ).status_code == 401
    assert client.post(
        incidents_url(demo, f"/{incident['id']}/acknowledge"),
        json={"version": 1}, headers=auth(outsider),
    ).status_code == 404
    assert client.post(
        f"/v1/workspaces/{other['id']}/incidents/{incident['id']}/resolve",
        json={"version": 1}, headers=auth(outsider),
    ).status_code == 404
    unknown = "00000000-0000-0000-0000-000000000000"
    assert act(client, demo, unknown, "acknowledge", 1).status_code == 404
    assert only_incident(client, demo)["status"] == "open"


@pytest.mark.parametrize("body", [{}, {"version": 0}, {"version": "x"}])
def test_version_is_required(client, demo, body):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)

    response = client.post(
        incidents_url(demo, f"/{incident['id']}/acknowledge"),
        json=body, headers=auth(demo["tokens"]["engineer"]),
    )

    assert response.status_code == 422


def test_action_log_lines_carry_ids_only(client, demo, caplog):
    failed_run(client, demo, "2026-03-01")
    incident = only_incident(client, demo)
    caplog.set_level(logging.INFO, logger="dataharbor_api")

    act(client, demo, incident["id"], "acknowledge", 1)

    [message] = [
        r.getMessage() for r in caplog.records if r.name == "dataharbor_api.incidents"
    ]
    assert message.startswith("incident acknowledged ")
    assert incident["id"] in message and "version=2" in message
    assert "@" not in message
