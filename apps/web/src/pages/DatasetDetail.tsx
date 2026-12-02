import { Link, useParams, useSearchParams } from "react-router";
import {
  ApiError,
  datasetFreshness,
  datasetLineage,
  getDataset,
  getWorkspace,
  listMembers,
  listQualityResults,
  listQualityRules,
} from "../api/client";
import {
  RESULT_STATUSES,
  type DatasetLineage,
  type LineageRelated,
  type QualityResult,
  type QualityRule,
} from "../api/types";
import { ErrorPanel } from "../components/ErrorPanel";
import { FreshnessBadge } from "../components/FreshnessBadge";
import { formatMinutes, LAYER_LABELS } from "../lib/format";
import { distanceLabel, groupByDistance, LINEAGE_DEPTHS, parseDepth } from "../lib/lineage";
import {
  describeFailures,
  describeRule,
  describeSample,
  isResultStatus,
  RESULT_LABELS,
} from "../lib/quality";
import { describeError, useApi, type Load } from "../lib/useApi";

export const RESULTS_LIMIT = 50;

/** A malformed id in the URL (422) is just another dataset or workspace that isn't there. */
function asNotFound(error: ApiError): ApiError {
  return error.status === 422
    ? new ApiError(404, "not_found", "Not found", error.requestId)
    : error;
}

function formatTimestamp(value: string): string {
  // UTC, to the minute: the same clock the API and the pipelines use.
  return `${value.slice(0, 10)} ${value.slice(11, 16)} UTC`;
}

