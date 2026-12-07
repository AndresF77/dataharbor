import type { IncidentStatus } from "../api/types";
import { INCIDENT_STATUS_LABELS } from "../lib/incidents";

export function IncidentBadge({ status }: { status: IncidentStatus }) {
  return <span className={`badge badge-incident-${status}`}>{INCIDENT_STATUS_LABELS[status]}</span>;
}
