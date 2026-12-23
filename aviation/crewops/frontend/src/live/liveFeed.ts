// Author: Animesh Kumar Dubey
import type { LiveEvent } from '../api/types';
import { readEvents } from './sse';

export type LiveState = 'connecting' | 'live' | 'reconnecting' | 'offline';

export interface LiveOptions {
  /** The notification websocket behind the gateway, e.g. wss://ops.example/ws/notifications. */
  url: string;
  /** The access token goes in the query string: browsers cannot set headers on a WebSocket. */
  token?: () => Promise<string>;
  /**
   * crew-ops-api's server-sent events. Used after the websocket has failed to open twice in a row,
   * for example while no websocket route is deployed.
   */
  sseUrl?: string;
  onEvent: (event: LiveEvent) => void;
  onState: (state: LiveState) => void;
  /** Override for tests. */
  createSocket?: (url: string) => WebSocket;
  maxDelayMs?: number;
}

export interface LiveConnection {
  close(): void;
}

const SOCKET_FAILURES_BEFORE_SSE = 2;

/**
 * Keeps one live connection open and reconnects with capped exponential back-off and jitter. Each
 * websocket message is JSON {"type": "...", "data": {...}}; anything else is ignored.
 */
export function connectLive(options: LiveOptions): LiveConnection {
  const create = options.createSocket ?? ((url: string) => new WebSocket(url));
  const maxDelay = options.maxDelayMs ?? 30_000;
  let socket: WebSocket | undefined;
  let stream: AbortController | undefined;
  let attempt = 0;
  let unopened = 0;
  let closed = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const schedule = () => {
    if (closed) return;
    options.onState('reconnecting');
    const delay = Math.min(maxDelay, 500 * 2 ** attempt) * (0.8 + Math.random() * 0.4);
    attempt += 1;
    timer = setTimeout(() => void open(), delay);
  };

  const opened = () => {
    attempt = 0;
    options.onState('live');
  };

  const openStream = async (sseUrl: string) => {
    stream = new AbortController();
    const token = options.token ? await options.token() : undefined;
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
    await readEvents(sseUrl, headers, opened, options.onEvent, stream.signal);
  };

  const openSocket = async () => {
    let url = options.url;
    if (options.token) {
      const token = await options.token();
      url += `${url.includes('?') ? '&' : '?'}access_token=${encodeURIComponent(token)}`;
    }
    const current = create(url);
    socket = current;
    let wasOpen = false;
    current.onopen = () => {
      wasOpen = true;
      unopened = 0;
      opened();
    };
    current.onmessage = (message: MessageEvent) => {
      const event = parse(message.data);
      if (event) options.onEvent(event);
    };
    current.onclose = () => {
      socket = undefined;
      if (!wasOpen) unopened += 1;
      schedule();
    };
  };

  const open = async () => {
    if (closed) return;
    options.onState(attempt === 0 ? 'connecting' : 'reconnecting');
    // Once the socket has failed to open twice, the stream is used from then on.
    const useStream = options.sseUrl !== undefined && unopened >= SOCKET_FAILURES_BEFORE_SSE;
    try {
      if (useStream && options.sseUrl) {
        await openStream(options.sseUrl);
        schedule();
      } else {
        await openSocket();
      }
    } catch {
      schedule();
    }
  };

  void open();
  return {
    close() {
      closed = true;
      clearTimeout(timer);
      socket?.close();
      stream?.abort();
      options.onState('offline');
    },
  };
}

export function parse(data: unknown): LiveEvent | undefined {
  if (typeof data !== 'string') return undefined;
  try {
    const value = JSON.parse(data) as unknown;
    if (value && typeof value === 'object' && typeof (value as LiveEvent).type === 'string') return value as LiveEvent;
  } catch {
    // Not JSON: ignore.
  }
  return undefined;
}
