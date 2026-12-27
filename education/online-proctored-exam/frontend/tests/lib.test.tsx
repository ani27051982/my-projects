// Author: Animesh Kumar Dubey
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ApiError, createHttp, errorText, isTemporary, NetworkError, orNull } from '../src/api/http';
import { Dialog } from '../src/components/Dialog';
import { loadConfig } from '../src/config';
import { backoffDelay } from '../src/lib/backoff';
import { ServerClock } from '../src/lib/clock';
import { clockText, plural } from '../src/lib/format';
import { goTo, useHashRoute } from '../src/lib/useHashRoute';
import { useLoad } from '../src/lib/useLoad';
import { useSession } from '../src/session';
import { draftStore } from '../src/student/browserStore';
import { Answer, fakeServer, offline, refuse } from './support';

const auth = (tokens: string[]) => ({
  headers: vi.fn(async () => ({ Authorization: tokens.shift() ?? 'none' })), onRejected: vi.fn(),
});

describe('http', () => {
  it('sends identity headers and JSON, and accepts an empty answer', async () => {
    const server = fakeServer({ 'POST /v1/x': new Answer(202) });
    await expect(createHttp(auth(['a']))('/v1/x', { method: 'POST', body: { n: 1 } })).resolves.toBeUndefined();
    expect(server.calls[0]).toMatchObject({ body: { n: 1 }, headers: { Authorization: 'a', 'Content-Type': 'application/json' } });
  });

  it('renews once after a 401 and reports when that does not help', async () => {
    const server = fakeServer({ 'GET /v1/x': ({ headers }: any) => (headers.Authorization === 'new' ? { ok: true } : new Answer(401)) });
    await expect(createHttp(auth(['old', 'new']))('/v1/x')).resolves.toEqual({ ok: true });
    const refused = auth(['old', 'old']);
    await expect(createHttp(refused)('/v1/x')).rejects.toMatchObject({ status: 401 });
    expect(refused.onRejected).toHaveBeenCalledOnce();
    expect(server.calls).toHaveLength(4);
  });

  it('tells a refusal from a lost connection', async () => {
    fakeServer({ 'GET /v1/a': refuse(409, 'CONFLICT', 'exam time is over'), 'GET /v1/b': offline, 'GET /v1/c': new Answer(502, 'x'), 'GET /v1/d': new Answer(413) });
    const http = createHttp(auth([]));
    await expect(http('/v1/a')).rejects.toMatchObject({ status: 409, code: 'CONFLICT', message: 'exam time is over' });
    await expect(http('/v1/b')).rejects.toBeInstanceOf(NetworkError);
    await expect(http('/v1/c')).rejects.toMatchObject({ status: 502, code: 'UNKNOWN' });
    await expect(http('/v1/d')).rejects.toMatchObject({ status: 413, message: expect.stringContaining('256 KB') });
    await expect(orNull(http('/v1/none'))).resolves.toBeNull();
    await expect(orNull(http('/v1/a'))).rejects.toBeInstanceOf(ApiError);
    expect(isTemporary(new ApiError(400, 'x', 'x'))).toBe(false);
    expect(isTemporary(new ApiError(429, 'x', 'x'))).toBe(true);
    expect(errorText('odd')).toBe('Something went wrong.');
    expect(errorText(new Error('is this fine?'))).toBe('Is this fine?');
  });
});

it('treats an answer that breaks off as a lost connection', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, text: async () => { throw new TypeError('terminated'); } })));
  await expect(createHttp(auth([]))('/v1/x')).rejects.toBeInstanceOf(NetworkError);
});

describe('config', () => {
  it('reads both modes and refuses an incomplete one', async () => {
    const answer = (body: unknown, ok = true) => vi.stubGlobal('fetch', vi.fn(async () => ({ ok, json: async () => body })));
    answer({ auth_mode: 'local' });
    await expect(loadConfig()).resolves.toEqual({ mode: 'local' });
    answer({ auth_mode: 'oidc', oidc_authority: 'https://id.test/realm/', oidc_client_id: 'web' });
    await expect(loadConfig()).resolves.toEqual({ mode: 'oidc', authority: 'https://id.test/realm', clientId: 'web' });
    answer({ auth_mode: 'oidc' });
    await expect(loadConfig()).rejects.toThrow('incomplete');
    answer({}, false);
    await expect(loadConfig()).rejects.toThrow('could not be loaded');
  });
});

