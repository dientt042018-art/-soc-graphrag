import { createContext } from 'react';
import type { ThemeMode } from '../types/theme';

export const ThemeContext = createContext<{
  mode: ThemeMode;
  toggle: () => void;
} | null>(null);
