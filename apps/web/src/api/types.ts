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

/** One dataset's freshness (GET …/datasets/{id}/freshness; 404 when it has no rule). */
export interface DatasetFreshnessDetail extends DatasetFreshness {
  signal: "landed_file" | "pipeline_run";
  pipeline_id: string | null;
  evaluated_at: string;
}

export interface FreshnessList {
  evaluated_at: string;
  counts: Record<FreshnessStatus, number>;
  items: DatasetFreshness[];
}

export interface LineageRelated {
  dataset_id: string;
  name: string;
  layer: Layer;
  /** Number of edges from the requested dataset (1 = direct). */
  distance: number;
}

export interface LineageEdge {
  upstream_dataset_id: string;
  downstream_dataset_id: string;
}

export interface DatasetLineage {
  dataset_id: string;
  current_import_id: string | null;
  in_manifest: boolean;
  direction: "upstream" | "downstream" | "both";
  depth: number;
  upstream: LineageRelated[];
  downstream: LineageRelated[];
  edges: LineageEdge[];
  truncated: boolean;
}

export type CheckKind = "not_null" | "unique" | "accepted_values" | "value_range" | "row_count";
export type Severity = "warn" | "error";
export type ResultStatus = "pass" | "fail" | "error";

export const RESULT_STATUSES: readonly ResultStatus[] = ["fail", "error", "pass"];

export interface QualityRule {
  id: string;
  dataset_id: string;
  name: string;
  check: CheckKind;
  columns: string[];
  values: string[] | null;
  min: string | null;
  max: string | null;
  severity: Severity;
  description: string;
  enabled: boolean;
  version: number;
  updated_by_user_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface QualityResult {
  id: string;
  dataset_id: string;
  landed_file_id: string;
  rule_id: string | null;
  rule_name: string;
  rule_version: number;
  check: CheckKind;
  severity: Severity;
  status: ResultStatus;
  checked_records: number;
  failing_records: number;
  sample_records: number[];
  message: string;
  evaluated_by_user_id: string | null;
  evaluated_at: string;
}

export type IncidentStatus = "open" | "acknowledged" | "resolved";
export type IncidentAction = "acknowledge" | "resolve";
export type RunTrigger = "scheduled" | "manual" | "backfill";

export const INCIDENT_STATUSES: readonly IncidentStatus[] = ["open", "acknowledged", "resolved"];

export interface IncidentSummary {
  id: string;
  number: number;
  /** `INC-<number>` */
  reference: string;
  status: IncidentStatus;
  title: string;
  pipeline_id: string;
  pipeline_name: string;
  failure_count: number;
  first_run_id: string;
  last_run_id: string;
  first_failed_at: string;
  last_failed_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
  version: number;
}

export interface IncidentPage {
  items: IncidentSummary[];
  next_cursor: string | null;
}

export interface FailedTask {
  task_id: string;
  dataset_id: string | null;
  message: string;
}

export interface IncidentRun {
  run_id: string;
  external_run_id: string;
  trigger: RunTrigger;
  business_date: string;
  error_summary: string | null;
  finished_at: string | null;
  failed_tasks: FailedTask[];
}

export interface IncidentDetail extends IncidentSummary {
  acknowledged_by_user_id: string | null;
  resolved_by_user_id: string | null;
  /** Newest business date first, at most 100. */
  runs: IncidentRun[];
  runs_truncated: boolean;
}
