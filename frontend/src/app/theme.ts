import { theme, type ThemeConfig } from 'antd';
import type { CSSProperties } from 'react';
import type { ThemeMode } from '../shared/types/theme';

const shared = { success: '#22C55E', warning: '#F59E0B', danger: '#EF4444' };
const dark = {
  ...shared,
  background: '#0A101B', sidebar: '#101A29', surface: '#121E2E',
  border: '#263449', primary: '#38BDF8', text: '#EAF0F8', muted: '#A1AEC2',
};
const light = {
  ...shared,
  background: '#F4F7FB', sidebar: '#FFFFFF', surface: '#FFFFFF',
  border: '#D7E0EC', primary: '#036994', text: '#14233A', muted: '#495C75',
};

export function themeSettings(mode: ThemeMode): { config: ThemeConfig; variables: CSSProperties } {
  const palette = mode === 'dark' ? dark : light;
  return {
    config: {
      algorithm: mode === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm,
      token: {
        colorPrimary: palette.primary, colorBgBase: palette.background,
        colorBgContainer: palette.surface, colorBorder: palette.border,
        colorText: palette.text, colorTextSecondary: palette.muted,
        colorSuccess: palette.success, colorWarning: palette.warning, colorError: palette.danger,
        borderRadius: 8, fontFamily: 'Inter, "Segoe UI", system-ui, sans-serif',
      },
    },
    variables: {
      ...Object.fromEntries(Object.entries(palette).map(([key, value]) => [`--color-${key}`, value])),
      colorScheme: mode,
    },
  };
}
