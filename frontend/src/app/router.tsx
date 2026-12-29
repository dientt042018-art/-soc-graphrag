import { lazy, Suspense, useState } from 'react';
import { BrowserRouter, Link, Navigate, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router';
import { DashboardPage } from '../features/dashboard/DashboardPage';
import { DataPipelinePage } from '../features/data-pipeline/DataPipelinePage';
import { DataSourcesPage } from '../features/data-sources/DataSourcesPage';
import { SystemStatusPage } from '../features/system-status/SystemStatusPage';
import { MainLayout } from '../layouts/MainLayout';
import { useGraphRAG } from '../features/graphrag/hooks/useGraphRAG';
import type { EvidenceTransfer } from '../features/graphrag/components/ImportEvidence';
import { AuthProvider } from '../features/auth/AuthProvider';
import { useAuth } from '../features/auth/context';
import { LoginPage } from '../features/auth/LoginPage';
import { UserManagementPage } from '../features/users/UserManagementPage';
import { paths } from './routes';

const GraphExplorerPage = lazy(() => import('../features/graph-explorer/GraphExplorerPage'));
const GraphRAGPage = lazy(() => import('../features/graphrag/GraphRAGPage'));

function NotFoundPage() {
  return (
    <section className="not-found">
      <h1>Không tìm thấy trang</h1>
      <Link to={paths.dashboard}>Về Dashboard</Link>
    </section>
  );
}

function InvestigationViews() {
  const chat = useGraphRAG();
  const location = useLocation();
  const navigate = useNavigate();
  const [request, setRequest] = useState<EvidenceTransfer>();
  function transfer(evidence: EvidenceTransfer) {
    setRequest(evidence);
    if (location.pathname !== paths.graph) navigate(paths.graph);
  }
  return <>
    <div hidden={location.pathname !== paths.graph}>
      <Suspense fallback={<p role="status">Đang tải Graph Explorer…</p>}>
        <GraphExplorerPage chat={chat} transfer={transfer} request={request} dismiss={() => setRequest(undefined)}
          openWorkspace={() => navigate(paths.graphrag)} />
      </Suspense>
    </div>
    <div hidden={location.pathname !== paths.graphrag}>
      <Suspense fallback={<p role="status">Đang tải GraphRAG…</p>}>
        <GraphRAGPage model={chat} transfer={transfer} />
      </Suspense>
    </div>
  </>;
}

function Protected() {
  const auth = useAuth();
  const location = useLocation();
  if (auth.status === 'checking') return <p role="status">Đang xác minh phiên…</p>;
  if (!auth.user) return <Navigate to="/login" replace
    state={auth.generation === 0 ? {from:location.pathname + location.search} : undefined} />;
  return <Outlet key={auth.generation} />;
}

function Admin() {
  return useAuth().user?.role === 'admin' ? <Outlet /> : <Navigate to={paths.dashboard} replace />;
}

export function AppRouter() {
  return (
    <BrowserRouter><AuthProvider>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route element={<Protected />}>
        <Route element={<MainLayout />}>
          <Route index element={<Navigate to={paths.dashboard} replace />} />
          <Route path={paths.dashboard} element={<DashboardPage />} />
          <Route element={<InvestigationViews />}>
            <Route path={paths.graph} />
            <Route path={paths.graphrag} />
          </Route>
          <Route path={paths.sources} element={<DataSourcesPage />} />
          <Route path={paths.pipeline} element={<DataPipelinePage />} />
          <Route path={paths.status} element={<SystemStatusPage />} />
          <Route element={<Admin />}><Route path={paths.users} element={<UserManagementPage />} /></Route>
          <Route path="*" element={<NotFoundPage />} />
        </Route>
        </Route>
      </Routes>
    </AuthProvider></BrowserRouter>
  );
}
