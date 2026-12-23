// Port of frontend/src/api/api.js, plus a timeout and a configurable base URL.
import { API_KEY, getBaseUrl } from './config';
import { translateError } from './errors';

export const TIMEOUT_MS = 10_000;

export class ApiError extends Error {
  constructor(
    message: string,
    /** HTTP status, or 0 without a usable answer (a write may still have been done). */
    readonly status: number,
    /** Raw FastAPI "detail" (the tax 409 sends {message, outstanding_eur}). */
    readonly detail: unknown = null,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

// FastAPI "detail": a string (HTTPException), a list (422 validation) or an object.
export function formatErrorDetail(detail: unknown): string | null {
  if (typeof detail === 'string') return detail;

  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        const field = Array.isArray(d?.loc) ? d.loc[d.loc.length - 1] : null;
        return field ? `${field}: ${d.msg}` : d?.msg;
      })
      .filter(Boolean)
      .join('; ');
  }

  const message = (detail as { message?: unknown } | null)?.message;
  return typeof message === 'string' ? message : null;
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE';
  body?: string | FormData;
  headers?: Record<string, string>;
  /** Overrides the saved server URL (used to test a URL before saving it). */
  baseUrl?: string;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { baseUrl, headers, ...init } = options;
  const url = `${baseUrl ?? (await getBaseUrl())}${path}`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);

  try {
    let response: Response;
    try {
      response = await fetch(url, {
        ...init,
        headers: { 'X-API-Key': API_KEY, ...headers },
        signal: controller.signal,
      });
    } catch {
      throw new ApiError(
        controller.signal.aborted ? 'The server did not answer in time' : 'Cannot reach the server',
        0,
      );
    }

    // The API only answers 403 for a wrong key, with "Forbidden" as its whole explanation.
    if (response.status === 403) {
      throw new ApiError('API key refused. Check EXPO_PUBLIC_API_KEY', 403);
    }

    if (!response.ok) {
      const body = await response.json().catch(() => null);
      const detail = body?.detail ?? null;
      const message = formatErrorDetail(detail);
      throw new ApiError(
        message ? translateError(message) : `API error: ${response.status}`,
        response.status,
        detail,
      );
    }

    try {
      return (await response.json()) as T;
    } catch (error) {
      // Status 0: the server accepted the request, but its answer is lost.
      throw new ApiError(
        controller.signal.aborted
          ? 'The server did not answer in time'
          : error instanceof SyntaxError
            ? 'Unexpected answer from the server'
            : 'The connection to the server was lost',
        0,
      );
    }
  } finally {
    clearTimeout(timer);
  }
}

const json = (method: 'POST' | 'PUT', data: unknown): RequestOptions => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: data === undefined ? undefined : JSON.stringify(data),
});

export const apiGet = <T>(path: string) => request<T>(path);
export const apiPost = <T>(path: string, data?: unknown) => request<T>(path, json('POST', data));
export const apiPut = <T>(path: string, data?: unknown) => request<T>(path, json('PUT', data));
export const apiDelete = <T>(path: string) => request<T>(path, { method: 'DELETE' });

export function apiForm<T>(path: string, data: Record<string, string | number>) {
  const form = new FormData();
  Object.entries(data).forEach(([key, value]) => form.append(key, String(value)));
  // No Content-Type here: fetch adds the multipart boundary itself.
  return request<T>(path, { method: 'POST', body: form });
}
