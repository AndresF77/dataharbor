import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Dataset, DatasetLineage, QualityResult, QualityRule } from "../api/types";
import { json, renderApp, stubApi } from "../test/render";

const workspace = {
  id: "w1",
  slug: "acme-analytics",
  name: "Acme Analytics",
  role: "viewer",
  created_at: "2026-11-19T10:00:00Z",
};

function dataset(id: string, name: string, layer: Dataset["layer"]): Dataset {
  return {
    id,
    name,
    layer,
    description: `${name} description`,
    owner_user_id: "u-eng",
    freshness_sla_minutes: 1560,
    version: 1,
    created_at: "2026-11-19T10:00:00Z",
    updated_at: "2026-11-19T10:00:00Z",
  };
}

const stgOrders = dataset("d-stg", "stg_orders", "staging");

const lineage: DatasetLineage = {
  dataset_id: "d-stg",
  current_import_id: "imp-1",
  in_manifest: true,
  direction: "both",
  depth: 3,
  upstream: [{ dataset_id: "d-raw", name: "raw_orders", layer: "raw", distance: 1 }],
  downstream: [
    { dataset_id: "d-fct", name: "fct_orders", layer: "mart", distance: 1 },
    { dataset_id: "d-rev", name: "daily_revenue", layer: "mart", distance: 2 },
  ],
  edges: [],
  truncated: false,
};

const rules: QualityRule[] = [
  {
    id: "q1",
    dataset_id: "d-stg",
    name: "amount_in_range",
    check: "value_range",
    columns: ["amount"],
    values: null,
    min: "0",
    max: "5000",
    severity: "warn",
    description: "Orders above 5000 need a manual look",
    enabled: true,
    version: 2,
    updated_by_user_id: null,
    created_at: "2026-11-27T10:00:00Z",
    updated_at: "2026-11-27T10:00:00Z",
  },
];

function result(id: string, extra: Partial<QualityResult>): QualityResult {
  return {
    id,
    dataset_id: "d-stg",
    landed_file_id: "f1",
    rule_id: "q1",
    rule_name: "amount_in_range",
    rule_version: 2,
    check: "value_range",
    severity: "warn",
    status: "pass",
    checked_records: 120,
    failing_records: 0,
    sample_records: [],
    message: "All records in range",
    evaluated_by_user_id: null,
    evaluated_at: "2026-12-02T09:30:00Z",
    ...extra,
  };
}

const results = [
  result("r2", {
    status: "fail",
    failing_records: 2,
    sample_records: [7, 31],
    message: "2 records outside 0..5000",
  }),
  result("r1", { rule_id: null, rule_name: "id_unique", check: "unique", rule_version: 1 }),
];

type Routes = Parameters<typeof stubApi>[0];

function routes(overrides: Routes = {}) {
  return stubApi({
    "/v1/workspaces/w1": () => json(workspace),
    "/v1/workspaces/w1/members": () =>
      json([{ user_id: "u-eng", email: "e@example.test", display_name: "Erin Engineer", role: "engineer" }]),
    "/v1/workspaces/w1/datasets/d-stg": () => json(stgOrders),
    "/v1/workspaces/w1/datasets/d-stg/freshness": () =>
      json({ error: { code: "not_found", message: "This dataset has no freshness rule" } }, 404),
    "/v1/workspaces/w1/datasets/d-stg/lineage": () => json(lineage),
    "/v1/workspaces/w1/datasets/d-stg/quality-rules": () => json({ items: rules }),
    "/v1/workspaces/w1/datasets/d-stg/quality-results": (url) => {
      const status = url.searchParams.get("status");
      return json({ items: results.filter((r) => !status || r.status === status) });
    },
    ...overrides,
  });
}

