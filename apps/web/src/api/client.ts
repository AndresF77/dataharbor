import type {
  Dataset,
  DatasetFreshnessDetail,
  DatasetLineage,
  DatasetPage,
  FreshnessList,
  IncidentAction,
  IncidentDetail,
  IncidentPage,
  IncidentStatus,
  Layer,
  Member,
  QualityResult,
  QualityRule,
  ResultStatus,
  Workspace,
} from "./types";

/** A failed API call, carrying the API's error envelope when there was one. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  /** The envelope's machine-readable `details`, when the API sent any. */
  readonly details: unknown;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null,
    details: unknown = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

interface ErrorEnvelope {
  error?: { code?: unknown; message?: unknown; request_id?: unknown; details?: unknown };
}

async function toApiError(response: Response): Promise<ApiError> {
  let body: ErrorEnvelope | null = null;
  try {
    body = (await response.json()) as ErrorEnvelope;
  } catch {
    body = null;
  }
  const error = body?.error;
  const code = typeof error?.code === "string" ? error.code : "error";
  const message =
    typeof error?.message === "string" ? error.message : `Request failed (${response.status})`;
  const requestId =
    typeof error?.request_id === "string"
      ? error.request_id
      : response.headers.get("x-request-id");
  return new ApiError(response.status, code, message, requestId, error?.details ?? null);
}

/** GET a JSON resource with the caller's bearer token. Network failures become status 0. */
export async function getJson<T>(path: string, token: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      headers: { Accept: "application/json", Authorization: `Bearer ${token}` },
      signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError(0, "network_error", "The DataHarbor API could not be reached", null);
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}

/** POST a JSON body with the caller's bearer token; same error handling as `getJson`. */
export async function postJson<T>(path: string, token: string, body: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network_error", "The DataHarbor API could not be reached", null);
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}

const ws = (workspaceId: string) => `/v1/workspaces/${encodeURIComponent(workspaceId)}`;

export function listWorkspaces(token: string, signal?: AbortSignal) {
  return getJson<Workspace[]>("/v1/workspaces", token, signal);
}

export function getWorkspace(token: string, workspaceId: string, signal?: AbortSignal) {
  return getJson<Workspace>(ws(workspaceId), token, signal);
}

export function listMembers(token: string, workspaceId: string, signal?: AbortSignal) {
  return getJson<Member[]>(`${ws(workspaceId)}/members`, token, signal);
}

export interface DatasetQuery {
  layer?: Layer | null;
  cursor?: string | null;
  limit?: number;
}

export function datasetsPath(workspaceId: string, query: DatasetQuery = {}): string {
  const params = new URLSearchParams();
  if (query.layer) params.set("layer", query.layer);
  if (query.limit) params.set("limit", String(query.limit));
  if (query.cursor) params.set("cursor", query.cursor);
  const qs = params.toString();
  return `${ws(workspaceId)}/datasets${qs ? `?${qs}` : ""}`;
}

export function listDatasets(
  token: string,
  workspaceId: string,
  query: DatasetQuery = {},
  signal?: AbortSignal,
) {
  return getJson<DatasetPage>(datasetsPath(workspaceId, query), token, signal);
}

export function workspaceFreshness(token: string, workspaceId: string, signal?: AbortSignal) {
  return getJson<FreshnessList>(`${ws(workspaceId)}/freshness`, token, signal);
}

const ds = (workspaceId: string, datasetId: string) =>
  `${ws(workspaceId)}/datasets/${encodeURIComponent(datasetId)}`;

export function getDataset(token: string, workspaceId: string, datasetId: string, signal?: AbortSignal) {
  return getJson<Dataset>(ds(workspaceId, datasetId), token, signal);
}

/** The dataset's freshness, or `null` when it has no freshness rule (the API answers 404). */
export async function datasetFreshness(
  token: string,
  workspaceId: string,
  datasetId: string,
  signal?: AbortSignal,
): Promise<DatasetFreshnessDetail | null> {
  try {
    return await getJson<DatasetFreshnessDetail>(
      `${ds(workspaceId, datasetId)}/freshness`,
      token,
      signal,
    );
  } catch (error) {
    // The dataset itself is loaded separately, so a 404 here can only mean "no rule".
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export function lineagePath(workspaceId: string, datasetId: string, depth: number): string {
  return `${ds(workspaceId, datasetId)}/lineage?${new URLSearchParams({ depth: String(depth) })}`;
}

export function datasetLineage(
  token: string,
  workspaceId: string,
  datasetId: string,
  depth: number,
  signal?: AbortSignal,
) {
  return getJson<DatasetLineage>(lineagePath(workspaceId, datasetId, depth), token, signal);
}

export function listQualityRules(
  token: string,
  workspaceId: string,
  datasetId: string,
  signal?: AbortSignal,
) {
  return getJson<{ items: QualityRule[] }>(`${ds(workspaceId, datasetId)}/quality-rules`, token, signal);
}

export function qualityResultsPath(
  workspaceId: string,
  datasetId: string,
  status: ResultStatus | null,
  limit: number,
): string {
  const params = new URLSearchParams({ limit: String(limit) });
  if (status) params.set("status", status);
  return `${ds(workspaceId, datasetId)}/quality-results?${params}`;
}

export function listQualityResults(
  token: string,
  workspaceId: string,
  datasetId: string,
  query: { status: ResultStatus | null; limit: number },
  signal?: AbortSignal,
) {
  return getJson<{ items: QualityResult[] }>(
    qualityResultsPath(workspaceId, datasetId, query.status, query.limit),
    token,
    signal,
  );
}

export interface IncidentQuery {
  /** Statuses to include; empty means every status. */
  statuses?: readonly IncidentStatus[];
  cursor?: string | null;
  limit?: number;
}

export function incidentsPath(workspaceId: string, query: IncidentQuery = {}): string {
  const params = new URLSearchParams();
  for (const status of query.statuses ?? []) params.append("status", status);
  if (query.limit) params.set("limit", String(query.limit));
  if (query.cursor) params.set("cursor", query.cursor);
  const qs = params.toString();
  return `${ws(workspaceId)}/incidents${qs ? `?${qs}` : ""}`;
}

export function listIncidents(
  token: string,
  workspaceId: string,
  query: IncidentQuery = {},
  signal?: AbortSignal,
) {
  return getJson<IncidentPage>(incidentsPath(workspaceId, query), token, signal);
}

const inc = (workspaceId: string, incidentId: string) =>
  `${ws(workspaceId)}/incidents/${encodeURIComponent(incidentId)}`;

export function getIncident(
  token: string,
  workspaceId: string,
  incidentId: string,
  signal?: AbortSignal,
) {
  return getJson<IncidentDetail>(inc(workspaceId, incidentId), token, signal);
}

/** Acknowledge or resolve, based on the `version` the page last showed. */
export function changeIncident(
  token: string,
  workspaceId: string,
  incidentId: string,
  action: IncidentAction,
  version: number,
) {
  return postJson<IncidentDetail>(`${inc(workspaceId, incidentId)}/${action}`, token, { version });
}
