import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Dataset } from "../api/types";
import { json, renderApp, stubApi } from "../test/render";

const workspace = {
  id: "w1",
  slug: "acme-analytics",
  name: "Acme Analytics",
  role: "viewer",
  created_at: "2026-11-19T10:00:00Z",
};

function dataset(name: string, layer: Dataset["layer"], extra: Partial<Dataset> = {}): Dataset {
  return {
    id: `id-${name}`,
    name,
    layer,
    description: `${name} description`,
    owner_user_id: null,
    freshness_sla_minutes: null,
    version: 1,
    created_at: "2026-11-19T10:00:00Z",
    updated_at: "2026-11-19T10:00:00Z",
    ...extra,
  };
}

const rawOrders = dataset("raw_orders", "raw", {
  owner_user_id: "u-eng",
  freshness_sla_minutes: 1560,
});
const stgOrders = dataset("stg_orders", "staging", { description: "" });
const dailyRevenue = dataset("daily_revenue", "mart", { owner_user_id: "u-gone" });

const freshness = {
  evaluated_at: "2026-12-02T12:00:00Z",
  counts: { stale: 1, warning: 0, fresh: 0, unknown: 0 },
  items: [
    {
      dataset_id: rawOrders.id,
      dataset_name: "raw_orders",
      layer: "raw",
      status: "stale",
      last_updated_at: "2026-11-30T12:00:00Z",
      last_business_date: "2026-11-30",
      age_seconds: 2 * 86400 + 3 * 3600,
      warn_after_minutes: 1500,
      error_after_minutes: 1560,
    },
  ],
};

const members = [
  { user_id: "u-eng", email: "eng@example.test", display_name: "Erin Engineer", role: "engineer" },
];

function baseRoutes(overrides: Record<string, Parameters<typeof stubApi>[0][string]> = {}) {
  return stubApi({
    "/v1/workspaces/w1": () => json(workspace),
    "/v1/workspaces/w1/freshness": () => json(freshness),
    "/v1/workspaces/w1/members": () => json(members),
    "/v1/workspaces/w1/datasets": (url) => {
      const layer = url.searchParams.get("layer");
      const all = [dailyRevenue, rawOrders, stgOrders];
      return json({ items: all.filter((d) => !layer || d.layer === layer), next_cursor: null });
    },
    ...overrides,
  });
}

it("lists datasets with layer, freshness, SLA and owner", async () => {
  baseRoutes();
  renderApp("/workspaces/w1/datasets");
  const table = await screen.findByRole("table");
  const rows = within(table).getAllByRole("row");
  expect(rows).toHaveLength(4);

  const raw = within(table).getByRole("row", { name: /raw_orders/ });
  expect(raw).toHaveTextContent("Raw");
  expect(raw).toHaveTextContent("Stale · 2 d 3 h ago");
  expect(raw).toHaveTextContent("1 d 2 h");
  expect(raw).toHaveTextContent("Erin Engineer");

  const stg = within(table).getByRole("row", { name: /stg_orders/ });
  expect(stg).toHaveTextContent("No rule");
  expect(stg).toHaveTextContent("Unassigned");
  expect(stg).toHaveTextContent("No description");

  expect(within(table).getByRole("row", { name: /daily_revenue/ })).toHaveTextContent(
    "Unknown member",
  );
  expect(screen.getByRole("heading", { name: "Datasets" })).toBeInTheDocument();
  expect(screen.getByText("Acme Analytics", { exact: false })).toBeInTheDocument();
  expect(screen.getByLabelText("Freshness of datasets with a rule")).toHaveTextContent("1 stale");
});

it("filters by layer through the URL", async () => {
  const calls = baseRoutes();
  renderApp("/workspaces/w1/datasets");
  await screen.findByRole("table");
  await userEvent.selectOptions(screen.getByLabelText("Layer"), "staging");
  const table = await screen.findByRole("table", { name: /staging layer/ });
  expect(within(table).getAllByRole("row")).toHaveLength(2);
  const last = calls.filter((c) => c.url.pathname.endsWith("/datasets")).at(-1);
  expect(last?.url.searchParams.get("layer")).toBe("staging");
});

it("ignores an unknown layer in the URL", async () => {
  const calls = baseRoutes();
  renderApp("/workspaces/w1/datasets?layer=gold");
  await screen.findByRole("table");
  const call = calls.find((c) => c.url.pathname.endsWith("/datasets"));
  expect(call?.url.searchParams.has("layer")).toBe(false);
  expect(screen.getByLabelText("Layer")).toHaveValue("");
});

