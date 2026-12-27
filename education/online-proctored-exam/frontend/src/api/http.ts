// Author: Animesh Kumar Dubey

const API_BASE = '/api';
const TIMEOUT_MS = 15_000;

/** The server answered, and said no. */
export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
    this.name = 'ApiError';
  }
}

/** No answer came back, so nobody knows whether the server acted. */
export class NetworkError extends Error {
  constructor() {
    super('The server could not be reached. Check your connection.');
    this.name = 'NetworkError';
  }
}

export interface AuthSource {
  /** `renew` is true after a 401, when the current token was refused. */
  headers(renew?: boolean): Promise<Record<string, string>>;
  /** The server still refused the caller after a renewal. */
  onRejected(): void;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE';
  body?: unknown;
  headers?: Record<string, string>;
}

export type Http = <T>(path: string, options?: RequestOptions) => Promise<T>;

export function createHttp(auth: AuthSource): Http {
  async function send(path: string, options: RequestOptions, renew: boolean) {
    const headers: Record<string, string> = { ...options.headers, ...(await auth.headers(renew)) };
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    try {
      return await fetch(`${API_BASE}${path}`, {
        method: options.method ?? 'GET',
        headers,
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
    } catch {
      throw new NetworkError();
    }
  }

  return async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    let response = await send(path, options, false);
    if (response.status === 401) response = await send(path, options, true);
    if (response.status === 401) auth.onRejected();
    const text = await response.text().catch(() => { throw new NetworkError(); });
    if (!response.ok) throw toApiError(response.status, text);
    return (text ? JSON.parse(text) : undefined) as T;
  };
}

function toApiError(status: number, text: string): ApiError {
  if (status === 413) return new ApiError(status, 'TOO_LARGE', 'This is too large to save in one go. The limit is 256 KB.');
  try {
    const { error } = JSON.parse(text) as { error: { code: string; message: string } };
    return new ApiError(status, error.code, error.message);
  } catch {
    return new ApiError(status, 'UNKNOWN', `The server answered with status ${status}.`);
  }
}

export const isStatus = (error: unknown, status: number) => error instanceof ApiError && error.status === status;

/** Worth trying again later: no connection, a busy server, or a sign-in that is being renewed. */
export const isTemporary = (error: unknown) =>
  !(error instanceof ApiError) || error.status >= 500 || error.status === 429 || error.status === 401;

/** Turns "there is none" (404) into null. */
export async function orNull<T>(request: Promise<T>): Promise<T | null> {
  try {
    return await request;
  } catch (error) {
    if (isStatus(error, 404)) return null;
    throw error;
  }
}

export function errorText(error: unknown): string {
  if (!(error instanceof Error)) return 'Something went wrong.';
  const text = error.message.trim();
  const sentence = text.charAt(0).toUpperCase() + text.slice(1);
  return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
}
