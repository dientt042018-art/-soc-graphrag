export class ApiError extends Error {
  constructor(readonly status: number, readonly body: unknown) {
    super(`HTTP ${status}`);
    this.name = 'ApiError';
  }
}

const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '');

export async function requestJson<T>(path: `/${string}`, options: Omit<RequestInit, 'body'> & {
  body?: unknown; sameOrigin?: boolean;
} = {}): Promise<T> {
  if (path.startsWith('//') || path.includes('\\')) throw new TypeError('Expected a relative API path');
  const { body, sameOrigin, ...init } = options;
  const headers = new Headers(init.headers);
  headers.set('Accept', 'application/json');
  if (body !== undefined) headers.set('Content-Type', 'application/json');

  const response = await fetch(`${sameOrigin ? '' : baseUrl}${path}`, {
    ...init,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const errorBody: unknown = await response.json().catch(() => undefined);
    init.signal?.throwIfAborted();
    throw new ApiError(response.status, errorBody);
  }
  if (response.status === 204 || response.status === 205) return undefined as T;
  return response.json() as Promise<T>;
}
