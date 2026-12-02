import type { QualityResult } from "../api/types";
import { describeFailures, describeRule, describeSample, isResultStatus } from "./quality";

const rule = { columns: [] as string[], values: null, min: null, max: null };

it.each([
  [{ ...rule, check: "not_null", columns: ["amount"] }, "amount is never empty"],
  [{ ...rule, check: "unique", columns: ["order_id"] }, "order_id is unique"],
  [{ ...rule, check: "unique", columns: ["order_id", "line"] }, "(order_id, line) is unique"],
  [
    { ...rule, check: "accepted_values", columns: ["status"], values: ["paid", "refunded"] },
    "status is one of: paid, refunded",
  ],
  [{ ...rule, check: "value_range", columns: ["amount"], min: "0", max: "5000.00" }, "amount is between 0 and 5000.00"],
  [{ ...rule, check: "value_range", columns: ["amount"], min: "0" }, "amount is at least 0"],
  [{ ...rule, check: "row_count", max: "100" }, "row count is at most 100"],
] as const)("describes %o", (spec, text) => {
  expect(describeRule({ ...spec, columns: [...spec.columns], values: spec.values ? [...spec.values] : null })).toBe(text);
});

function result(extra: Partial<QualityResult>): QualityResult {
  return {
    id: "r",
    dataset_id: "d",
    landed_file_id: "f",
    rule_id: "q",
    rule_name: "amount_not_null",
    rule_version: 1,
    check: "not_null",
    severity: "error",
    status: "fail",
    checked_records: 120,
    failing_records: 3,
    sample_records: [4, 9, 17],
    message: "3 records have no amount",
    evaluated_by_user_id: null,
    evaluated_at: "2026-12-02T09:30:00Z",
    ...extra,
  };
}

it("describes failing records", () => {
  expect(describeFailures(result({}))).toBe("3 of 120 records");
  expect(describeFailures(result({ checked_records: 1, failing_records: 1 }))).toBe("1 of 1 record");
  expect(describeFailures(result({ check: "row_count", failing_records: 0 }))).toBe("120 records");
  expect(describeFailures(result({ status: "error" }))).toBe("—");
});

it("marks a sample that the API cut short", () => {
  expect(describeSample(result({}))).toBe("4, 9, 17");
  expect(describeSample(result({ failing_records: 30 }))).toBe("4, 9, 17, …");
  expect(describeSample(result({ sample_records: [] }))).toBe("");
});

it("recognises result statuses", () => {
  expect(isResultStatus("fail")).toBe(true);
  expect(isResultStatus("failed")).toBe(false);
  expect(isResultStatus(null)).toBe(false);
});
