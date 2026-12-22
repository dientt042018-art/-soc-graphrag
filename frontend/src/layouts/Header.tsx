import { Button, Tooltip } from 'antd';
import { HeartPulse, Moon, PanelLeftClose, PanelLeftOpen, Sun } from 'lucide-react';
import { NavLink } from 'react-router';
import { paths } from '../app/routes';
import { useAppTheme } from '../shared/hooks/useAppTheme';

export function Header({ collapsed, onToggleSidebar }: { collapsed: boolean; onToggleSidebar: () => void }) {
  const { mode, toggle } = useAppTheme();
  const sidebarLabel = collapsed ? 'Mở rộng thanh bên' : 'Thu gọn thanh bên';
  const modeLabel = mode === 'dark' ? 'Bật giao diện sáng' : 'Bật giao diện tối';
  return (
    <header className="topbar">
      <Tooltip title={sidebarLabel}>
        <Button type="text" aria-label={sidebarLabel} aria-controls="app-sidebar"
          aria-expanded={!collapsed} onClick={onToggleSidebar}
          icon={collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />} />
      </Tooltip>
      <div className="topbar-actions">
        <Tooltip title="Trạng thái hệ thống">
          <NavLink to={paths.status} className="status-link" aria-label="Trạng thái hệ thống">
            <HeartPulse size={18} aria-hidden="true" />
          </NavLink>
        </Tooltip>
        <Tooltip title={modeLabel}>
          <Button type="text" aria-label={modeLabel} onClick={toggle}
            icon={mode === 'dark' ? <Sun size={18} /> : <Moon size={18} />} />
        </Tooltip>
      </div>
    </header>
  );
}