it("shows the dataset with its facts, upstream and downstream datasets", async () => {
  routes();
  renderApp("/workspaces/w1/datasets/d-stg");
  expect(await screen.findByRole("heading", { name: "stg_orders", level: 1 })).toBeInTheDocument();
  expect(screen.getByText("Erin Engineer")).toBeInTheDocument();
  expect(screen.getByText("1 d 2 h")).toBeInTheDocument();
  expect(await screen.findByText("No rule")).toBeInTheDocument();

  const upstream = await screen.findByRole("list", { name: "Upstream: direct" });
  expect(within(upstream).getByRole("link", { name: "raw_orders" })).toHaveAttribute(
    "href",
    "/workspaces/w1/datasets/d-raw",
  );
  expect(within(screen.getByRole("list", { name: "Downstream: direct" })).getByText("fct_orders")).toBeInTheDocument();
  expect(
    within(screen.getByRole("list", { name: "Downstream: 2 steps away" })).getByText("daily_revenue"),
  ).toBeInTheDocument();
  expect(screen.queryByText(/More datasets lie beyond/)).not.toBeInTheDocument();
});

it("lists quality rules in words and results newest first", async () => {
  routes();
  renderApp("/workspaces/w1/datasets/d-stg");
  const ruleRow = await screen.findByRole("row", { name: /amount_in_range Orders above/ });
  expect(ruleRow).toHaveTextContent("amount is between 0 and 5000");
  expect(ruleRow).toHaveTextContent("Warning");
  expect(ruleRow).toHaveTextContent("Enabled");

  const table = await screen.findByRole("table", { name: "Quality results, newest first" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows[0]).toHaveTextContent("2026-12-02 09:30 UTC");
  expect(rows[0]).toHaveTextContent("Failed · warning");
  expect(rows[0]).toHaveTextContent("2 of 120 records");
  expect(rows[0]).toHaveTextContent("7, 31");
  expect(rows[1]).toHaveTextContent("id_unique v1 · rule deleted");
  expect(rows[1]).toHaveTextContent("Passed");
});

it("filters results by status through the URL", async () => {
  const calls = routes();
  renderApp("/workspaces/w1/datasets/d-stg");
  await screen.findByRole("table", { name: "Quality results, newest first" });
  await userEvent.selectOptions(screen.getByLabelText("Result status"), "error");
  expect(await screen.findByText("No quality results match this filter.")).toBeInTheDocument();
  const last = calls.filter((c) => c.url.pathname.endsWith("/quality-results")).at(-1);
  expect(last?.url.searchParams.get("status")).toBe("error");
  expect(last?.url.searchParams.get("limit")).toBe("50");
});

it("follows more lineage steps and says when more lie beyond", async () => {
  const calls = routes({
    "/v1/workspaces/w1/datasets/d-stg/lineage": (url) =>
      json({ ...lineage, depth: Number(url.searchParams.get("depth")), truncated: true }),
  });
  renderApp("/workspaces/w1/datasets/d-stg?depth=1");
  expect(await screen.findByText(/More datasets lie beyond 1 step\./)).toBeInTheDocument();
  expect(screen.getByLabelText("Steps to follow")).toHaveValue("1");
  await userEvent.selectOptions(screen.getByLabelText("Steps to follow"), "5");
  expect(await screen.findByText(/More datasets lie beyond 5 steps\./)).toBeInTheDocument();
  const depths = calls
    .filter((c) => c.url.pathname.endsWith("/lineage"))
    .map((c) => c.url.searchParams.get("depth"));
  expect(depths).toEqual(["1", "5"]);
});

it("explains missing lineage and empty quality sections", async () => {
  routes({
    "/v1/workspaces/w1/datasets/d-stg/lineage": () =>
      json({ ...lineage, current_import_id: null, in_manifest: false, upstream: [], downstream: [] }),
    "/v1/workspaces/w1/datasets/d-stg/quality-rules": () => json({ items: [] }),
    "/v1/workspaces/w1/datasets/d-stg/quality-results": () => json({ items: [] }),
  });
  renderApp("/workspaces/w1/datasets/d-stg");
  expect(await screen.findByText(/No dbt manifest has been imported/)).toBeInTheDocument();
  expect(await screen.findByText("No quality rules are set up for this dataset.")).toBeInTheDocument();
  expect(await screen.findByText("No landed file of this dataset has been checked yet.")).toBeInTheDocument();
});

it("says when the dataset is not in the current manifest", async () => {
  routes({
    "/v1/workspaces/w1/datasets/d-stg/lineage": () =>
      json({ ...lineage, in_manifest: false, upstream: [], downstream: [] }),
  });
  renderApp("/workspaces/w1/datasets/d-stg");
  expect(await screen.findByText(/does not appear in the current dbt manifest/)).toBeInTheDocument();
});

it("shows freshness when the dataset has a rule", async () => {
  routes({
    "/v1/workspaces/w1/datasets/d-stg/freshness": () =>
      json({
        dataset_id: "d-stg",
        dataset_name: "stg_orders",
        layer: "staging",
        status: "warning",
        signal: "pipeline_run",
        pipeline_id: "p1",
        warn_after_minutes: 60,
        error_after_minutes: 1560,
        last_updated_at: "2026-12-02T08:00:00Z",
        last_business_date: "2026-12-01",
        age_seconds: 5400,
        evaluated_at: "2026-12-02T09:30:00Z",
      }),
  });
  renderApp("/workspaces/w1/datasets/d-stg");
  expect(await screen.findByText("Warning", { selector: ".badge" })).toBeInTheDocument();
  expect(screen.getByText(/1 h 30 min ago/)).toBeInTheDocument();
});

it("keeps the page usable when one section fails", async () => {
  let fail = true;
  routes({
    "/v1/workspaces/w1/datasets/d-stg/lineage": () =>
      fail
        ? json({ error: { code: "error", message: "boom", request_id: "r-7" } }, 500)
        : json(lineage),
  });
  renderApp("/workspaces/w1/datasets/d-stg");
  const lineageSection = (await screen.findByRole("heading", { name: "Lineage" })).closest("section")!;
  expect(await within(lineageSection).findByRole("alert")).toHaveTextContent("r-7");
  expect(await screen.findByRole("table", { name: "Quality results, newest first" })).toBeInTheDocument();
  fail = false;
  await userEvent.click(within(lineageSection).getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("list", { name: "Upstream: direct" })).toBeInTheDocument();
});

it("treats an unknown or malformed dataset id as not found", async () => {
  stubApi({
    "/v1/workspaces/w1": () => json(workspace),
    "/v1/workspaces/w1/members": () => json([]),
    "/v1/workspaces/w1/datasets/nope": () =>
      json({ error: { code: "validation_failed", message: "Request validation failed", request_id: "r-1" } }, 422),
    "/v1/workspaces/w1/datasets/nope/freshness": () => json({ error: { code: "validation_failed" } }, 422),
    "/v1/workspaces/w1/datasets/nope/lineage": () => json({ error: { code: "validation_failed" } }, 422),
    "/v1/workspaces/w1/datasets/nope/quality-rules": () => json({ error: { code: "validation_failed" } }, 422),
    "/v1/workspaces/w1/datasets/nope/quality-results": () => json({ error: { code: "validation_failed" } }, 422),
  });
  renderApp("/workspaces/w1/datasets/nope");
  expect(await screen.findByRole("alert")).toHaveTextContent("not a member of this workspace");
  expect(screen.getByRole("link", { name: "Back to datasets" })).toHaveAttribute(
    "href",
    "/workspaces/w1/datasets",
  );
});

it("opens a dataset from the list", async () => {
  routes({
    "/v1/workspaces/w1/freshness": () =>
      json({ evaluated_at: "2026-12-02T09:30:00Z", counts: { stale: 0, warning: 0, fresh: 0, unknown: 0 }, items: [] }),
    "/v1/workspaces/w1/datasets": () => json({ items: [stgOrders], next_cursor: null }),
  });
  renderApp("/workspaces/w1/datasets");
  await userEvent.click(await screen.findByRole("link", { name: "stg_orders" }));
  expect(await screen.findByRole("heading", { name: "stg_orders", level: 1 })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Acme Analytics" })).toHaveAttribute(
    "href",
    "/workspaces/w1/datasets",
  );
});
