import type { FreshnessStatus, Layer } from "../api/types";

/** "90" → "1 h 30 min"; whole days and hours first, zero parts left out. */
export function formatMinutes(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes < 0) return "—";
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = Math.round(minutes % 60);
  const parts: string[] = [];
  if (days) parts.push(`${days} d`);
  if (hours) parts.push(`${hours} h`);
  if (mins || parts.length === 0) parts.push(`${mins} min`);
  return parts.join(" ");
}

/** Age of the newest update, in the coarsest unit that keeps it readable. */
export function formatAge(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return "never updated";
  if (seconds < 60) return "under a minute ago";
  return `${formatMinutes(Math.floor(seconds / 60))} ago`;
}

export const LAYER_LABELS: Record<Layer, string> = {
  raw: "Raw",
  staging: "Staging",
  mart: "Mart",
};

export const FRESHNESS_LABELS: Record<FreshnessStatus, string> = {
  fresh: "Fresh",
  warning: "Warning",
  stale: "Stale",
  unknown: "No data yet",
};

export function isLayer(value: string | null): value is Layer {
  return value === "raw" || value === "staging" || value === "mart";
}
