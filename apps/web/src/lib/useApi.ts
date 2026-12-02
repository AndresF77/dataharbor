import { useEffect, useState } from "react";
import { ApiError } from "../api/client";
import { useSession } from "../auth/session";

export type Load<T> =
  | { state: "loading" }
  | { state: "error"; error: ApiError }
  | { state: "ready"; data: T };

/**
 * Run `fetcher` with the session token whenever `deps` change. A 401 ends the
 * session (the route guard then asks the user to sign in again); other failures are returned.
 */
export function useApi<T>(
  fetcher: (token: string, signal: AbortSignal) => Promise<T>,
  deps: readonly unknown[],
): [Load<T>, () => void] {
  const { token, expire } = useSession();
  const [load, setLoad] = useState<Load<T>>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    setLoad({ state: "loading" });
    fetcher(token, controller.signal).then(
      (data) => setLoad({ state: "ready", data }),
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const apiError =
          error instanceof ApiError
            ? error
            : new ApiError(0, "error", "Something went wrong", null);
        if (apiError.status === 401) {
          expire();
          return;
        }
        setLoad({ state: "error", error: apiError });
      },
    );
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, attempt, ...deps]);

  return [load, () => setAttempt((n) => n + 1)];
}

/** Plain-language text for an API failure; the request id helps support find the log line. */
export function describeError(error: ApiError): string {
  if (error.status === 0) return "The DataHarbor API could not be reached. Check that it is running.";
  if (error.status === 403) return "Your role in this workspace does not allow this.";
  if (error.status === 404) return "Not found, or you are not a member of this workspace.";
  if (error.status >= 500) return "The API had a problem answering. Try again in a moment.";
  return error.message;
}
