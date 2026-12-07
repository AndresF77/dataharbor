"""Run a started backfill's dates with the ingestion steps.

The API creates the backfill's runs when an engineer starts a reviewed
preview (`POST …/backfills/{id}/start`): one `running` run per date, with the
orchestrator run id `backfill__BF-<n>__<date>`. This module runs each of
those that is still `running` through `ingestion.ingest` under that run id.
Starting the id again returns the existing run, task reports and landings
are idempotent, and finished runs are left alone, so running the same
backfill twice, or again after a crash halfway, never runs a date twice.
"""

import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dataharbor_worker.api_client import ApiClient
from dataharbor_worker.ingestion import PIPELINE_NAME, ingest

logger = logging.getLogger(__name__)


class BackfillError(Exception):
    """The backfill cannot be run by this worker."""


@dataclass
class DateOutcome:
    business_date: str
    run_id: str
    status: str  # the run's status after this worker is done with it
    action: str  # `ran`, or `already_finished` when another attempt finished it


@dataclass
class BackfillResult:
    backfill: dict
    dates: list[DateOutcome] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return any(d.status == "failed" for d in self.dates)


def run_backfill(client: ApiClient, source_dir: Path, backfill_id: str) -> BackfillResult:
    backfill = client.backfill(backfill_id)
    reference = backfill["reference"]
    if backfill["status"] != "started":
        raise BackfillError(f"{reference} is {backfill['status']}; start it through the API first")
    if backfill["pipeline_name"] != PIPELINE_NAME:
        raise BackfillError(
            f"{reference} belongs to pipeline {backfill['pipeline_name']!r}; "
            f"this worker runs {PIPELINE_NAME!r}"
        )

    outcomes = []
    for run in backfill["runs"]:
        if run["status"] != "running":
            outcomes.append(DateOutcome(run["business_date"], run["run_id"], run["status"],
                                        "already_finished"))
            continue
        summary = ingest(client, source_dir, date.fromisoformat(run["business_date"]),
                         run["external_run_id"], "backfill")
        if summary.run["id"] != run["run_id"]:  # the API guarantees this; never run elsewhere
            raise BackfillError(f"{reference}: run id {run['external_run_id']} moved")
        outcomes.append(DateOutcome(run["business_date"], run["run_id"], summary.status, "ran"))
        logger.info("backfill %s date=%s run=%s status=%s", backfill_id, run["business_date"],
                    run["run_id"], summary.status)
    return BackfillResult(backfill=client.backfill(backfill_id), dates=outcomes)
