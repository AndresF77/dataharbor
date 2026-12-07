import { ApiError } from "../api/client";
import type { IncidentAction, IncidentStatus, Role } from "../api/types";

export const INCIDENT_STATUS_LABELS: Record<IncidentStatus, string> = {
  open: "Open",
  acknowledged: "Acknowledged",
  resolved: "Resolved",
};

/** The list filter kept in `?status=`; no parameter means "unresolved". */
export type IncidentFilter = "unresolved" | IncidentStatus | "all";

export const INCIDENT_FILTERS: readonly { value: IncidentFilter; label: string }[] = [
  { value: "unresolved", label: "Unresolved (open or acknowledged)" },
  { value: "open", label: "Open" },
  { value: "acknowledged", label: "Acknowledged" },
  { value: "resolved", label: "Resolved" },
  { value: "all", label: "All" },
];

export function parseIncidentFilter(value: string | null): IncidentFilter {
  return INCIDENT_FILTERS.some((f) => f.value === value) ? (value as IncidentFilter) : "unresolved";
}

/** The `status` values the API is asked for; empty means every status. */
export function statusesFor(filter: IncidentFilter): IncidentStatus[] {
  if (filter === "unresolved") return ["open", "acknowledged"];
  if (filter === "all") return [];
  return [filter];
}

/**
 * What the caller may do next. Mirrors the API (engineers and admins; open →
 * acknowledged; open or acknowledged → resolved) so viewers are not offered
 * buttons that can only fail. The API still decides.
 */
export function allowedActions(status: IncidentStatus, role: Role | null): IncidentAction[] {
  if (role !== "engineer" && role !== "admin") return [];
  if (status === "open") return ["acknowledge", "resolve"];
  if (status === "acknowledged") return ["resolve"];
  return [];
}

export const ACTION_LABELS: Record<IncidentAction, string> = {
  acknowledge: "Acknowledge",
  resolve: "Mark resolved",
};

export interface IncidentConflict {
  reason: "stale_version" | "invalid_transition";
  status: IncidentStatus | null;
  currentVersion: number | null;
}

/** The 409 `details` of an incident action, or null for any other failure. */
export function incidentConflict(error: unknown): IncidentConflict | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const details = (error.details ?? {}) as Record<string, unknown>;
  const reason = details.reason;
  if (reason !== "stale_version" && reason !== "invalid_transition") return null;
  const status = details.status;
  return {
    reason,
    status: status === "open" || status === "acknowledged" || status === "resolved" ? status : null,
    currentVersion: typeof details.current_version === "number" ? details.current_version : null,
  };
}

/** Plain words for a refused action; the page then offers to reload. */
export function describeConflict(conflict: IncidentConflict): string {
  const now = conflict.status ? ` It is now ${INCIDENT_STATUS_LABELS[conflict.status].toLowerCase()}.` : "";
  if (conflict.reason === "stale_version") {
    return `Someone else changed this incident, or a new failure joined it, since this page loaded.${now} Reload to see the latest before trying again.`;
  }
  return `This incident can no longer be changed that way.${now} Reload to see its current state.`;
}

/**
 * "2026-03-01 12:00 UTC". The API sends ISO timestamps; ones without a zone
 * (SQLite in development) are UTC as well.
 */
export function formatTimestamp(value: string | null): string {
  if (!value) return "—";
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(value);
  const date = new Date(hasZone ? value : `${value}Z`);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}