export function DatasetDetail() {
  const { workspaceId = "", datasetId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const depth = parseDepth(params.get("depth"));
  const rawStatus = params.get("status");
  const status = isResultStatus(rawStatus) ? rawStatus : null;

  const [workspace] = useApi((t, s) => getWorkspace(t, workspaceId, s), [workspaceId]);
  const [dataset, retryDataset] = useApi(
    (t, s) => getDataset(t, workspaceId, datasetId, s),
    [workspaceId, datasetId],
  );
  const [members] = useApi((t, s) => listMembers(t, workspaceId, s), [workspaceId]);
  const [freshness] = useApi(
    (t, s) => datasetFreshness(t, workspaceId, datasetId, s),
    [workspaceId, datasetId],
  );
  const [lineage, retryLineage] = useApi(
    (t, s) => datasetLineage(t, workspaceId, datasetId, depth, s),
    [workspaceId, datasetId, depth],
  );
  const [rules, retryRules] = useApi(
    (t, s) => listQualityRules(t, workspaceId, datasetId, s),
    [workspaceId, datasetId],
  );
  const [results, retryResults] = useApi(
    (t, s) => listQualityResults(t, workspaceId, datasetId, { status, limit: RESULTS_LIMIT }, s),
    [workspaceId, datasetId, status],
  );

  function setParam(key: string, value: string | null) {
    const next = new URLSearchParams(params);
    if (value === null) next.delete(key);
    else next.set(key, value);
    setParams(next, { replace: true });
  }

  const listPath = `/workspaces/${workspaceId}/datasets`;
  const workspaceName = workspace.state === "ready" ? workspace.data.name : "Workspace";

  if (dataset.state === "error") {
    return (
      <section>
        <h1>Dataset</h1>
        <ErrorPanel error={asNotFound(dataset.error)} onRetry={retryDataset} />
        <p>
          <Link to={listPath}>Back to datasets</Link>
        </p>
      </section>
    );
  }
  if (dataset.state === "loading") {
    return <p role="status">Loading dataset…</p>;
  }

  const data = dataset.data;
  const owner =
    data.owner_user_id === null
      ? "Unassigned"
      : members.state === "ready"
        ? (members.data.find((m) => m.user_id === data.owner_user_id)?.display_name ??
          "Unknown member")
        : "…";

  return (
    <article aria-labelledby="dataset-heading">
      <p className="breadcrumb">
        <Link to="/workspaces">Workspaces</Link> / <Link to={listPath}>{workspaceName}</Link> /{" "}
        {data.name}
      </p>
      <h1 id="dataset-heading">
        <code>{data.name}</code>
      </h1>
      <dl className="facts">
        <dt>Layer</dt>
        <dd>{LAYER_LABELS[data.layer]}</dd>
        <dt>Owner</dt>
        <dd>{owner}</dd>
        <dt>Freshness SLA</dt>
        <dd>
          {data.freshness_sla_minutes === null ? "None" : formatMinutes(data.freshness_sla_minutes)}
        </dd>
        <dt>Freshness</dt>
        <dd>
          {freshness.state === "error" ? (
            <span className="muted">Could not be loaded ({describeError(freshness.error)})</span>
          ) : (
            <FreshnessBadge
              freshness={freshness.state === "ready" ? (freshness.data ?? undefined) : undefined}
              loading={freshness.state === "loading"}
            />
          )}
        </dd>
      </dl>
      <p>{data.description || <span className="muted">No description</span>}</p>

      <section aria-labelledby="lineage-heading">
        <h2 id="lineage-heading">Lineage</h2>
        <div className="toolbar">
          <label htmlFor="lineage-depth">Steps to follow</label>
          <select
            id="lineage-depth"
            value={depth}
            onChange={(e) => setParam("depth", e.target.value)}
          >
            {LINEAGE_DEPTHS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </div>
        <LineageView load={lineage} retry={retryLineage} workspaceId={workspaceId} />
      </section>

      <section aria-labelledby="rules-heading">
        <h2 id="rules-heading">Quality rules</h2>
        {rules.state === "loading" && <p role="status">Loading quality rules…</p>}
        {rules.state === "error" && <ErrorPanel error={rules.error} onRetry={retryRules} />}
        {rules.state === "ready" && <RulesTable rules={rules.data.items} />}
      </section>

      <section aria-labelledby="results-heading">
        <h2 id="results-heading">Recent quality results</h2>
        <div className="toolbar">
          <label htmlFor="result-status">Result status</label>
          <select
            id="result-status"
            value={status ?? ""}
            onChange={(e) => setParam("status", isResultStatus(e.target.value) ? e.target.value : null)}
          >
            <option value="">All results</option>
            {RESULT_STATUSES.map((value) => (
              <option key={value} value={value}>
                {RESULT_LABELS[value]}
              </option>
            ))}
          </select>
        </div>
        {results.state === "loading" && <p role="status">Loading quality results…</p>}
        {results.state === "error" && <ErrorPanel error={results.error} onRetry={retryResults} />}
        {results.state === "ready" && (
          <ResultsTable results={results.data.items} filtered={status !== null} />
        )}
      </section>
    </article>
  );
}

function RelatedList({
  title,
  related,
  workspaceId,
  empty,
}: {
  title: string;
  related: LineageRelated[];
  workspaceId: string;
  empty: string;
}) {
  const id = `lineage-${title.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <div className="lineage-side">
      <h3 id={id}>{title}</h3>
      {related.length === 0 ? (
        <p className="muted">{empty}</p>
      ) : (
        groupByDistance(related).map((group) => (
          <div key={group.distance}>
            <p className="lineage-distance">{distanceLabel(group.distance)}</p>
            <ul aria-label={`${title}: ${distanceLabel(group.distance).toLowerCase()}`}>
              {group.items.map((item) => (
                <li key={item.dataset_id}>
                  <Link to={`/workspaces/${workspaceId}/datasets/${item.dataset_id}`}>
                    <code>{item.name}</code>
                  </Link>{" "}
                  <span className="muted">· {LAYER_LABELS[item.layer] ?? item.layer}</span>
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
    </div>
  );
}

function LineageView({
  load,
  retry,
  workspaceId,
}: {
  load: Load<DatasetLineage>;
  retry: () => void;
  workspaceId: string;
}) {
  if (load.state === "loading") return <p role="status">Loading lineage…</p>;
  if (load.state === "error") return <ErrorPanel error={load.error} onRetry={retry} />;
  const lineage = load.data;
  if (lineage.current_import_id === null) {
    return (
      <p className="panel">
        No dbt manifest has been imported into this workspace yet, so lineage is not known.
      </p>
    );
  }
  if (!lineage.in_manifest) {
    return (
      <p className="panel">
        This dataset does not appear in the current dbt manifest, so it has no recorded upstream
        or downstream datasets.
      </p>
    );
  }
  return (
    <>
      <div className="lineage">
        <RelatedList
          title="Upstream"
          related={lineage.upstream}
          workspaceId={workspaceId}
          empty="Nothing feeds this dataset."
        />
        <RelatedList
          title="Downstream"
          related={lineage.downstream}
          workspaceId={workspaceId}
          empty="Nothing is built from this dataset."
        />
      </div>
      {lineage.truncated && (
        <p role="status" className="muted">
          More datasets lie beyond {lineage.depth} step{lineage.depth === 1 ? "" : "s"}. Follow
          more steps to see them.
        </p>
      )}
    </>
  );
}

function RulesTable({ rules }: { rules: QualityRule[] }) {
  if (rules.length === 0) {
    return <p className="panel">No quality rules are set up for this dataset.</p>;
  }
  return (
    <div className="table-scroll" tabIndex={0} aria-labelledby="rules-heading">
      <table>
        <caption className="visually-hidden">Quality rules, by name</caption>
        <thead>
          <tr>
            <th scope="col">Rule</th>
            <th scope="col">Checks that</th>
            <th scope="col">Severity</th>
            <th scope="col">State</th>
          </tr>
        </thead>
        <tbody>
          {rules.map((rule) => (
            <tr key={rule.id}>
              <th scope="row">
                <code>{rule.name}</code>
                {rule.description && <div className="muted">{rule.description}</div>}
              </th>
              <td>{describeRule(rule)}</td>
              <td>{rule.severity === "error" ? "Error" : "Warning"}</td>
              <td>{rule.enabled ? "Enabled" : "Disabled"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ResultsTable({ results, filtered }: { results: QualityResult[]; filtered: boolean }) {
  if (results.length === 0) {
    return (
      <p className="panel">
        {filtered
          ? "No quality results match this filter."
          : "No landed file of this dataset has been checked yet."}
      </p>
    );
  }
  return (
    <>
      <div className="table-scroll" tabIndex={0} aria-labelledby="results-heading">
        <table>
          <caption className="visually-hidden">Quality results, newest first</caption>
          <thead>
            <tr>
              <th scope="col">Checked</th>
              <th scope="col">Rule</th>
              <th scope="col">Result</th>
              <th scope="col">Failing</th>
              <th scope="col">Sample records</th>
              <th scope="col">Details</th>
            </tr>
          </thead>
          <tbody>
            {results.map((result) => (
              <tr key={result.id}>
                <td>{formatTimestamp(result.evaluated_at)}</td>
                <th scope="row">
                  <code>{result.rule_name}</code>{" "}
                  <span className="muted">
                    v{result.rule_version}
                    {result.rule_id === null ? " · rule deleted" : ""}
                  </span>
                </th>
                <td>
                  <span className={`badge badge-result-${result.status}`}>
                    {RESULT_LABELS[result.status]}
                  </span>
                  {result.status !== "pass" && (
                    <span className="muted"> · {result.severity === "error" ? "error" : "warning"}</span>
                  )}
                </td>
                <td>{describeFailures(result)}</td>
                <td>{describeSample(result) || <span className="muted">—</span>}</td>
                <td>{result.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">
        Showing the {results.length} newest result{results.length === 1 ? "" : "s"}
        {results.length === RESULTS_LIMIT ? ` (at most ${RESULTS_LIMIT})` : ""}.
      </p>
    </>
  );
}
