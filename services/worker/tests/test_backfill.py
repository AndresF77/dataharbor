"""Running a started backfill end to end: API preview → start → worker → API."""

import json

import pytest

from dataharbor_worker.__main__ import main
from dataharbor_worker.backfill import BackfillError, run_backfill
from dataharbor_worker.ingestion import ingest


def engineer(api) -> dict:
    return {"Authorization": f"Bearer {api.tokens['engineer']}"}


def preview_and_start(api, first, last, start=True) -> dict:
    pipelines = api.get(f"/v1/workspaces/{api.workspace_id}/pipelines", headers=engineer(api))
    [pipeline] = [p for p in pipelines.json()["items"] if p["name"] == "ingest_raw_sources"]
    base = f"/v1/workspaces/{api.workspace_id}/backfills"
    created = api.post(f"{base}/preview", headers=engineer(api), json={
        "pipeline_id": pipeline["id"],
        "business_date_from": first.isoformat(),
        "business_date_to": last.isoformat(),
        "reason": "Corrected files re-delivered",
    })
    assert created.status_code == 201
    backfill = created.json()
    if not start:
        return backfill
    started = api.post(f"{base}/{backfill['id']}/start", headers=engineer(api),
                       json={"plan_sha256": backfill["plan_sha256"]})
    assert started.status_code == 200
    return started.json()


def landed_total(api) -> int:
    datasets = api.get(f"/v1/workspaces/{api.workspace_id}/datasets",
                       params={"layer": "raw"}, headers=engineer(api)).json()["items"]
    return sum(
        len(api.get(f"/v1/workspaces/{api.workspace_id}/datasets/{d['id']}/files",
                    headers=engineer(api)).json()["items"])
        for d in datasets
    )


@pytest.fixture
def failed_dates(worker_client, make_sources):
    """Scheduled runs on defective files: date 2 ok, dates 3 and 4 failed."""
    defective, options = make_sources(defects=True, name="defective")
    dates = options.business_dates
    statuses = [
        ingest(worker_client, defective, day, f"scheduled__{day}", "scheduled").status
        for day in dates[2:5]
    ]
    assert statuses == ["succeeded", "failed", "failed"]
    clean, _ = make_sources(name="corrected")
    return dates, clean


def test_backfill_runs_the_failed_dates_with_corrected_files(api, worker_client, failed_dates):
    dates, corrected = failed_dates
    backfill = preview_and_start(api, dates[2], dates[4])
    assert [(p["action"], p["reason"]) for p in backfill["plan"]] == [
        ("skip", "already_succeeded"), ("run", "last_run_failed"), ("run", "last_run_failed"),
    ]

    result = run_backfill(worker_client, corrected, backfill["id"])

    assert [(d.business_date, d.status, d.action) for d in result.dates] == [
        (dates[3].isoformat(), "succeeded", "ran"),
        (dates[4].isoformat(), "succeeded", "ran"),
    ]
    assert not result.failed
    assert result.backfill["progress"] == {"running": 0, "succeeded": 2, "failed": 0}
    runs = api.get(
        f"/v1/workspaces/{api.workspace_id}/pipelines/{backfill['pipeline_id']}/runs",
        params={"trigger": "backfill"}, headers=engineer(api),
    ).json()["items"]
    assert sorted(r["id"] for r in runs) == sorted(r["run_id"] for r in backfill["runs"])


def test_running_a_backfill_again_runs_nothing(api, worker_client, failed_dates):
    dates, corrected = failed_dates
    backfill = preview_and_start(api, dates[2], dates[4])
    first = run_backfill(worker_client, corrected, backfill["id"])
    landed = landed_total(api)

    again = run_backfill(worker_client, corrected, backfill["id"])

    assert [(d.status, d.action) for d in again.dates] == [
        ("succeeded", "already_finished"), ("succeeded", "already_finished"),
    ]
    assert again.backfill == first.backfill
    assert landed_total(api) == landed


def test_a_backfill_resumes_after_a_crash(api, worker_client, failed_dates):
    dates, corrected = failed_dates
    backfill = preview_and_start(api, dates[2], dates[4])
    # A first worker finished date 3, then died before date 4.
    run3 = backfill["runs"][0]
    crashed = ingest(worker_client, corrected, dates[3], run3["external_run_id"], "backfill")
    assert crashed.run["id"] == run3["run_id"]

    result = run_backfill(worker_client, corrected, backfill["id"])

    assert [(d.business_date, d.action) for d in result.dates] == [
        (dates[3].isoformat(), "already_finished"), (dates[4].isoformat(), "ran"),
    ]
    assert result.backfill["progress"]["succeeded"] == 2


def test_a_date_that_still_fails_is_reported(api, worker_client, make_sources):
    defective, options = make_sources(defects=True)
    day = options.business_dates[4]
    scheduled = ingest(worker_client, defective, day, f"scheduled__{day}", "scheduled")
    assert scheduled.status == "failed"
    backfill = preview_and_start(api, day, day)

    result = run_backfill(worker_client, defective, backfill["id"])

    assert result.failed
    assert result.backfill["progress"] == {"running": 0, "succeeded": 0, "failed": 1}


def test_only_started_backfills_run(api, worker_client, make_sources):
    sources, options = make_sources()
    backfill = preview_and_start(api, options.business_dates[0], options.business_dates[0],
                                 start=False)

    with pytest.raises(BackfillError, match="BF-1 is previewed"):
        run_backfill(worker_client, sources, backfill["id"])


def test_cli_prints_each_date_and_the_progress(api, worker_client, failed_dates, monkeypatch,
                                               capsys):
    dates, corrected = failed_dates
    backfill = preview_and_start(api, dates[2], dates[4])
    monkeypatch.setattr("dataharbor_worker.__main__.WorkerConfig.from_env",
                        lambda: type("C", (), {"client": lambda self: worker_client,
                                               "source_dir": corrected})())

    code = main(["backfill", "--backfill-id", backfill["id"]])

    lines = capsys.readouterr().out.strip().splitlines()
    assert code == 0
    assert lines[:2] == [f"{dates[3]}: succeeded (ran)", f"{dates[4]}: succeeded (ran)"]
    assert json.loads(lines[2]) == {
        "reference": "BF-1", "progress": {"running": 0, "succeeded": 2, "failed": 0},
    }


def test_cli_rejects_a_bad_id(capsys):
    with pytest.raises(SystemExit):
        main(["backfill", "--backfill-id", "BF-1"])
    assert "not a backfill id" in capsys.readouterr().err
