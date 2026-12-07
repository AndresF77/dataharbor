import { ApiError } from "../api/client";
import {
  allowedActions,
  describeConflict,
  formatTimestamp,
  incidentConflict,
  parseIncidentFilter,
  statusesFor,
} from "./incidents";

describe("incident filters", () => {
  it("defaults to unresolved for missing or unknown values", () => {
    expect(parseIncidentFilter(null)).toBe("unresolved");
    expect(parseIncidentFilter("closed")).toBe("unresolved");
    expect(parseIncidentFilter("resolved")).toBe("resolved");
  });

  it("maps each filter to the statuses the API is asked for", () => {
    expect(statusesFor("unresolved")).toEqual(["open", "acknowledged"]);
    expect(statusesFor("all")).toEqual([]);
    expect(statusesFor("open")).toEqual(["open"]);
  });
});

describe("allowedActions", () => {
  it("follows the API's transitions for engineers and admins", () => {
    expect(allowedActions("open", "engineer")).toEqual(["acknowledge", "resolve"]);
    expect(allowedActions("acknowledged", "admin")).toEqual(["resolve"]);
    expect(allowedActions("resolved", "admin")).toEqual([]);
  });

  it("offers viewers nothing", () => {
    expect(allowedActions("open", "viewer")).toEqual([]);
    expect(allowedActions("open", null)).toEqual([]);
  });
});

describe("incidentConflict", () => {
  const conflict = (details: unknown, status = 409) =>
    new ApiError(status, "conflict", "changed", "req", details);

  it("reads the API's 409 details", () => {
    expect(
      incidentConflict(conflict({ reason: "stale_version", status: "acknowledged", current_version: 3 })),
    ).toEqual({ reason: "stale_version", status: "acknowledged", currentVersion: 3 });
  });

  it("ignores other failures and unknown details", () => {
    expect(incidentConflict(conflict({ reason: "stale_version" }, 500))).toBeNull();
    expect(incidentConflict(conflict({ reason: "something_else" }))).toBeNull();
    expect(incidentConflict(conflict(null))).toBeNull();
    expect(incidentConflict(new Error("x"))).toBeNull();
  });

  it("describes both reasons in plain words", () => {
    expect(
      describeConflict({ reason: "stale_version", status: "open", currentVersion: 2 }),
    ).toMatch(/changed this incident.*It is now open\..*Reload/);
    expect(
      describeConflict({ reason: "invalid_transition", status: "resolved", currentVersion: 3 }),
    ).toMatch(/no longer be changed.*It is now resolved\./);
  });
});

describe("formatTimestamp", () => {
  it("shows minutes in UTC with or without a zone in the input", () => {
    expect(formatTimestamp("2026-03-01T12:34:56.789Z")).toBe("2026-03-01 12:34 UTC");
    expect(formatTimestamp("2026-03-01T12:34:56.789")).toBe("2026-03-01 12:34 UTC");
    expect(formatTimestamp("2026-03-01T14:34:56+02:00")).toBe("2026-03-01 12:34 UTC");
  });

  it("copes with missing or odd values", () => {
    expect(formatTimestamp(null)).toBe("—");
    expect(formatTimestamp("yesterday")).toBe("yesterday");
  });
});
