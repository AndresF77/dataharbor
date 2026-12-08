"""Scale: bounded evidence, constant query counts and complete paging as history grows.

The API answers from a handful of statements however many runs an incident has,
the summary prompt never grows past its caps, and keyset pages over many
incidents neither skip nor repeat.
"""

from contextlib import contextmanager
from datetime import date, timedelta

from sqlalchemy import event

from dataharbor_api.run_summaries import (
    MAX_EVIDENCE_TEXT,
    MAX_RUNS,
    MAX_TASKS_PER_RUN,
    MockSummaryModel,
)
from tests.helpers import auth
from tests.test_incident_actions import act, only_incident
from tests.test_incident_summaries import ScriptedModel, draft, summaries_url
from tests.test_incidents import failed_run, get_incident, list_incidents
from tests.test_pipelines import finish, report
from tests.test_run_history import make_run


def day(offset: int) -> str:
    return (date(2026, 1, 1) + timedelta(days=offset)).isoformat()


@contextmanager
def counted_statements(client):
    """Counts SQL statements sent while the block runs."""
    statements: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = client.app.state.database.engine
    event.listen(engine, "before_cursor_execute", before)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", before)


def wide_failure(client, demo, offset: int, tasks: int) -> str:
    """A failed run with `tasks` failed tasks and a long error summary."""
    run_id = make_run(client, demo, day(offset))
    for i in range(tasks):
        assert report(client, demo, run_id, task_id=f"land_part_{i:02d}", status="failed",
                      message="partition write failed " + "x" * 450).status_code == 201
    assert finish(client, demo, run_id, "failed", error_summary="y" * 500).status_code == 200
    return run_id


class RecordingModel(MockSummaryModel):
    """The mock, keeping the last request it was given."""

    version = "recording"

    def summarize(self, request):
        self.request = request
        return super().summarize(request)


def test_summary_evidence_stays_capped_on_a_long_incident(client, demo):
    for offset in range(MAX_RUNS + 5):
        failed_run(client, demo, day(offset))
    wide_failure(client, demo, MAX_RUNS + 5, tasks=MAX_TASKS_PER_RUN + 5)  # newest date
    incident = only_incident(client, demo)
    model = RecordingModel()
    client.app.state.summary_model = model

    response = draft(client, demo, incident["id"])

    assert response.status_code == 201
    evidence = response.json()["evidence"]
    runs = [e for e in evidence if e["kind"] == "run"]
    tasks = [e for e in evidence if e["kind"] == "task"]
    assert len(runs) == MAX_RUNS
    newest = runs[0]["run_id"]
    assert len([t for t in tasks if t["run_id"] == newest]) == MAX_TASKS_PER_RUN
    assert len(tasks) == MAX_TASKS_PER_RUN + (MAX_RUNS - 1)
    assert model.request.evidence.runs_omitted == 6
    assert model.request.evidence.tasks_omitted == 5
    # Each untrusted text is at most MAX_EVIDENCE_TEXT inside its item's fixed sentence.
    wide = [e for e in evidence if e["run_id"] == newest]
    assert all(len(e["text"]) <= MAX_EVIDENCE_TEXT + 150 for e in wide)
    # Caps bound the prompt: 26 runs and 15 tasks fit in a few thousand tokens.
    assert len(model.request.rendered()) < 40_000


def test_summary_and_detail_queries_do_not_grow_with_runs(client, demo):
    failed_run(client, demo, day(0))
    incident = only_incident(client, demo)
    client.app.state.summary_model = ScriptedModel(raw="not json")

    def statements_for_detail_and_draft() -> tuple[int, int]:
        with counted_statements(client) as detail:
            assert get_incident(client, demo, incident["id"]).status_code == 200
        with counted_statements(client) as summary:
            assert draft(client, demo, incident["id"]).status_code == 502
        return len(detail), len(summary)

    small = statements_for_detail_and_draft()
    for offset in range(1, 30):
        wide_failure(client, demo, offset, tasks=3)
    large = statements_for_detail_and_draft()

    assert large == small


def only_incident_open(client, demo):
    [incident] = list_incidents(client, demo, status="open").json()["items"]
    return incident


def test_incident_pages_cover_many_incidents_exactly_once(client, demo):
    for offset in range(30):
        failed_run(client, demo, day(offset))
        incident = only_incident_open(client, demo)
        assert act(client, demo, incident["id"], "resolve", incident["version"]).status_code == 200

    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 7, **({"cursor": cursor} if cursor else {})}
        page = list_incidents(client, demo, **params).json()
        seen += [item["number"] for item in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == list(range(30, 0, -1))
    assert pages == 5
    assert list_incidents(client, demo, limit=201).status_code == 422


def test_summary_list_is_bounded(client, demo):
    failed_run(client, demo, day(0))
    incident = only_incident(client, demo)
    client.app.state.summary_model = ScriptedModel(raw="nope", tokens=(1, 1))
    for _ in range(52):  # failed replies are never reused, so each call stores a row
        assert draft(client, demo, incident["id"]).status_code == 502
    url = summaries_url(demo, incident["id"])
    viewer = auth(demo["tokens"]["viewer"])

    full = client.get(url, params={"limit": 50}, headers=viewer).json()

    assert len(full["items"]) == 50
    assert full["truncated"] is True
    assert len(client.get(url, headers=viewer).json()["items"]) == 20
    assert client.get(url, params={"limit": 51}, headers=viewer).status_code == 422
