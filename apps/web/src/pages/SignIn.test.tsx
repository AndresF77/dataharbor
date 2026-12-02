import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { json, renderApp, stubApi } from "../test/render";
import { safeReturnTo } from "./SignIn";

const workspace = {
  id: "w1",
  slug: "acme-analytics",
  name: "Acme Analytics",
  role: "viewer",
  created_at: "2026-11-19T10:00:00Z",
};

it("sends signed-out users to sign in", async () => {
  stubApi({});
  renderApp("/workspaces", null);
  expect(await screen.findByRole("heading", { name: "Sign in to DataHarbor" })).toBeInTheDocument();
});

it("accepts a token the API accepts and keeps it for the tab only", async () => {
  const calls = stubApi({ "/v1/workspaces": () => json([workspace]) });
  renderApp("/sign-in", null);
  await userEvent.type(screen.getByLabelText("API token"), "  good-token ");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("link", { name: "Acme Analytics" })).toHaveAttribute(
    "href",
    "/workspaces/w1/datasets",
  );
  expect(sessionStorage.getItem("dataharbor.token")).toBe("good-token");
  expect(localStorage.length).toBe(0);
  expect(new Headers(calls[0]?.init?.headers).get("authorization")).toBe("Bearer good-token");
});

it("rejects an empty or refused token", async () => {
  stubApi({
    "/v1/workspaces": () =>
      json({ error: { code: "unauthenticated", message: "Invalid token", request_id: "r" } }, 401),
  });
  renderApp("/sign-in", null);
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(screen.getByRole("alert")).toHaveTextContent("Enter your API token.");
  await userEvent.type(screen.getByLabelText("API token"), "revoked");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("not accepted");
  expect(sessionStorage.getItem("dataharbor.token")).toBeNull();
});

it("only returns to paths inside the app", () => {
  expect(safeReturnTo("/workspaces/w1/datasets?layer=raw")).toBe("/workspaces/w1/datasets?layer=raw");
  expect(safeReturnTo("//evil.example")).toBe("/workspaces");
  expect(safeReturnTo("https://evil.example")).toBe("/workspaces");
  expect(safeReturnTo("/\\evil.example")).toBe("/workspaces");
  expect(safeReturnTo(null)).toBe("/workspaces");
});
