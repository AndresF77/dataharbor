import { useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { ApiError, listWorkspaces } from "../api/client";
import { useSession } from "../auth/session";
import { describeError } from "../lib/useApi";

/** Only same-app paths are followed after sign-in, never another origin. */
export function safeReturnTo(value: string | null): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) {
    return "/workspaces";
  }
  return value;
}

export function SignIn() {
  const { signIn } = useSession();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const value = token.trim();
    if (!value) {
      setError("Enter your API token.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      // The API is the judge: a token is accepted only if it can list workspaces.
      await listWorkspaces(value);
      signIn(value);
      navigate(safeReturnTo(params.get("returnTo")), { replace: true });
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 401) {
        setError("This token was not accepted. It may be wrong or revoked.");
      } else if (cause instanceof ApiError) {
        setError(describeError(cause));
      } else {
        setError("Something went wrong. Try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <main id="main" className="sign-in">
      <h1>Sign in to DataHarbor</h1>
      {params.get("expired") === "1" && (
        <p role="status" className="panel">
          Your session ended. Sign in again to continue.
        </p>
      )}
      <form onSubmit={onSubmit} noValidate>
        <label htmlFor="token">API token</label>
        <input
          id="token"
          name="token"
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={token}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? "token-error token-help" : "token-help"}
          onChange={(event) => setToken(event.target.value)}
        />
        <p id="token-help" className="muted">
          Local demo tokens are printed by <code>python -m dataharbor_api.seed</code>.
        </p>
        {error && (
          <p id="token-error" role="alert" className="field-error">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy}>
          {busy ? "Checking…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
