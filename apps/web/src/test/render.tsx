import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { App } from "../App";
import { SessionProvider } from "../auth/session";

export function renderApp(path: string, token: string | null = "tok-viewer") {
  if (token) sessionStorage.setItem("dataharbor.token", token);
  return render(
    <SessionProvider>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </SessionProvider>,
  );
}

type Route = (url: URL, init: RequestInit | undefined) => Response | Promise<Response>;

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

/** Stub fetch with a router keyed by pathname; unknown paths fail the test loudly. */
export function stubApi(routes: Record<string, Route>) {
  const calls: { url: URL; init: RequestInit | undefined }[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    calls.push({ url, init });
    const route = routes[url.pathname];
    if (!route) throw new Error(`Unexpected request ${url.pathname}`);
    return route(url, init);
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}
