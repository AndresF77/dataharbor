import type { ApiError } from "../api/client";
import { describeError } from "../lib/useApi";

export function ErrorPanel({ error, onRetry }: { error: ApiError; onRetry?: () => void }) {
  const canRetry = onRetry && (error.status === 0 || error.status >= 500);
  return (
    <div role="alert" className="panel panel-error">
      <p>{describeError(error)}</p>
      {error.requestId && (
        <p className="muted">
          Request id: <code>{error.requestId}</code>
        </p>
      )}
      {canRetry && (
        <button type="button" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}