it("loads further pages with the cursor", async () => {
  const calls = baseRoutes({
    "/v1/workspaces/w1/datasets": (url) =>
      url.searchParams.get("cursor") === "next-1"
        ? json({ items: [stgOrders], next_cursor: null })
        : json({ items: [dailyRevenue, rawOrders], next_cursor: "next-1" }),
  });
  renderApp("/workspaces/w1/datasets");
  await screen.findByRole("table");
  expect(screen.getByText(/Showing 2 datasets — more available/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Load more datasets" }));
  expect(await screen.findByRole("row", { name: /stg_orders/ })).toBeInTheDocument();
  expect(screen.getByText(/Showing 3 datasets\./)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load more datasets" })).not.toBeInTheDocument();
  const pageCalls = calls.filter((c) => c.url.pathname.endsWith("/datasets"));
  expect(pageCalls.map((c) => c.url.searchParams.get("limit"))).toEqual(["25", "25"]);
});

it("shows an empty state per layer", async () => {
  baseRoutes({ "/v1/workspaces/w1/datasets": () => json({ items: [], next_cursor: null }) });
  renderApp("/workspaces/w1/datasets?layer=mart");
  expect(await screen.findByText("No mart datasets are registered.")).toBeInTheDocument();
});

it("still lists datasets when freshness fails", async () => {
  baseRoutes({
    "/v1/workspaces/w1/freshness": () =>
      json({ error: { code: "error", message: "boom", request_id: "r-9" } }, 500),
  });
  renderApp("/workspaces/w1/datasets");
  expect(await screen.findByRole("row", { name: /raw_orders/ })).toHaveTextContent("No rule");
  expect(screen.getByText(/Freshness could not be loaded/)).toBeInTheDocument();
});

it("explains a workspace the caller cannot see", async () => {
  baseRoutes({
    "/v1/workspaces/w1": () =>
      json({ error: { code: "not_found", message: "Workspace not found", request_id: "r-4" } }, 404),
  });
  renderApp("/workspaces/w1/datasets");
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("not a member of this workspace");
  expect(alert).toHaveTextContent("r-4");
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

it("treats a malformed workspace id as not found", async () => {
  stubApi({
    "/v1/workspaces/not-a-uuid": () =>
      json({ error: { code: "validation_failed", message: "Request validation failed", request_id: "r-5" } }, 422),
    "/v1/workspaces/not-a-uuid/freshness": () => json({ error: { code: "validation_failed" } }, 422),
    "/v1/workspaces/not-a-uuid/members": () => json({ error: { code: "validation_failed" } }, 422),
    "/v1/workspaces/not-a-uuid/datasets": () => json({ error: { code: "validation_failed" } }, 422),
  });
  renderApp("/workspaces/not-a-uuid/datasets");
  expect(await screen.findByRole("alert")).toHaveTextContent("not a member of this workspace");
});

it("offers a retry when the API is unreachable", async () => {
  let fail = true;
  baseRoutes({
    "/v1/workspaces/w1/datasets": () => {
      if (fail) throw new TypeError("Failed to fetch");
      return json({ items: [rawOrders], next_cursor: null });
    },
  });
  renderApp("/workspaces/w1/datasets");
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be reached");
  fail = false;
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("row", { name: /raw_orders/ })).toBeInTheDocument();
});

it("ends the session on 401 and asks to sign in again", async () => {
  baseRoutes({
    "/v1/workspaces/w1/datasets": () =>
      json({ error: { code: "unauthenticated", message: "Invalid token", request_id: "r" } }, 401),
  });
  renderApp("/workspaces/w1/datasets");
  expect(await screen.findByText("Your session ended. Sign in again to continue.")).toBeInTheDocument();
  expect(sessionStorage.getItem("dataharbor.token")).toBeNull();
});

it("returns to the same filtered list after signing in again", async () => {
  let accepted = false;
  stubApi({
    "/v1/workspaces": () => json([workspace]),
    "/v1/workspaces/w1": () =>
      accepted
        ? json(workspace)
        : json({ error: { code: "unauthenticated", message: "Invalid token", request_id: "r" } }, 401),
    "/v1/workspaces/w1/freshness": () => json(freshness),
    "/v1/workspaces/w1/members": () => json(members),
    "/v1/workspaces/w1/datasets": () => json({ items: [rawOrders], next_cursor: null }),
  });
  renderApp("/workspaces/w1/datasets?layer=raw");
  await screen.findByText("Your session ended. Sign in again to continue.");
  accepted = true;
  await userEvent.type(screen.getByLabelText("API token"), "fresh-token");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("table", { name: /raw layer/ })).toBeInTheDocument();
  expect(screen.getByLabelText("Layer")).toHaveValue("raw");
});
