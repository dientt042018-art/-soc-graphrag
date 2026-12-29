import { createContext, useContext } from 'react';
import type { User } from './authApi';

export type Draft = { save: () => Promise<boolean | undefined>; busy: boolean };
export const AuthContext = createContext<{
  user: User | null;
  status: 'checking' | 'authenticated' | 'anonymous';
  generation: number;
  error: string;
  busy: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  registerDraft: (draft: Draft) => () => void;
} | null>(null);

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error('AuthProvider is required');
  return value;
}
