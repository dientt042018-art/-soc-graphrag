import { lazy, Suspense } from 'react';
import { BrowserRouter, Link, Navigate, Route, Routes } from 'react-router';
import { DashboardPage } from '../features/dashboard/DashboardPage';
import { DataPipelinePage } from '../features/data-pipeline/DataPipelinePage';
import { DataSourcesPage } from '../features/data-sources/DataSourcesPage';
import { EventsPage } from '../features/events/EventsPage';
import { SystemStatusPage } from '../features/system-status/SystemStatusPage';
import { MainLayout } from '../layouts/MainLayout';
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

export function AppRouter() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<MainLayout />}>
          <Route index element={<Navigate to={paths.dashboard} replace />} />
          <Route path={paths.dashboard} element={<DashboardPage />} />
          <Route path={paths.events} element={<EventsPage />} />
          <Route path={paths.graph} element={
            <Suspense fallback={<p role="status">Đang tải Graph Explorer…</p>}><GraphExplorerPage /></Suspense>
          } />
          <Route path={paths.graphrag} element={
            <Suspense fallback={<p role="status">Đang tải GraphRAG…</p>}><GraphRAGPage /></Suspense>
          } />
          <Route path={paths.sources} element={<DataSourcesPage />} />
          <Route path={paths.pipeline} element={<DataPipelinePage />} />
          <Route path={paths.status} element={<SystemStatusPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
