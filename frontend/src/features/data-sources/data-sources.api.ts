import { ApiError, requestJson } from '../../shared/api/client';
import type { Binding, Client, Environment, Registration, Source } from './data-sources.types';

const sourcePath = (id: string) => `/api/v1/sources/${encodeURIComponent(id)}` as const;
const environmentPath = (id: string) => `/api/v1/environments/${encodeURIComponent(id)}` as const;

export const listEnvironments = (signal: AbortSignal) =>
  requestJson<Environment[]>('/api/v1/environments', { sameOrigin: true, signal });
export const listSources = (id: string, signal: AbortSignal) =>
  requestJson<Source[]>(`${environmentPath(id)}/sources`, { sameOrigin: true, signal });
export const listClients = (id: string, signal: AbortSignal) =>
  requestJson<Client[]>(`${environmentPath(id)}/clients`, { sameOrigin: true, signal });
export const getSource = (id: string, signal: AbortSignal) =>
  requestJson<Source>(sourcePath(id), { sameOrigin: true, signal });
export const listBindings = (id: string, signal: AbortSignal) =>
  requestJson<Binding[]>(`${sourcePath(id)}/bindings`, { sameOrigin: true, signal });
export const registerSource = (id: string, body: Registration) =>
  requestJson<Source>(`${environmentPath(id)}/sources`, { sameOrigin: true, method: 'POST', body });
export const renameSource = (id: string, name: string) =>
  requestJson<Source>(sourcePath(id), { sameOrigin: true, method: 'PATCH', body: { name } });
export const disableSource = (id: string) =>
  requestJson<Source>(`${sourcePath(id)}/disable`, { sameOrigin: true, method: 'POST', body: {} });

export function writeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 409) {
      const detail = error.body && typeof error.body === 'object' && 'detail' in error.body
        ? error.body.detail : null;
      return detail === 'External Source ID already exists for this Client'
        ? 'External Source ID đã tồn tại trên Client này.'
        : 'Environment hoặc Client đã bị vô hiệu hóa. Hãy làm mới danh sách.';
    }
    if (error.status === 422) return 'Dữ liệu không hợp lệ hoặc Client không thuộc Environment này.';
    if (error.status === 404) return 'Không tìm thấy bản ghi. Hãy làm mới danh sách.';
    if (error.status === 403) return 'Chỉ có thể chỉnh sửa Source qua kết nối localhost cùng origin.';
  }
  return 'Không xác nhận được thao tác. Hãy làm mới danh sách trước khi thử lại.';
}
