// Shapes returned by services/api (see its OpenAPI at /v1/openapi.json).

export type Role = "viewer" | "engineer" | "admin";
export type Layer = "raw" | "staging" | "mart";
export type FreshnessStatus = "fresh" | "warning" | "stale" | "unknown";

export const LAYERS: readonly Layer[] = ["raw", "staging", "mart"];

export interface Workspace {
  id: string;
  slug: string;
  name: string;
  role: Role;
  created_at: string;
}

export interface Dataset {
  id: string;
  name: string;
  layer: Layer;
  description: string;
  owner_user_id: string | null;
  freshness_sla_minutes: number | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface DatasetPage {
  items: Dataset[];
  next_cursor: string | null;
}

export interface Member {
  user_id: string;
  email: string;
  display_name: string;
  role: Role;
}

export interface DatasetFreshness {
  dataset_id: string;
  dataset_name: string;
  layer: Layer;
  status: FreshnessStatus;
  last_updated_at: string | null;
  last_business_date: string | null;
  age_seconds: number | null;
  warn_after_minutes: number | null;
  error_after_minutes: number;
}

export interface FreshnessList {
  evaluated_at: string;
  counts: Record<FreshnessStatus, number>;
  items: DatasetFreshness[];
}
