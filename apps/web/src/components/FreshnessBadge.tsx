import type { DatasetFreshness } from "../api/types";
import { formatAge, FRESHNESS_LABELS } from "../lib/format";

/** Status in words (never colour alone), with the age of the last update. */
export function FreshnessBadge({
  freshness,
  loading,
}: {
  freshness: DatasetFreshness | undefined;
  loading: boolean;
}) {
  if (loading) return <span className="muted">Checking…</span>;
  if (!freshness) return <span className="muted">No rule</span>;
  return (
    <span>
      <span className={`badge badge-${freshness.status}`}>{FRESHNESS_LABELS[freshness.status]}</span>
      {freshness.status !== "unknown" && (
        <span className="muted"> · {formatAge(freshness.age_seconds)}</span>
      )}
    </span>
  );
}
