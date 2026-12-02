# DataHarbor web

React + TypeScript front end for the DataHarbor API, built with Vite.
Today it has sign-in, the workspace list and the dataset list; lineage and
quality views come next.

## Run locally

Needs Node 20.19+ and the API running (see [services/api](../../services/api/README.md)).

```bash
cd apps/web
npm ci
npm run dev            # http://localhost:5173
```

The dev server forwards `/v1` to the API, so the browser never calls the API
directly and no CORS setup is needed.

| Variable | Default | Meaning |
|---|---|---|
| `DATAHARBOR_API_URL` | `http://127.0.0.1:8000` | Where `/v1` requests are forwarded (dev server and `vite preview`) |

Sign in with an API token. For the demo workspace, `python -m dataharbor_api.seed`
prints one token per role (admin, engineer, viewer).

## Checks

```bash
npm run typecheck
npm test               # Vitest + Testing Library, API calls stubbed
npm run build
```

## Screens

| Route | What it shows |
|---|---|
| `/sign-in` | Token form. The token is accepted only if the API lists workspaces with it. `?returnTo=` (same-app paths only) and `?expired=1` |
| `/workspaces` | Workspaces the caller belongs to, with their role |
| `/workspaces/:id/datasets` | Datasets by name: layer, freshness status and age, freshness SLA, owner, description; layer filter kept in the URL (`?layer=raw`); 25 per page with "Load more" (the API's cursor); counts of stale/warning/fresh/no-data datasets |

## Behaviour

- **Session:** the token is kept in `sessionStorage` (this tab only, cleared on
  sign-out). Any `401` ends the session and the sign-in page explains it, then
  returns to the page that was open.
- **Authorization stays on the server:** the UI shows the caller's role but
  hides nothing based on it; the API decides every request.
- **Errors:** a workspace the caller isn't in (`404`, or a malformed id) is
  shown as "not found"; an unreachable API or a `5xx` offers "Try again"; the
  request id is shown so the matching API log line can be found. If freshness
  can't be loaded the dataset list still appears.
- **Accessibility:** skip link, labelled form fields with announced errors,
  status words next to colours, table with a caption and row headers that
  scrolls inside its box on narrow screens.
