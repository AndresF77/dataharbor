import { useState } from "react";
import { Link, useParams } from "react-router";
import { ApiError, changeIncident, getIncident, getWorkspace, listMembers } from "../api/client";
import type { IncidentAction, IncidentDetail as Incident, Member } from "../api/types";
import { useSession } from "../auth/session";
import { ErrorPanel } from "../components/ErrorPanel";
import { IncidentBadge } from "../components/IncidentBadge";
import {
  ACTION_LABELS,
  allowedActions,
  describeConflict,
  formatTimestamp,
  incidentConflict,
  type IncidentConflict,
} from "../lib/incidents";
import { describeError, useApi, type Load } from "../lib/useApi";

type Change =
  | { state: "idle" }
  | { state: "saving"; action: IncidentAction }
  | { state: "done"; action: IncidentAction }
  | { state: "conflict"; conflict: IncidentConflict }
  | { state: "error"; error: ApiError };

const DONE_TEXT: Record<IncidentAction, string> = {
  acknowledge: "Incident acknowledged.",
  resolve: "Incident resolved. The next failure of this pipeline opens a new incident.",
};

export function IncidentDetail() {
  const { workspaceId = "", incidentId = "" } = useParams();
  const { token, expire } = useSession();
  const [workspace] = useApi((t, signal) => getWorkspace(t, workspaceId, signal), [workspaceId]);
  const [members] = useApi((t, signal) => listMembers(t, workspaceId, signal), [workspaceId]);
  const [load, reload] = useApi(
    (t, signal) => getIncident(t, workspaceId, incidentId, signal),
    [workspaceId, incidentId],
  );
  // The answer to the last action replaces the loaded incident until the next reload.
  const [updated, setUpdated] = useState<Incident | null>(null);
  const [change, setChange] = useState<Change>({ state: "idle" });

  const listPath = `/workspaces/${workspaceId}/incidents`;

  function reloadIncident() {
    setUpdated(null);
    setChange({ state: "idle" });
    reload();
  }

  async function run(action: IncidentAction, incident: Incident) {
    if (!token) return;
    setChange({ state: "saving", action });
    try {
      const next = await changeIncident(token, workspaceId, incident.id, action, incident.version);
      setUpdated(next);
      setChange({ state: "done", action });
    } catch (error) {
      const apiError =
        error instanceof ApiError ? error : new ApiError(0, "error", "Something went wrong", null);
      if (apiError.status === 401) {
        expire();
        return;
      }
      const conflict = incidentConflict(apiError);
      setChange(conflict ? { state: "conflict", conflict } : { state: "error", error: apiError });
    }
  }

  if (load.state === "error") {
    const error =
      load.error.status === 422
        ? new ApiError(404, "not_found", "Incident not found", load.error.requestId)
        : load.error;
    return (
      <section>
        <h1>Incident</h1>
        <ErrorPanel error={error} onRetry={reloadIncident} />
        <p>
          <Link to={listPath}>Back to incidents</Link>
        </p>
      </section>
    );
  }
  if (load.state === "loading") return <p role="status">Loading incident…</p>;

  const incident = updated ?? load.data;
  const role = workspace.state === "ready" ? workspace.data.role : null;
  const actions = allowedActions(incident.status, role);
  const workspaceName = workspace.state === "ready" ? workspace.data.name : "Workspace";

  return (
    <article aria-labelledby="incident-heading">
      <p className="breadcrumb">
        <Link to="/workspaces">Workspaces</Link> /{" "}
        <Link to={`/workspaces/${workspaceId}/datasets`}>{workspaceName}</Link> /{" "}
        <Link to={listPath}>Incidents</Link> / {incident.reference}
      </p>
      <h1 id="incident-heading">
        {incident.reference}: {incident.title}
      </h1>
      <dl className="facts">
        <dt>Status</dt>
        <dd>
          <IncidentBadge status={incident.status} />
        </dd>
        <dt>Pipeline</dt>
        <dd>
          <code>{incident.pipeline_name}</code>
        </dd>
        <dt>Failed runs</dt>
        <dd>{incident.failure_count}</dd>
        <dt>First failure</dt>
        <dd>{formatTimestamp(incident.first_failed_at)}</dd>
        <dt>Latest failure</dt>
        <dd>{formatTimestamp(incident.last_failed_at)}</dd>
        <dt>Acknowledged</dt>
        <dd>{who(incident.acknowledged_at, incident.acknowledged_by_user_id, members)}</dd>
        <dt>Resolved</dt>
        <dd>{who(incident.resolved_at, incident.resolved_by_user_id, members)}</dd>
      </dl>

      <section aria-labelledby="actions-heading">
        <h2 id="actions-heading">Response</h2>
        {actions.length > 0 ? (
          <div className="toolbar">
            {actions.map((action) => (
              <button
                key={action}
                type="button"
                disabled={change.state === "saving" || change.state === "conflict"}
                onClick={() => run(action, incident)}
              >
                {change.state === "saving" && change.action === action
                  ? "Saving…"
                  : ACTION_LABELS[action]}
              </button>
            ))}
          </div>
        ) : (
          <p className="muted">
            {incident.status === "resolved"
              ? "This incident is resolved. A new failure of the pipeline opens a new incident."
              : "Engineers and admins of this workspace can acknowledge and resolve incidents."}
          </p>
        )}
        {change.state === "done" && (
          <p role="status" className="panel">
            {DONE_TEXT[change.action]}
          </p>
        )}
        {change.state === "conflict" && (
          <div role="alert" className="panel panel-error">
            <p>{describeConflict(change.conflict)}</p>
            <button type="button" onClick={reloadIncident}>
              Reload incident
            </button>
          </div>
        )}
        {change.state === "error" && (
          <p role="alert" className="field-error">
            The change was not saved: {describeError(change.error)}
            {change.error.requestId && (
              <>
                {" "}
                (request id <code>{change.error.requestId}</code>)
              </>
            )}
          </p>
        )}
      </section>

      <section aria-labelledby="runs-heading">
        <h2 id="runs-heading">Failed runs</h2>
        {incident.runs_truncated && (
          <p className="muted">Showing the {incident.runs.length} newest failed runs.</p>
        )}
        <ol className="card-list">
          {incident.runs.map((run) => (
            <li key={run.run_id}>
              <p>
                <strong>Business date {run.business_date}</strong>{" "}
                <span className="muted">
                  · {run.trigger} · finished {formatTimestamp(run.finished_at)} · run{" "}
                  <code>{run.external_run_id}</code>
                </span>
              </p>
              <p>{run.error_summary ?? <span className="muted">No error summary was reported.</span>}</p>
              {run.failed_tasks.length > 0 ? (
                <ul aria-label={`Failed tasks on ${run.business_date}`}>
                  {run.failed_tasks.map((task) => (
                    <li key={task.task_id}>
                      <code>{task.task_id}</code>
                      {task.dataset_id && (
                        <>
                          {" "}
                          (<Link to={`/workspaces/${workspaceId}/datasets/${task.dataset_id}`}>
                            dataset
                          </Link>
                          )
                        </>
                      )}
                      {task.message && <>: {task.message}</>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted">No failed task was recorded for this run.</p>
              )}
            </li>
          ))}
        </ol>
      </section>
    </article>
  );
}

function who(at: string | null, userId: string | null, members: Load<Member[]>): string {
  if (!at) return "Not yet";
  if (!userId) return `${formatTimestamp(at)} by a former member`;
  if (members.state === "loading") return `${formatTimestamp(at)} by …`;
  if (members.state === "error") return `${formatTimestamp(at)} by a workspace member`;
  const name = members.data.find((m) => m.user_id === userId)?.display_name ?? "a former member";
  return `${formatTimestamp(at)} by ${name}`;
}
