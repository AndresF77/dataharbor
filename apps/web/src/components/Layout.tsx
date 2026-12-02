import { Link, Outlet, useNavigate } from "react-router";
import { useSession } from "../auth/session";

export function Layout() {
  const { signOut } = useSession();
  const navigate = useNavigate();
  return (
    <>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="app-header">
        <Link to="/workspaces" className="brand">
          DataHarbor
        </Link>
        <nav aria-label="Main">
          <Link to="/workspaces">Workspaces</Link>
        </nav>
        <button
          type="button"
          className="link-button"
          onClick={() => {
            signOut();
            navigate("/sign-in", { replace: true });
          }}
        >
          Sign out
        </button>
      </header>
      <main id="main" tabIndex={-1}>
        <Outlet />
      </main>
    </>
  );
}
