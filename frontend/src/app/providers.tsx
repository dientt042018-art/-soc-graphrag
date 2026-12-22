import { ConfigProvider } from 'antd';
import { useState, type PropsWithChildren } from 'react';
import { ThemeContext } from '../shared/context/theme';
import type { ThemeMode } from '../shared/types/theme';
import { readPreference, writePreference } from '../shared/utils/preferences';
import { themeSettings } from './theme';

export function AppProviders({ children }: PropsWithChildren) {
  const [mode, setMode] = useState<ThemeMode>(() => readPreference('theme') === 'light' ? 'light' : 'dark');
  const { config, variables } = themeSettings(mode);
  function toggle() {
    const next = mode === 'dark' ? 'light' : 'dark';
    writePreference('theme', next);
    setMode(next);
  }

  return (
    <ThemeContext.Provider value={{ mode, toggle }}>
      <ConfigProvider theme={config}>
        <div className="app-theme" data-theme={mode} style={variables}>{children}</div>
      </ConfigProvider>
    </ThemeContext.Provider>
  );
}
