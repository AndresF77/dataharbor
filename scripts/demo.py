"""Walk through the DataHarbor demo against a running API.

    python scripts/demo.py --token <engineer token> [--dbt-manifest services/worker/dbt/target/manifest.json]

Steps (docs/demo.md explains each one and what to look at in the web app):

1. generate the synthetic sources twice: a clean set and one with defects
2. ingest a clean business date with the worker and run the quality rules on its files
3. ingest the date whose orders file renamed `amount` -> the contract refuses it,
   the run fails and the pipeline's incident opens
4. trace the datasets downstream of `raw_orders` (needs an imported dbt manifest)
5. draft a cited run summary of the incident and accept it
6. preview a backfill of the failed date, start it from the reviewed plan and
   run it with the corrected (clean) files; run it again to show nothing lands twice
7. resolve the incident

Standard library only, except that steps 1, 2, 3 and 6 call
`python -m dataharbor_fixtures` and `python -m dataharbor_worker` with the same
interpreter, so install packages/fixtures and services/worker first. Prints what
each step did; exit code 1 if an expectation did not hold, 2 on a usage error.
Tokens are never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
PIPELINE = "ingest_raw_sources"
RAW_DATASETS = ("raw_customers", "raw_orders", "raw_payments")


class DemoError(Exception):
    """An expectation of the demo did not hold."""


@dataclass
class Api:
    base_url: str
    token: str
    workspace_id: str = ""

    def call(self, method: str, path: str, body: Any = None, *, raw: bytes | None = None,
             headers: dict[str, str] | None = None, expect: tuple[int, ...] = (200, 201)) -> Any:
        url = self.base_url.rstrip("/") + path
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Authorization", f"Bearer {self.token}")
        if body is not None:
            request.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status, payload = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, exc.read()
        except urllib.error.URLError as exc:
            raise DemoError(f"{method} {path}: API not reachable ({exc.reason})") from None
        if status not in expect:
            code = _error_code(payload)
            raise DemoError(f"{method} {path}: HTTP {status} {code}".rstrip())
        return json.loads(payload) if payload else None

    def ws(self, path: str = "") -> str:
        return f"/v1/workspaces/{self.workspace_id}{path}"


def _error_code(payload: bytes) -> str:
    try:
        error = json.loads(payload)["error"]
    except (ValueError, KeyError, TypeError):
        return ""
    reason = (error.get("details") or {}).get("reason") if isinstance(error.get("details"), dict) else None
    return f"{error.get('code', '')}{f' ({reason})' if reason else ''}"


@dataclass
class Demo:
    api: Api
    python: str
    work_dir: Path
    manifest: Path | None
    clean_dir: Path = field(init=False)
    defects_dir: Path = field(init=False)
    datasets: dict[str, dict] = field(default_factory=dict)
    pipeline_id: str = ""
    checks: list[tuple[str, bool]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.clean_dir = self.work_dir / "clean"
        self.defects_dir = self.work_dir / "defects"

    # -- helpers -----------------------------------------------------------------------

    def expect(self, label: str, ok: bool) -> None:
        self.checks.append((label, ok))
        print(f"  {'ok  ' if ok else 'FAIL'} {label}")

    def worker(self, source_dir: Path, *args: str) -> tuple[int, str]:
        env = {
            **os.environ,
            "DATAHARBOR_API_URL": self.api.base_url,
            "DATAHARBOR_API_TOKEN": self.api.token,
            "DATAHARBOR_WORKSPACE_ID": self.api.workspace_id,
            "DATAHARBOR_SOURCE_DIR": str(source_dir),
        }
        result = subprocess.run([self.python, "-m", "dataharbor_worker", *args], env=env,
                                capture_output=True, text=True, timeout=600)
        last_error = (result.stderr.strip().splitlines() or ["no output"])[-1]
        if result.returncode == 2:
            raise DemoError(f"worker {args[0]}: {last_error}")
        if args[0] == "ingest":
            try:
                json.loads(result.stdout)
            except ValueError:
                raise DemoError(f"worker ingest printed no run: {last_error}") from None
        return result.returncode, result.stdout

    def landed_files(self, dataset: str, business_date: str) -> list[dict]:
        query = urllib.parse.urlencode({"business_date": business_date, "limit": 200})
        page = self.api.call("GET", self.api.ws(f"/datasets/{self.datasets[dataset]['id']}/files?{query}"))
        return list(page["items"])

    # -- steps -------------------------------------------------------------------------

    def setup(self, workspace_slug: str) -> None:
        print("0. Workspace")
        self.api.call("GET", "/health/ready")
        workspaces = self.api.call("GET", "/v1/workspaces")
        items = workspaces["items"] if isinstance(workspaces, dict) else workspaces
        match = [w for w in items if w["slug"] == workspace_slug]
        if not match:
            raise DemoError(f"workspace {workspace_slug!r} not found; run python -m dataharbor_api.seed")
        self.api.workspace_id = match[0]["id"]
        page = self.api.call("GET", self.api.ws("/datasets?limit=200"))
        self.datasets = {d["name"]: d for d in page["items"]}
        pipelines = self.api.call("GET", self.api.ws("/pipelines"))
        pipeline_items = pipelines["items"] if isinstance(pipelines, dict) else pipelines
        self.pipeline_id = next(p["id"] for p in pipeline_items if p["name"] == PIPELINE)
        role = match[0].get("role")
        print(f"  workspace {workspace_slug} ({len(self.datasets)} datasets, signed in as {role})")
        if role not in ("engineer", "admin"):
            raise DemoError(f"the token is a {role}'s; use the engineer token printed by the seed")
        self.expect("raw datasets are registered", all(n in self.datasets for n in RAW_DATASETS))

    def generate(self) -> tuple[str, str]:
        print("1. Generate synthetic sources")
        for out, extra in ((self.clean_dir, []), (self.defects_dir, ["--defects"])):
            if not out.exists():
                subprocess.run([self.python, "-m", "dataharbor_fixtures", "generate", "--out", str(out),
                                *extra], check=True, capture_output=True, timeout=120)
        manifest = json.loads((self.defects_dir / "manifest.json").read_text())
        clean_date = manifest["business_dates"]["start"]
        renamed = next(d for d in manifest["defects"] if d["type"] == "renamed_column")
        broken_date = renamed["file"].rsplit("_", 1)[1].split(".")[0]
        print(f"  clean set {self.clean_dir}, defect set {self.defects_dir}")
        print(f"  {renamed['file']}: column {renamed['column']!r} renamed to {renamed['renamed_to']!r}")
        return clean_date, broken_date

    def ingest_clean(self, business_date: str) -> None:
        print(f"2. Ingest {business_date} (clean) and run the quality rules")
        code, out = self.worker(self.clean_dir, "ingest", "--business-date", business_date,
                                "--run-id", _run_id(business_date))
        run = json.loads(out)
        print(f"  run {run['id']}: {run['status']}")
        self.expect("the clean run succeeded", code == 0 and run["status"] == "succeeded")
        for name in ("raw_orders", "raw_payments"):
            for landed in self.landed_files(name, business_date):
                result = self.api.call(
                    "POST", self.api.ws(f"/datasets/{self.datasets[name]['id']}/files/{landed['id']}/quality-checks"))
                counts = ", ".join(f"{k} {v}" for k, v in sorted(result["counts"].items()) if v)
                print(f"  {name} {landed['original_filename']}: quality {result['status']} ({counts})")
                self.expect(f"{name} passes its quality rules", result["status"] == "passed")

    def ingest_broken(self, business_date: str) -> dict:
        print(f"3. Ingest {business_date} (orders file with a renamed column)")
        code, out = self.worker(self.defects_dir, "ingest", "--business-date", business_date,
                                "--run-id", _run_id(business_date))
        run = json.loads(out)
        for task in run["tasks"]:
            if task["status"] == "failed":
                print(f"  task {task['task_id']} failed: {task.get('message') or ''}")
        print(f"  run {run['id']}: {run['status']} — {run.get('error_summary') or ''}")
        self.expect("the run failed", code == 1 and run["status"] == "failed")
        self.expect("the failed run is counted in an incident", run.get("incident_id") is not None)
        orders_task = next(t for t in run["tasks"] if t["task_id"] == "land_raw_orders")
        self.expect("the refused orders file was not landed",
                    orders_task["status"] == "failed" and orders_task.get("landed_file_id") is None)
        incident = self.api.call("GET", self.api.ws(f"/incidents/{run['incident_id']}"))
        print(f"  {incident['reference']} {incident['status']}: {incident['title']} "
              f"({incident['failure_count']} failed run(s))")
        return dict(incident)

    def trace(self) -> None:
        print("4. Trace what raw_orders feeds")
        if self.manifest is not None:
            imported = self.api.call("POST", self.api.ws("/lineage/imports"), raw=self.manifest.read_bytes(),
                                     headers={"Content-Type": "application/json"})
            print(f"  imported dbt manifest: {imported['matched_count']} datasets matched, "
                  f"{imported['edge_count']} edges")
        lineage = self.api.call(
            "GET", self.api.ws(f"/datasets/{self.datasets['raw_orders']['id']}/lineage?direction=downstream&depth=5"))
        if lineage["current_import_id"] is None:
            print("  no lineage imported yet; pass --dbt-manifest (see docs/demo.md)")
            return
        for related in sorted(lineage["downstream"], key=lambda r: (r["distance"], r["name"])):
            print(f"  distance {related['distance']}: {related['name']} ({related['layer']})")
        names = {r["name"] for r in lineage["downstream"]}
        self.expect("stg_orders and daily_revenue are downstream of raw_orders",
                    {"stg_orders", "daily_revenue"} <= names)

    def summarise(self, incident: dict) -> None:
        print(f"5. Draft a cited summary of {incident['reference']}")
        summary = self.api.call("POST", self.api.ws(f"/incidents/{incident['id']}/summaries"))
        if summary["status"] != "draft":
            self.expect(f"a draft summary was written (got {summary['status']})", False)
            return
        statements = [summary["headline"], *summary["points"]]
        for statement in statements:
            print(f"  {statement['text']} [{', '.join(statement['citations'])}]")
        evidence_ids = {e["id"] for e in summary["evidence"]}
        self.expect("every statement cites existing evidence",
                    all(s["citations"] and set(s["citations"]) <= evidence_ids for s in statements))
        reviewed = self.api.call("POST", self.api.ws(f"/incidents/{incident['id']}/summaries/{summary['id']}/review"),
                                 {"decision": "accept"})
        self.expect("the engineer accepted the summary", reviewed["status"] == "accepted")

    def backfill(self, business_date: str) -> None:
        print(f"6. Backfill {business_date} with the corrected files")
        preview = self.api.call(
            "POST", self.api.ws("/backfills/preview"),
            {"pipeline_id": self.pipeline_id, "business_date_from": business_date,
             "business_date_to": business_date, "reason": "Orders file re-delivered with the amount column"},
            headers={"Idempotency-Key": f"demo-{uuid.uuid4()}"})
        for partition in preview["plan"]:
            print(f"  {preview['reference']} {partition['business_date']}: {partition['action']} "
                  f"({partition['reason']})")
        affected = ", ".join(f"{d['name']}@{d['distance']}" for d in preview["affected_datasets"])
        print(f"  affected datasets: {affected or 'none recorded'}")
        self.expect("the preview plans to run the failed date",
                    [p["action"] for p in preview["plan"]] == ["run"])
        started = self.api.call("POST", self.api.ws(f"/backfills/{preview['id']}/start"),
                                {"plan_sha256": preview["plan_sha256"]})
        self.expect("the backfill started from the reviewed plan", started["status"] == "started")
        code, out = self.worker(self.clean_dir, "backfill", "--backfill-id", preview["id"])
        print("  " + out.strip().replace("\n", "\n  "))
        self.expect("the backfill run succeeded", code == 0)
        after_first = len(self.landed_files("raw_orders", business_date))
        code, out = self.worker(self.clean_dir, "backfill", "--backfill-id", preview["id"])
        print("  again: " + out.strip().splitlines()[0])
        after_second = len(self.landed_files("raw_orders", business_date))
        self.expect("the corrected orders file is stored exactly once", after_first == after_second == 1)
        self.expect("running the backfill again changed nothing", code == 0 and "already_finished" in out)

    def resolve(self, incident_id: str) -> None:
        print("7. Resolve the incident")
        incident = self.api.call("GET", self.api.ws(f"/incidents/{incident_id}"))
        if incident["status"] == "resolved":
            print(f"  {incident['reference']} was already resolved")
            return
        resolved = self.api.call("POST", self.api.ws(f"/incidents/{incident_id}/resolve"),
                                 {"version": incident["version"]})
        print(f"  {resolved['reference']}: {resolved['status']}")
        self.expect("the incident is resolved", resolved["status"] == "resolved")


def _run_id(business_date: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"demo__{business_date}__{stamp}_{uuid.uuid4().hex[:6]}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api-url", default=os.environ.get("DATAHARBOR_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.environ.get("DATAHARBOR_API_TOKEN"),
                        help="engineer token printed by python -m dataharbor_api.seed "
                             "(default: DATAHARBOR_API_TOKEN)")
    parser.add_argument("--workspace", default="acme-analytics", help="workspace slug")
    parser.add_argument("--work-dir", type=Path, help="where the fixture sets go (default: a new temp dir)")
    parser.add_argument("--dbt-manifest", type=Path, help="dbt target/manifest.json to import as lineage")
    args = parser.parse_args(argv)
    if not args.token:
        parser.error("--token or DATAHARBOR_API_TOKEN is required")
    if args.dbt_manifest is not None and not args.dbt_manifest.is_file():
        parser.error(f"{args.dbt_manifest} is not a file")

    work_dir = args.work_dir or Path(tempfile.mkdtemp(prefix="dataharbor-demo-"))
    demo = Demo(Api(args.api_url, args.token), sys.executable, work_dir, args.dbt_manifest)
    try:
        demo.setup(args.workspace)
        clean_date, broken_date = demo.generate()
        demo.ingest_clean(clean_date)
        incident = demo.ingest_broken(broken_date)
        demo.trace()
        demo.summarise(incident)
        demo.backfill(broken_date)
        demo.resolve(incident["id"])
    except DemoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    failed = [label for label, ok in demo.checks if not ok]
    print(f"\n{len(demo.checks) - len(failed)}/{len(demo.checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
