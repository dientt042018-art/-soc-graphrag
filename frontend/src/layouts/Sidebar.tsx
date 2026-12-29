import { Database, GitBranch, LayoutDashboard, Network, ScanSearch, Shield, type LucideIcon } from 'lucide-react';
import { NavLink } from 'react-router';
import { useAuth } from '../features/auth/context';
import { paths } from '../app/routes';

const navigation: { label: string; links: { to: string; title: string; icon: LucideIcon }[] }[] = [
  { label: 'Workspace', links: [
    { to: paths.dashboard, title: 'Dashboard', icon: LayoutDashboard },
    { to: paths.graph, title: 'Graph Explorer', icon: Network },
    { to: paths.graphrag, title: 'GraphRAG', icon: ScanSearch },
  ] },
  { label: 'Management', links: [
    { to: paths.sources, title: 'Data Sources', icon: Database },
    { to: paths.pipeline, title: 'Data Pipeline', icon: GitBranch },
  ] },
];

export function Sidebar({ collapsed }: { collapsed: boolean }) {
  const admin = useAuth().user?.role === 'admin';
  return (
    <aside className="sidebar" id="app-sidebar">
      <NavLink to={paths.dashboard} className="brand-link" aria-label="SOC GraphRAG">
        <span className="brand-icon"><Shield size={20} aria-hidden="true" /></span>
        {!collapsed && <span>SOC <strong>GraphRAG</strong></span>}
      </NavLink>
      <nav aria-label="Điều hướng chính">
        {admin && <NavLink to={paths.users} className="nav-link" title="Quản lý tài khoản">
          <Shield size={18} aria-hidden="true" />{!collapsed && <span>Quản lý tài khoản</span>}
        </NavLink>}
        {navigation.map(({ label, links }) => (
          <div key={label} className="nav-group" role="group" aria-label={label}>
            {!collapsed && <div className="nav-group-label">{label}</div>}
            {links.map(({ to, title, icon: Icon }) => (
              <NavLink key={to} to={to} end title={collapsed ? title : undefined}
                aria-label={title} className="nav-link">
                <Icon size={18} aria-hidden="true" />
                {!collapsed && <span>{title}</span>}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
    </aside>
  );
}
