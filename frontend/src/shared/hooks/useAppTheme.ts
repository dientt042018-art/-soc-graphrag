import { useContext } from 'react';
import { ThemeContext } from '../context/theme';

export function useAppTheme() {
  const context = useContext(ThemeContext);
  if (!context) throw new Error('Theme provider is required');
  return context;
}
