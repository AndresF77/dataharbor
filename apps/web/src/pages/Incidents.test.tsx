import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { IncidentDetail, IncidentSummary } from "../api/types";
import { json, renderApp, stubApi } from "../test/render";

const workspace = (role: string) => ({
  id: "w1",
  slug: "acme-analytics",
  name: "Acme Analytics",
  role,
  created_at: "2026-11-19T10:00:00Z",
});

function summary(number: number, extra: Partial<IncidentSummary> = {}): IncidentSummary {
  return {
    id: `inc-${number}`,
    number,
    reference: `INC-${number}`,
    status: "open",
    title: "ingest_raw_sources failed",
    pipeline_id: "p1",
    pipeline_name: "ingest_raw_sources",
    failure_count: 2,
    first_run_id: "r1",
    last_run_id: "r2",
    first_failed_at: "2026-03-01T02:10:00Z",
    last_failed_at: "2026-03-02T02:15:00",
    acknowledged_at: null,
    resolved_at: null,
    version: 2,
    ...extra,
  };
}

function detail(extra: Partial<IncidentDetail> = {}): IncidentDetail {
  return {
    ...summary(1),
    acknowledged_by_user_id: null,
    resolved_by_user_id: null,
    runs: [
      {
        run_id: "r2",
        external_run_id: "scheduled__2026-03-02",
        trigger: "scheduled",
        business_date: "2026-03-02",
        error_summary: "raw_orders file missing",
        finished_at: "2026-03-02T02:15:00Z",
        failed_tasks: [{ task_id: "land_raw_orders", dataset_id: "d1", message: "no file" }],
      },
      {
        run_id: "r1",
        external_run_id: "scheduled__2026-03-01",
        trigger: "scheduled",
        business_date: "2026-03-01",
        error_summary: null,
        finished_at: "2026-03-01T02:10:00Z",
        failed_tasks: [],
      },
    ],
    runs_truncated: false,
    ...extra,
  };
}

const members = [
  { user_id: "u-eng", email: "e@example.test", display_name: "Erin Engineer", role: "engineer" },
];

afterEach(() => sessionStorage.clear());

describe("incident list", () => {
  it("shows unresolved incidents by default and keeps the filter in the URL", async () => {
    const calls = stubApi({
      "/v1/workspaces/w1": () => json(workspace("viewer")),
      "/v1/workspaces/w1/incidents": (url) =>
        url.searchParams.getAll("status").includes("resolved")
          ? json({ items: [summary(1, { status: "resolved" })], next_cursor: null })
          : json({ items: [summary(2)], next_cursor: null }),
    });
    renderApp("/workspaces/w1/incidents");

    const link = await screen.findByRole("link", { name: "INC-2" });
    expect(link).toHaveAttribute("href", "/workspaces/w1/incidents/inc-2");
    const row = link.closest("tr")!;
    expect(within(row).getByText("Open")).toBeInTheDocument();
    expect(within(row).getByText("2026-03-02 02:15 UTC")).toBeInTheDocument();
    expect(calls[1]?.url.searchParams.getAll("status")).toEqual(["open", "acknowledged"]);

    await userEvent.selectOptions(screen.getByLabelText("Show"), "resolved");

    expect(await screen.findByRole("link", { name: "INC-1" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "INC-2" })).not.toBeInTheDocument();
    expect(calls.at(-1)?.url.searchParams.getAll("status")).toEqual(["resolved"]);
  });

  it("asks for every status with ?status=all and pages with the cursor", async () => {
    const calls = stubApi({
      "/v1/workspaces/w1": () => json(workspace("viewer")),
      "/v1/workspaces/w1/incidents": (url) =>
        url.searchParams.get("cursor")
          ? json({ items: [summary(1)], next_cursor: null })
          : json({ items: [summary(2)], next_cursor: "next" }),
    });
    renderApp("/workspaces/w1/incidents?status=all");

    await userEvent.click(await screen.findByRole("button", { name: "Load more incidents" }));

    expect(await screen.findByRole("link", { name: "INC-1" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "INC-2" })).toBeInTheDocument();
    const listCalls = calls.filter((c) => c.url.pathname.endsWith("/incidents"));
    expect(listCalls[0]?.url.searchParams.getAll("status")).toEqual([]);
    expect(listCalls[1]?.url.searchParams.get("cursor")).toBe("next");
  });

  it("says when there is nothing to show", async () => {
    stubApi({
      "/v1/workspaces/w1": () => json(workspace("viewer")),
      "/v1/workspaces/w1/incidents": () => json({ items: [], next_cursor: null }),
    });
    renderApp("/workspaces/w1/incidents");

    expect(await screen.findByText(/No unresolved incidents/)).toBeInTheDocument();
  });
});

