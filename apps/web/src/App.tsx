import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import { useSession } from "./auth/session";
import { Layout } from "./components/Layout";
import { DatasetDetail } from "./pages/DatasetDetail";
import { Datasets } from "./pages/Datasets";
import { IncidentDetail } from "./pages/IncidentDetail";
import { Incidents } from "./pages/Incidents";
import { SignIn } from "./pages/SignIn";
import { Workspaces } from "./pages/Workspaces";

function RequireSession({ children }: { children: ReactNode }) {
  const { token, expired } = useSession();
  const location = useLocation();
  if (!token) {
    const params = new URLSearchParams({ returnTo: location.pathname + location.search });
    if (expired) params.set("expired", "1");
    return <Navigate to={`/sign-in?${params}`} replace />;
  }
  return children;
}

export function App() {
  return (
    <Routes>
      <Route path="/sign-in" element={<SignIn />} />
      <Route
        element={
          <RequireSession>
            <Layout />
          </RequireSession>
        }
      >
        <Route path="/workspaces" element={<Workspaces />} />
        <Route path="/workspaces/:workspaceId/datasets" element={<Datasets />} />
        <Route
          path="/workspaces/:workspaceId/datasets/:datasetId"
          element={<DatasetDetail />}
        />
        <Route path="/workspaces/:workspaceId/incidents" element={<Incidents />} />
        <Route
          path="/workspaces/:workspaceId/incidents/:incidentId"
          element={<IncidentDetail />}
        />
      </Route>
      <Route path="*" element={<Navigate to="/workspaces" replace />} />
    </Routes>
  );
}