describe('small helpers', () => {
  it('formats times and counts', () => {
    expect([clockText(5405), clockText(65), clockText(0.2), clockText(-3)]).toEqual(['1:30:05', '1:05', '0:01', '0:00']);
    expect([plural(1, 'minute'), plural(2, 'minute'), plural(0, 'case has', 'cases have')]).toEqual(['1 minute', '2 minutes', '0 cases have']);
  });

  it('waits longer after each failure, up to a limit', () => {
    expect([1, 2, 3, 9].map((failures) => backoffDelay(failures, () => 1))).toEqual([1_000, 2_000, 4_000, 30_000]);
    expect(backoffDelay(1, () => 0)).toBe(750);
  });

  it('follows the server clock, not the computer clock', () => {
    vi.useFakeTimers({ now: Date.parse('2001-01-01T00:00:00Z') });
    const clock = new ServerClock('2026-12-22T10:00:00Z');
    vi.advanceTimersByTime(5_000);
    vi.setSystemTime(Date.parse('2050-01-01T00:00:00Z'));
    expect(new Date(clock.now()).toISOString()).toBe('2026-12-22T10:00:05.000Z');
    expect(clock.toIso(performance.now())).toBe('2026-12-22T10:00:05.000Z');
  });

  it('survives broken storage', () => {
    sessionStorage.setItem('northstar.drafts.a', '{broken');
    expect(draftStore('a').read()).toEqual({});
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
    expect(() => draftStore('a').write({ q: { text: 'text', expected: [''], others: [] } })).not.toThrow();
  });

  it('needs a session', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    expect(() => renderHook(() => useSession())).toThrow('SessionProvider');
  });
});

describe('hooks', () => {
  it('reads and changes the view in the address', async () => {
    const { result } = renderHook(() => useHashRoute());
    act(() => goTo('room', 'a/b'));
    await waitFor(() => expect(result.current).toEqual(['room', 'a/b']));
  });

  it('ignores an answer that arrives after the key changed', async () => {
    const pending: Record<string, (value: string) => void> = {};
    const { result, rerender } = renderHook(({ id }) => useLoad(() => new Promise<string>((resolve) => { pending[id] = resolve; }), id), { initialProps: { id: 'a' } });
    rerender({ id: 'b' });
    await act(async () => { pending.a?.('old'); });
    expect(result.current.data).toBeUndefined();
    await act(async () => { pending.b?.('new'); });
    expect(result.current.data).toBe('new');
  });

  it('ignores a failure that arrives after the key changed', async () => {
    const pending: Record<string, { resolve: (value: string) => void; reject: (error: Error) => void }> = {};
    const load = (id: string) => new Promise<string>((resolve, reject) => { pending[id] = { resolve, reject }; });
    const { result, rerender } = renderHook(({ id }) => useLoad(() => load(id), id), { initialProps: { id: 'a' } });
    rerender({ id: 'b' });
    await act(async () => { pending.a?.reject(new Error('too late')); });
    expect(result.current).toMatchObject({ error: '', loading: true });
    await act(async () => { pending.b?.resolve('new'); });
    expect(result.current).toMatchObject({ data: 'new', error: '', loading: false });
  });
});

describe('dialog', () => {
  it('keeps Tab inside, closes on cancel and gives the focus back', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const ui = (open: boolean) => (
      <>
        <button type="button">Opener</button>
        {open && <Dialog title="Sure?" onClose={onClose}><button type="button">First</button><button type="button">Last</button></Dialog>}
      </>
    );
    const { rerender } = render(ui(false));
    const opener = screen.getByRole('button', { name: 'Opener' });
    opener.focus();
    rerender(ui(true));
    screen.getByRole('button', { name: 'Last' }).focus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'First' })).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByRole('button', { name: 'Last' })).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByRole('button', { name: 'First' })).toHaveFocus();
    screen.getByRole('dialog', { name: 'Sure?' }).dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(onClose).toHaveBeenCalledOnce();
    rerender(ui(false));
    expect(opener).toHaveFocus();
  });
});