describe("incident page", () => {
  function routes(role: string, action?: (init: RequestInit | undefined) => Response) {
    return stubApi({
      "/v1/workspaces/w1": () => json(workspace(role)),
      "/v1/workspaces/w1/members": () => json(members),
      "/v1/workspaces/w1/incidents/inc-1": () => json(detail()),
      "/v1/workspaces/w1/incidents/inc-1/acknowledge": (_url, init) =>
        action ? action(init) : json({}, 500),
      "/v1/workspaces/w1/incidents/inc-1/resolve": (_url, init) =>
        action ? action(init) : json({}, 500),
    });
  }

  it("shows the failed runs with their tasks", async () => {
    routes("viewer");
    renderApp("/workspaces/w1/incidents/inc-1");

    expect(
      await screen.findByRole("heading", { name: "INC-1: ingest_raw_sources failed" }),
    ).toBeInTheDocument();
    expect(screen.getByText("raw_orders file missing")).toBeInTheDocument();
    const tasks = screen.getByRole("list", { name: "Failed tasks on 2026-03-02" });
    expect(within(tasks).getByRole("link", { name: "dataset" })).toHaveAttribute(
      "href",
      "/workspaces/w1/datasets/d1",
    );
    expect(screen.getByText("No error summary was reported.")).toBeInTheDocument();
    expect(screen.getByText("No failed task was recorded for this run.")).toBeInTheDocument();
  });

  it("offers viewers no actions", async () => {
    routes("viewer");
    renderApp("/workspaces/w1/incidents/inc-1");

    expect(
      await screen.findByText(/Engineers and admins of this workspace can acknowledge/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
  });

  it("acknowledges with the version it showed", async () => {
    const calls = routes("engineer", () =>
      json(
        detail({
          status: "acknowledged",
          version: 3,
          acknowledged_at: "2026-03-02T08:00:00Z",
          acknowledged_by_user_id: "u-eng",
        }),
      ),
    );
    renderApp("/workspaces/w1/incidents/inc-1", "tok-engineer");

    await userEvent.click(await screen.findByRole("button", { name: "Acknowledge" }));

    expect(await screen.findByText("Incident acknowledged.")).toBeInTheDocument();
    const post = calls.find((c) => c.url.pathname.endsWith("/acknowledge"));
    expect(post?.init?.method).toBe("POST");
    expect(JSON.parse(String(post?.init?.body))).toEqual({ version: 2 });
    expect(screen.getByText("2026-03-02 08:00 UTC by Erin Engineer")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mark resolved" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
  });

  it("explains a stale version and reloads on request", async () => {
    const calls = routes("admin", () =>
      json(
        {
          error: {
            code: "conflict",
            message: "Incident was changed by someone else (current version 3)",
            request_id: "req-9",
            details: { reason: "stale_version", status: "open", current_version: 3 },
          },
        },
        409,
      ),
    );
    renderApp("/workspaces/w1/incidents/inc-1", "tok-admin");

    await userEvent.click(await screen.findByRole("button", { name: "Mark resolved" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Someone else changed this incident/);
    expect(screen.getByRole("button", { name: "Acknowledge" })).toBeDisabled();
    const loadsBefore = calls.filter((c) => c.url.pathname.endsWith("/inc-1")).length;

    await userEvent.click(within(alert).getByRole("button", { name: "Reload incident" }));

    expect(await screen.findByRole("button", { name: "Acknowledge" })).toBeEnabled();
    expect(calls.filter((c) => c.url.pathname.endsWith("/inc-1")).length).toBe(loadsBefore + 1);
  });

  it("reports other failures with the request id", async () => {
    routes("engineer", () =>
      json(
        { error: { code: "forbidden", message: "Requires engineer", request_id: "req-7", details: null } },
        403,
      ),
    );
    renderApp("/workspaces/w1/incidents/inc-1", "tok-engineer");

    await userEvent.click(await screen.findByRole("button", { name: "Acknowledge" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The change was not saved: Your role in this workspace does not allow this.");
    expect(alert).toHaveTextContent("req-7");
  });

  it("treats an unknown incident as not found", async () => {
    stubApi({
      "/v1/workspaces/w1": () => json(workspace("viewer")),
      "/v1/workspaces/w1/members": () => json(members),
      "/v1/workspaces/w1/incidents/nope": () =>
        json({ error: { code: "validation_failed", message: "bad", request_id: null, details: [] } }, 422),
    });
    renderApp("/workspaces/w1/incidents/nope");

    expect(await screen.findByRole("alert")).toHaveTextContent("Not found");
  });
});
