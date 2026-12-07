import { Link } from "react-router";
import { listWorkspaces } from "../api/client";
import { ErrorPanel } from "../components/ErrorPanel";
import { useApi } from "../lib/useApi";

export function Workspaces() {
  const [load, retry] = useApi((token, signal) => listWorkspaces(token, signal), []);

  return (
    <section aria-labelledby="workspaces-heading">
      <h1 id="workspaces-heading">Workspaces</h1>
      {load.state === "loading" && <p role="status">Loading workspaces…</p>}
      {load.state === "error" && <ErrorPanel error={load.error} onRetry={retry} />}
      {load.state === "ready" &&
        (load.data.length === 0 ? (
          <p className="panel">You are not a member of any workspace yet. Ask a workspace admin to add you.</p>
        ) : (
          <ul className="card-list">
            {load.data.map((workspace) => (
              <li key={workspace.id}>
                <Link to={`/workspaces/${workspace.id}/datasets`}>{workspace.name}</Link>
                <span className="muted"> · {workspace.slug} · your role: {workspace.role} · </span>
                <Link to={`/workspaces/${workspace.id}/incidents`}>
                  Incidents<span className="visually-hidden"> in {workspace.name}</span>
                </Link>
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}
