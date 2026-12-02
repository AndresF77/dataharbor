import type {
  DatasetPage,
  FreshnessList,
  Layer,
  Member,
  Workspace,
} from "./types";

/** A failed API call, carrying the API's error envelope when there was one. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, requestId: string | null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

interface ErrorEnvelope {
  error?: { code?: unknown; message?: unknown; request_id?: unknown };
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
  return new ApiError(response.status, code, message, requestId);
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
