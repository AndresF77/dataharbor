import type { QualityResult, QualityRule, ResultStatus } from "../api/types";

export const RESULT_LABELS: Record<ResultStatus, string> = {
  pass: "Passed",
  fail: "Failed",
  error: "Could not run",
};

export function isResultStatus(value: string | null): value is ResultStatus {
  return value === "pass" || value === "fail" || value === "error";
}

function bounds(min: string | null, max: string | null): string {
  if (min !== null && max !== null) return `between ${min} and ${max}`;
  if (min !== null) return `at least ${min}`;
  if (max !== null) return `at most ${max}`;
  return "";
}

/** What a rule checks, in one line: "amount is between 0 and 5000". */
export function describeRule(rule: Pick<QualityRule, "check" | "columns" | "values" | "min" | "max">): string {
  const columns = rule.columns.join(", ");
  switch (rule.check) {
    case "not_null":
      return `${columns} is never empty`;
    case "unique":
      return rule.columns.length > 1 ? `(${columns}) is unique` : `${columns} is unique`;
    case "accepted_values":
      return `${columns} is one of: ${(rule.values ?? []).join(", ")}`;
    case "value_range":
      return `${columns} is ${bounds(rule.min, rule.max)}`;
    case "row_count":
      return `row count is ${bounds(rule.min, rule.max)}`;
  }
}

/** "3 of 120 records" (a row-count check fails as a whole file, so it has no record share). */
export function describeFailures(result: QualityResult): string {
  if (result.status === "error") return "—";
  if (result.check === "row_count") return `${result.checked_records} records`;
  const noun = result.checked_records === 1 ? "record" : "records";
  return `${result.failing_records} of ${result.checked_records} ${noun}`;
}

/** Sample record numbers as text; the API keeps at most 20, so say when there were more. */
export function describeSample(result: QualityResult): string {
  if (result.sample_records.length === 0) return "";
  const listed = result.sample_records.join(", ");
  return result.failing_records > result.sample_records.length
    ? `${listed}, …`
    : listed;
}
