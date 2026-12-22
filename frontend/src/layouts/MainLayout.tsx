import { useState } from 'react';
import { Outlet } from 'react-router';
import { readPreference, writePreference } from '../shared/utils/preferences';
import { Header } from './Header';
import { Sidebar } from './Sidebar';

export function MainLayout() {
  const [collapsed, setCollapsed] = useState(() => readPreference('sidebar') === 'collapsed');
  function toggleSidebar() {
    writePreference('sidebar', collapsed ? 'expanded' : 'collapsed');
    setCollapsed(!collapsed);
  }
  return (
    <div className="app-layout" data-collapsed={collapsed}>
      <a className="skip-link" href="#main-content">Đến nội dung chính</a>
      <Sidebar collapsed={collapsed} />
      <div className="app-workspace">
        <Header collapsed={collapsed} onToggleSidebar={toggleSidebar} />
        <main className="main-content" id="main-content" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
