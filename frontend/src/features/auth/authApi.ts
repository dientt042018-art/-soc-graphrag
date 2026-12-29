import { requestJson } from '../../shared/api/client';

export type Role = 'admin' | 'soc_analyst';
export type User = { id: string; username: string; role: Role };
export type Session = User & { csrf_token: string };
export const passwordMinLength = 8;
export const passwordMaxLength = 128;

export const me = (signal?: AbortSignal) => requestJson<Session>('/api/v1/auth/me', { signal, cache: 'no-store' });
export const signIn = (username: string, password: string) =>
  requestJson<Session>('/api/v1/auth/login', { method: 'POST', body: {username,password} });
export const signOut = () =>
  requestJson<void>('/api/v1/auth/logout', { method: 'POST', body: {} });
