import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import {
  ApiError,
  getWorkspace,
  listDatasets,
  listMembers,
  workspaceFreshness,
} from "../api/client";
import { LAYERS, type Dataset, type DatasetFreshness, type Layer } from "../api/types";
import { useSession } from "../auth/session";
import { ErrorPanel } from "../components/ErrorPanel";
import { FreshnessBadge } from "../components/FreshnessBadge";
import { formatMinutes, isLayer, LAYER_LABELS } from "../lib/format";
import { describeError, useApi } from "../lib/useApi";

export const PAGE_SIZE = 25;

type Pages =
  | { state: "loading" }
  | { state: "error"; error: ApiError }
  | {
      state: "ready";
      /** The layer filter these pages were loaded for. */
      layer: Layer | null;
      items: Dataset[];
      nextCursor: string | null;
      more: "idle" | "loading" | ApiError;
    };

export function Datasets() {
  const { workspaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const rawLayer = params.get("layer");
  const layer = isLayer(rawLayer) ? rawLayer : null;
  const { token, expire } = useSession();

  const [workspace] = useApi(
    (t, signal) => getWorkspace(t, workspaceId, signal),
    [workspaceId],
  );
  const [freshness] = useApi(
    (t, signal) => workspaceFreshness(t, workspaceId, signal),
    [workspaceId],
  );
  const [members] = useApi((t, signal) => listMembers(t, workspaceId, signal), [workspaceId]);

  const [loaded, setPages] = useState<Pages>({ state: "loading" });
  // Until the effect below starts loading, a changed filter must not show the previous rows.
  const pages: Pages =
    loaded.state === "ready" && loaded.layer !== layer ? { state: "loading" } : loaded;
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
    listDatasets(token, workspaceId, { layer, limit: PAGE_SIZE }, controller.signal).then(
      (page) =>
        setPages({
          state: "ready",
          layer,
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
  }, [token, workspaceId, layer, attempt]);

  async function loadMore() {
    if (!token || pages.state !== "ready" || !pages.nextCursor) return;
    const current = pages;
    setPages({ ...current, more: "loading" });
    try {
      const page = await listDatasets(token, workspaceId, {
        layer,
        limit: PAGE_SIZE,
        cursor: current.nextCursor,
      });
      setPages({
        state: "ready",
        layer: current.layer,
        items: [...current.items, ...page.items],
        nextCursor: page.next_cursor,
        more: "idle",
      });
    } catch (error) {
      const apiError = fail(error);
      if (apiError) setPages({ ...current, more: apiError });
    }
  }

  const freshnessById = useMemo(() => {
    const map = new Map<string, DatasetFreshness>();
    if (freshness.state === "ready") {
      for (const item of freshness.data.items) map.set(item.dataset_id, item);
    }
    return map;
  }, [freshness]);

  const ownerNames = useMemo(() => {
    const map = new Map<string, string>();
    if (members.state === "ready") {
      for (const member of members.data) map.set(member.user_id, member.display_name);
    }
    return map;
  }, [members]);

  function setLayer(value: string) {
    const next = new URLSearchParams(params);
    if (isLayer(value)) next.set("layer", value);
    else next.delete("layer");
    setParams(next);
  }

  if (workspace.state === "error") {
    // A malformed id in the URL (422) is just another workspace that isn't there.
    const error =
      workspace.error.status === 422
        ? new ApiError(404, "not_found", "Workspace not found", workspace.error.requestId)
        : workspace.error;
    return (
      <section>
        <h1>Datasets</h1>
        <ErrorPanel error={error} />
        <p>
          <Link to="/workspaces">Back to workspaces</Link>
        </p>
      </section>
    );
  }

  const title = workspace.state === "ready" ? workspace.data.name : "Workspace";

  return (
    <section aria-labelledby="datasets-heading">
      <p className="breadcrumb">
        <Link to="/workspaces">Workspaces</Link> / {title}
      </p>
      <h1 id="datasets-heading">Datasets</h1>
      {workspace.state === "ready" && (
        <p className="muted">Your role: {workspace.data.role}</p>
      )}
      <p>
        <Link to={`/workspaces/${workspaceId}/incidents`}>Pipeline incidents</Link>
      </p>

      {freshness.state === "ready" && <FreshnessSummary counts={freshness.data.counts} />}
      {freshness.state === "error" && (
        <p role="status" className="panel">
          Freshness could not be loaded ({describeError(freshness.error)}). Datasets are still listed.
        </p>
      )}

      <div className="toolbar">
        <label htmlFor="layer-filter">Layer</label>
        <select id="layer-filter" value={layer ?? ""} onChange={(e) => setLayer(e.target.value)}>
          <option value="">All layers</option>
          {LAYERS.map((value) => (
            <option key={value} value={value}>
              {LAYER_LABELS[value]}
            </option>
          ))}
        </select>
      </div>

      {pages.state === "loading" && <p role="status">Loading datasets…</p>}
      {pages.state === "error" && (
        <ErrorPanel error={pages.error} onRetry={() => setAttempt((n) => n + 1)} />
      )}
      {pages.state === "ready" && pages.items.length === 0 && (
        <p className="panel">
          {layer
            ? `No ${LAYER_LABELS[layer].toLowerCase()} datasets are registered.`
            : "No datasets are registered in this workspace yet."}
        </p>
      )}
      {pages.state === "ready" && pages.items.length > 0 && (
        <>
          <div className="table-scroll" tabIndex={0} aria-labelledby="datasets-heading">
            <table>
              <caption className="visually-hidden">
                Datasets{layer ? ` in the ${LAYER_LABELS[layer].toLowerCase()} layer` : ""}, by name
              </caption>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Layer</th>
                  <th scope="col">Freshness</th>
                  <th scope="col">Freshness SLA</th>
                  <th scope="col">Owner</th>
                  <th scope="col">Description</th>
                </tr>
              </thead>
              <tbody>
                {pages.items.map((dataset) => (
                  <tr key={dataset.id}>
                    <th scope="row">
                      <Link to={`/workspaces/${workspaceId}/datasets/${dataset.id}`}>
                        <code>{dataset.name}</code>
                      </Link>
                    </th>
                    <td>{LAYER_LABELS[dataset.layer]}</td>
                    <td>
                      <FreshnessBadge
                        freshness={freshnessById.get(dataset.id)}
                        loading={freshness.state === "loading"}
                      />
                    </td>
                    <td>
                      {dataset.freshness_sla_minutes === null
                        ? "None"
                        : formatMinutes(dataset.freshness_sla_minutes)}
                    </td>
                    <td>
                      {dataset.owner_user_id
                        ? (ownerNames.get(dataset.owner_user_id) ?? "Unknown member")
                        : "Unassigned"}
                    </td>
                    <td>{dataset.description || <span className="muted">No description</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted" role="status">
            Showing {pages.items.length} dataset{pages.items.length === 1 ? "" : "s"}
            {pages.nextCursor ? " — more available" : ""}.
          </p>
          {pages.more instanceof ApiError && (
            <p role="alert" className="field-error">
              More datasets could not be loaded: {describeError(pages.more)}
            </p>
          )}
          {pages.nextCursor && (
            <button type="button" onClick={loadMore} disabled={pages.more === "loading"}>
              {pages.more === "loading" ? "Loading…" : "Load more datasets"}
            </button>
          )}
        </>
      )}
    </section>
  );
}

function FreshnessSummary({ counts }: { counts: Record<string, number> }) {
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  if (total === 0) {
    return <p className="muted">No freshness rules are set up yet.</p>;
  }
  return (
    <ul className="summary" aria-label="Freshness of datasets with a rule">
      <li>
        <strong>{counts.stale ?? 0}</strong> stale
      </li>
      <li>
        <strong>{counts.warning ?? 0}</strong> warning
      </li>
      <li>
        <strong>{counts.fresh ?? 0}</strong> fresh
      </li>
      <li>
        <strong>{counts.unknown ?? 0}</strong> no data yet
      </li>
    </ul>
  );
}
