export class ApiError extends Error {
  constructor(readonly status: number, readonly body: unknown) {
    super(`HTTP ${status}`);
    this.name = 'ApiError';
  }
}

let session = new AbortController();
let csrf: string | undefined;
let expired: (() => void) | undefined;

export function replaceSession(csrfToken?: string) {
  session.abort();
  session = new AbortController();
  csrf = csrfToken;
}

export function onSessionExpired(listener?: () => void) {
  expired = listener;
}

export async function requestJson<T>(path: `/${string}`, options: Omit<RequestInit, 'body'> & {
  body?: unknown; sameOrigin?: boolean;
} = {}): Promise<T> {
  if (path.startsWith('//') || path.includes('\\')) throw new TypeError('Expected a relative API path');
  const { body, sameOrigin, signal: callerSignal, ...init } = options;
  if (sameOrigin === false) throw new TypeError('Workspace requests require the same origin');
  const generation = session.signal;
  const signal = callerSignal ? AbortSignal.any([callerSignal, generation]) : generation;
  const headers = new Headers(init.headers);
  headers.set('Accept', 'application/json');
  if (body !== undefined) headers.set('Content-Type', 'application/json');

  const method = (init.method ?? 'GET').toUpperCase();
  if (csrf && !['GET','HEAD','OPTIONS'].includes(method)) headers.set('X-CSRF-Token',csrf);
  const response = await fetch(path, {
    ...init,
    signal,
    credentials: 'same-origin',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const errorBody: unknown = await response.json().catch(() => undefined);
    signal.throwIfAborted();
    if (response.status === 401 && csrf && path !== '/api/v1/auth/login') expired?.();
    throw new ApiError(response.status, errorBody);
  }
  signal.throwIfAborted();
  if (response.status === 204 || response.status === 205) return undefined as T;
  const data = await response.json() as T;
  signal.throwIfAborted();
  return data;
}
