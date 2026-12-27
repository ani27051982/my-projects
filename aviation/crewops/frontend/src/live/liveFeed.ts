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
   * for example while no websocket route is deployed. The socket is tried again every retrySocketMs and
   * takes over as soon as it opens. The stream carries less than the socket (only what its own crew-ops-api
   * replica sees), so each of those tries also reports {"type": "refresh"}: reload everything.
   */
  sseUrl?: string;
  retrySocketMs?: number;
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
  let probe: ReturnType<typeof setTimeout> | undefined;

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

  /** Reads the stream to its end; false when it was given up for the socket (or by close). */
  const openStream = async (sseUrl: string) => {
    const current = new AbortController();
    stream = current;
    const token = options.token ? await options.token() : undefined;
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
    try {
      await readEvents(sseUrl, headers, opened, options.onEvent, current.signal);
    } catch (failure) {
      if (!current.signal.aborted) throw failure;
    }
    return !current.signal.aborted;
  };

  /** While the stream is in use: look now and then whether the socket opens again. */
  const probeLater = () => {
    clearTimeout(probe);
    if (closed) return;
    probe = setTimeout(() => {
      options.onEvent({ type: 'refresh', data: null });
      openSocket(true).catch(probeLater);
    }, options.retrySocketMs ?? 60_000);
  };

  const openSocket = async (besideStream = false) => {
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
      clearTimeout(timer);
      clearTimeout(probe);
      stream?.abort();
      opened();
    };
    current.onmessage = (message: MessageEvent) => {
      const event = parse(message.data);
      if (event) options.onEvent(event);
    };
    current.onclose = () => {
      socket = undefined;
      if (!wasOpen) unopened += 1;
      if (besideStream && !wasOpen) probeLater();
      else schedule();
    };
  };

  const open = async () => {
    if (closed) return;
    options.onState(attempt === 0 ? 'connecting' : 'reconnecting');
    // Once the socket has failed to open twice, the stream is used until the socket opens again.
    const useStream = options.sseUrl !== undefined && unopened >= SOCKET_FAILURES_BEFORE_SSE;
    try {
      if (useStream && options.sseUrl) {
        probeLater();
        if (await openStream(options.sseUrl)) schedule();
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
      clearTimeout(probe);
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
