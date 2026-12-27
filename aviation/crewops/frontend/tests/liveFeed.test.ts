// Author: Animesh Kumar Dubey
import { describe, expect, it, vi } from 'vitest';
import { connectLive, parse, type LiveState } from '../src/live/liveFeed';
import { parseBlock, readEvents } from '../src/live/sse';

class FakeSocket {
  static made: FakeSocket[] = [];
  onopen?: () => void;
  onmessage?: (message: MessageEvent) => void;
  onclose?: () => void;
  closed = false;
  constructor(readonly url: string) { FakeSocket.made.push(this); }
  close() { this.closed = true; }
}

function start(token?: () => Promise<string>) {
  FakeSocket.made = [];
  const events: unknown[] = [];
  const states: LiveState[] = [];
  const connection = connectLive({
    url: 'ws://gw/ws/notifications',
    token,
    onEvent: (event) => events.push(event),
    onState: (state) => states.push(state),
    createSocket: (url) => new FakeSocket(url) as unknown as WebSocket,
    maxDelayMs: 2000,
  });
  return { connection, events, states };
}

describe('live feed', () => {
  it('connects with the token, passes events on and ignores noise', async () => {
    const { events, states, connection } = start(async () => 'a b');
    await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(1));
    const socket = FakeSocket.made[0]!;
    expect(socket.url).toBe('ws://gw/ws/notifications?access_token=a%20b');
    socket.onopen?.();
    socket.onmessage?.({ data: '{"type":"risk.items","data":{"run_id":"r1"}}' } as MessageEvent);
    socket.onmessage?.({ data: 'not json' } as MessageEvent);
    socket.onmessage?.({ data: '{"no":"type"}' } as MessageEvent);
    expect(events).toEqual([{ type: 'risk.items', data: { run_id: 'r1' } }]);
    expect(states).toEqual(['connecting', 'live']);
    connection.close();
    expect(socket.closed).toBe(true);
    expect(states.at(-1)).toBe('offline');
  });

  it('reconnects with growing, capped delays and stops after close', async () => {
    vi.useFakeTimers();
    const { states, connection } = start();
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeSocket.made[0]!.url).toBe('ws://gw/ws/notifications');
    for (let i = 0; i < 4; i += 1) {
      FakeSocket.made.at(-1)!.onclose?.();
      await vi.advanceTimersByTimeAsync(2500);
    }
    expect(FakeSocket.made).toHaveLength(5);
    expect(states).toContain('reconnecting');
    FakeSocket.made.at(-1)!.onopen?.();
    expect(states.at(-1)).toBe('live');
    connection.close();
    FakeSocket.made.at(-1)!.onclose?.();
    await vi.advanceTimersByTimeAsync(5000);
    expect(FakeSocket.made).toHaveLength(5);
  });

  it('retries when the token cannot be had', async () => {
    vi.useFakeTimers();
    let fail = true;
    const { connection } = start(async () => { if (fail) throw new Error('signed out'); return 't'; });
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeSocket.made).toHaveLength(0);
    fail = false;
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeSocket.made).toHaveLength(1);
    connection.close();
  });

  it('parses only typed JSON strings', () => {
    expect(parse(42)).toBeUndefined();
    expect(parse('null')).toBeUndefined();
    expect(parse('{"type":"x","data":1}')).toEqual({ type: 'x', data: 1 });
  });
});

const streamOf = (chunks: string[]) => new ReadableStream<Uint8Array>({
  start(controller) {
    for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
    controller.close();
  },
});

