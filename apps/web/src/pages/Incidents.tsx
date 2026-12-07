import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ApiError, getWorkspace, listIncidents } from "../api/client";
import type { IncidentSummary } from "../api/types";
import { useSession } from "../auth/session";
import { ErrorPanel } from "../components/ErrorPanel";
import { IncidentBadge } from "../components/IncidentBadge";
import {
  formatTimestamp,
  INCIDENT_FILTERS,
  parseIncidentFilter,
  statusesFor,
  type IncidentFilter,
} from "../lib/incidents";
import { describeError, useApi } from "../lib/useApi";

export const INCIDENT_PAGE_SIZE = 25;

type Pages =
  | { state: "loading" }
  | { state: "error"; error: ApiError }
  | {
      state: "ready";
      /** The filter these pages were loaded for. */
      filter: IncidentFilter;
      items: IncidentSummary[];
      nextCursor: string | null;
      more: "idle" | "loading" | ApiError;
    };

const EMPTY_TEXT: Record<IncidentFilter, string> = {
  unresolved: "No unresolved incidents. Failed pipeline runs open one here.",
  open: "No open incidents.",
  acknowledged: "No acknowledged incidents.",
  resolved: "No resolved incidents yet.",
  all: "No incidents yet. Failed pipeline runs open one here.",
};

export function Incidents() {
  const { workspaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const filter = parseIncidentFilter(params.get("status"));
  const { token, expire } = useSession();

  const [workspace] = useApi((t, signal) => getWorkspace(t, workspaceId, signal), [workspaceId]);
  const [loaded, setPages] = useState<Pages>({ state: "loading" });
  // A changed filter must not show the previous filter's rows while loading.
  const pages: Pages =
    loaded.state === "ready" && loaded.filter !== filter ? { state: "loading" } : loaded;
  const [attempt, setAttempt] = useState(0);

  function fail(error: unknown): ApiError | null {
    const apiError =
      error instanceof ApiError ? error : new ApiError(0, "error", "Something went wrong", null);
    if (apiError.status === 401) {
      expire();
      return null;
    }
    return apiError;
  }

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    setPages({ state: "loading" });
    listIncidents(
      token,
      workspaceId,
      { statuses: statusesFor(filter), limit: INCIDENT_PAGE_SIZE },
      controller.signal,
    ).then(
      (page) =>
        setPages({
          state: "ready",
          filter,
          items: page.items,
          nextCursor: page.next_cursor,
          more: "idle",
        }),
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const apiError = fail(error);
        if (apiError) setPages({ state: "error", error: apiError });
      },
    );
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, workspaceId, filter, attempt]);

  async function loadMore() {
    if (!token || pages.state !== "ready" || !pages.nextCursor) return;
    const current = pages;
    setPages({ ...current, more: "loading" });
    try {
      const page = await listIncidents(token, workspaceId, {
        statuses: statusesFor(current.filter),
        limit: INCIDENT_PAGE_SIZE,
        cursor: current.nextCursor,
      });
      setPages({
        ...current,
        items: [...current.items, ...page.items],
        nextCursor: page.next_cursor,
        more: "idle",
      });
    } catch (error) {
      const apiError = fail(error);
      if (apiError) setPages({ ...current, more: apiError });
    }
  }

  function setFilter(value: string) {
    const next = new URLSearchParams(params);
    const parsed = parseIncidentFilter(value);
    if (parsed === "unresolved") next.delete("status");
    else next.set("status", parsed);
    setParams(next);
  }

  if (workspace.state === "error") {
    const error =
      workspace.error.status === 422
        ? new ApiError(404, "not_found", "Workspace not found", workspace.error.requestId)
        : workspace.error;
    return (
      <section>
        <h1>Incidents</h1>
        <ErrorPanel error={error} />
        <p>
          <Link to="/workspaces">Back to workspaces</Link>
        </p>
      </section>
    );
  }

  const title = workspace.state === "ready" ? workspace.data.name : "Workspace";

  return (
    <section aria-labelledby="incidents-heading">
      <p className="breadcrumb">
        <Link to="/workspaces">Workspaces</Link> /{" "}
        <Link to={`/workspaces/${workspaceId}/datasets`}>{title}</Link> / Incidents
      </p>
      <h1 id="incidents-heading">Incidents</h1>
      <p className="muted">
        A failed pipeline run opens an incident; later failures of the same pipeline join it until
        it is resolved.
      </p>

      <div className="toolbar">
        <label htmlFor="incident-filter">Show</label>
        <select id="incident-filter" value={filter} onChange={(e) => setFilter(e.target.value)}>
          {INCIDENT_FILTERS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      {pages.state === "loading" && <p role="status">Loading incidents…</p>}
      {pages.state === "error" && (
        <ErrorPanel error={pages.error} onRetry={() => setAttempt((n) => n + 1)} />
      )}
      {pages.state === "ready" && pages.items.length === 0 && (
        <p className="panel">{EMPTY_TEXT[filter]}</p>
      )}
      {pages.state === "ready" && pages.items.length > 0 && (
        <>
          <div className="table-scroll" tabIndex={0} aria-labelledby="incidents-heading">
            <table>
              <caption className="visually-hidden">Incidents, newest first</caption>
              <thead>
                <tr>
                  <th scope="col">Incident</th>
                  <th scope="col">Status</th>
                  <th scope="col">Pipeline</th>
                  <th scope="col">Failures</th>
                  <th scope="col">First failure</th>
                  <th scope="col">Latest failure</th>
                </tr>
              </thead>
              <tbody>
                {pages.items.map((incident) => (
                  <tr key={incident.id}>
                    <th scope="row">
                      <Link to={`/workspaces/${workspaceId}/incidents/${incident.id}`}>
                        {incident.reference}
                      </Link>{" "}
                      <span className="muted">{incident.title}</span>
                    </th>
                    <td>
                      <IncidentBadge status={incident.status} />
                    </td>
                    <td>
                      <code>{incident.pipeline_name}</code>
                    </td>
                    <td>{incident.failure_count}</td>
                    <td>{formatTimestamp(incident.first_failed_at)}</td>
                    <td>{formatTimestamp(incident.last_failed_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted" role="status">
            Showing {pages.items.length} incident{pages.items.length === 1 ? "" : "s"}
            {pages.nextCursor ? " — more available" : ""}.
          </p>
          {pages.more instanceof ApiError && (
            <p role="alert" className="field-error">
              More incidents could not be loaded: {describeError(pages.more)}
            </p>
          )}
          {pages.nextCursor && (
            <button type="button" onClick={loadMore} disabled={pages.more === "loading"}>
              {pages.more === "loading" ? "Loading…" : "Load more incidents"}
            </button>
          )}
        </>
      )}
    </section>
  );
}