describe('server-sent events fallback', () => {
  it('parses blocks with names, several data lines and plain text', () => {
    expect(parseBlock('event: scenario\ndata: {"scenario_id":"s1"}')).toEqual({ type: 'scenario', data: { scenario_id: 's1' } });
    expect(parseBlock('data: line one\ndata: line two')).toEqual({ type: 'message', data: 'line one\nline two' });
    expect(parseBlock(': keep-alive')).toBeUndefined();
  });

  it('reads a stream split across chunks with a bearer token', async () => {
    const fetchMock = vi.fn(async () => new Response(streamOf(['event: scenario\r\ndata: {"a":', '1}\r\n\r\nevent: risk\ndata: {}\n\n'])));
    vi.stubGlobal('fetch', fetchMock);
    const events: unknown[] = [];
    const open = vi.fn();
    await readEvents('/api/v1/stream', { Authorization: 'Bearer t' }, open, (e) => events.push(e), new AbortController().signal);
    expect(open).toHaveBeenCalledOnce();
    expect(events).toEqual([{ type: 'scenario', data: { a: 1 } }, { type: 'risk', data: {} }]);
    expect(fetchMock.mock.calls[0]).toEqual(['/api/v1/stream', expect.objectContaining({ headers: { Authorization: 'Bearer t', Accept: 'text/event-stream' } })]);
    vi.stubGlobal('fetch', vi.fn(async () => new Response('no', { status: 403 })));
    await expect(readEvents('/s', {}, open, vi.fn(), new AbortController().signal)).rejects.toThrow('stream answered 403');
  });

  it('switches to the stream after the socket fails to open twice', async () => {
    vi.useFakeTimers();
    FakeSocket.made = [];
    const fetchMock = vi.fn(async () => new Response(streamOf(['event: scenario\ndata: {"id":1}\n\n'])));
    vi.stubGlobal('fetch', fetchMock);
    const events: unknown[] = [];
    const states: LiveState[] = [];
    const connection = connectLive({
      url: 'ws://gw/ws/notifications', sseUrl: '/api/v1/stream', token: async () => 'tok',
      onEvent: (e) => events.push(e), onState: (s) => states.push(s),
      createSocket: (url) => new FakeSocket(url) as unknown as WebSocket, maxDelayMs: 1000,
    });
    await vi.advanceTimersByTimeAsync(0);
    FakeSocket.made[0]!.onclose?.();
    await vi.advanceTimersByTimeAsync(1500);
    FakeSocket.made[1]!.onclose?.();
    await vi.advanceTimersByTimeAsync(1500);
    expect(FakeSocket.made).toHaveLength(2);
    expect(fetchMock).toHaveBeenCalled();
    expect(events).toContainEqual({ type: 'scenario', data: { id: 1 } });
    expect(states).toContain('live');
    connection.close();
  });

  it('goes back to the socket as soon as it opens again, and asks for a reload until then', async () => {
    vi.useFakeTimers();
    FakeSocket.made = [];
    const signals: AbortSignal[] = [];
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
      signals.push(init.signal!);
      return new Response(new ReadableStream({ start: (c) => init.signal!.addEventListener('abort', () => c.error(new Error('aborted'))) }));
    }));
    const events: unknown[] = [];
    const states: LiveState[] = [];
    let signedOut = false;
    const connection = connectLive({
      url: 'ws://gw/ws/notifications', sseUrl: '/api/v1/stream', onEvent: (e) => events.push(e), onState: (s) => states.push(s),
      token: async () => { if (signedOut) throw new Error('signed out'); return 't'; },
      createSocket: (url) => new FakeSocket(url) as unknown as WebSocket, maxDelayMs: 1000, retrySocketMs: 60_000,
    });
    for (let i = 0; i < 2; i += 1) {
      await vi.advanceTimersByTimeAsync(0);
      FakeSocket.made[i]!.onclose?.();
      await vi.advanceTimersByTimeAsync(1500);
    }
    expect(signals).toHaveLength(1);
    expect(states.at(-1)).toBe('live');

    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeSocket.made).toHaveLength(3);
    expect(events).toContainEqual({ type: 'refresh', data: null });
    FakeSocket.made[2]!.onclose?.();
    expect(signals[0]!.aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeSocket.made).toHaveLength(4);
    FakeSocket.made[3]!.onopen?.();
    expect(signals[0]!.aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(120_000);
    expect(signals).toHaveLength(1);
    expect(FakeSocket.made).toHaveLength(4);
    expect(states.at(-1)).toBe('live');

    // The stream that was given up must not keep a later reconnect from trying again.
    signedOut = true;
    FakeSocket.made[3]!.onclose?.();
    await vi.advanceTimersByTimeAsync(5000);
    signedOut = false;
    await vi.advanceTimersByTimeAsync(5000);
    expect(FakeSocket.made).toHaveLength(5);
    connection.close();
  });
});
