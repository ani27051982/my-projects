// Author: Animesh Kumar Dubey
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import App from '../src/App';
import { OidcClient } from '../src/auth/oidc';
import { base64Url, challengeFor, readClaims } from '../src/auth/pkce';

const AUTHORITY = 'https://id.test/realms/crewops';
const settings = { authority: AUTHORITY, clientId: 'crewops-console' };

const part = (value: unknown) => base64Url(new TextEncoder().encode(JSON.stringify(value)));
const jwt = (claims: unknown) => `${part({ alg: 'RS256' })}.${part(claims)}.signature`;
const accessToken = (changes = {}) => jwt({
  sub: 'u-1', preferred_username: 'dispatcher-1', name: 'Dana Dispatcher', realm_access: { roles: ['dispatcher', 'controller', 'offline_access'] }, ...changes,
});

/** A sign-in service and the gateway in one fetch stub. `overrides` change single answers. */
function signInService(overrides: { issuer?: string; idToken?: object; access?: object; refresh?: () => Response; endSession?: boolean } = {}) {
  const requests: URLSearchParams[] = [];
  let nonce = '';
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/config.json') return json({ auth_mode: 'oidc', oidc_authority: AUTHORITY, oidc_client_id: 'crewops-console' });
    if (url.startsWith('/api/v1/risks')) return json({ run_id: 'r1', generated_at: null, threshold: 0.3, items: [], stale: false });
    if (url.startsWith('/api/')) return json([]);
    if (url.endsWith('openid-configuration')) {
      return json({
        issuer: overrides.issuer ?? AUTHORITY, authorization_endpoint: `${AUTHORITY}/auth`,
        token_endpoint: `${AUTHORITY}/token`, ...(overrides.endSession === false ? {} : { end_session_endpoint: `${AUTHORITY}/logout` }),
      });
    }
    const form = init?.body as URLSearchParams;
    requests.push(form);
    if (form.get('grant_type') === 'refresh_token' && overrides.refresh) return overrides.refresh();
    return json({
      access_token: accessToken(overrides.access), refresh_token: `refresh-${requests.length}`, expires_in: 300,
      id_token: jwt({ iss: AUTHORITY, aud: 'crewops-console', nonce, ...overrides.idToken }),
    });
  });
  vi.stubGlobal('fetch', fetchMock);
  return { requests, fetchMock, setNonce: (value: string) => { nonce = value; } };
}

/** Goes to the sign-in page and comes back with a code, as a browser would. */
async function signIn(service: ReturnType<typeof signInService>) {
  const navigate = vi.fn();
  const before = new OidcClient(settings, navigate);
  await before.signIn();
  const sent = new URL(navigate.mock.calls[0]?.[0] as string).searchParams;
  service.setNonce(sent.get('nonce') as string);
  window.history.replaceState(null, '', `/?code=the-code&state=${sent.get('state')}`);
  const client = new OidcClient(settings, navigate);
  return { client, navigate, sent };
}

class QuietSocket {
  onopen?: () => void;
  onclose?: () => void;
  onmessage?: () => void;
  constructor(readonly url: string) { sockets.push(this); }
  close() {}
}
const sockets: QuietSocket[] = [];

describe('PKCE', () => {
  it('matches the example in RFC 7636', async () => {
    await expect(challengeFor('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).resolves.toBe('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM');
    expect(() => readClaims('opaque')).toThrow('not a JWT');
  });
});

describe('OIDC client', () => {
  it('sends state, nonce and an S256 challenge, then redeems the code with the verifier', async () => {
    const service = signInService();
    window.location.hash = '#recovery';
    const { client, sent } = await signIn(service);
    expect(Object.fromEntries(sent)).toMatchObject({ response_type: 'code', client_id: 'crewops-console', code_challenge_method: 'S256', scope: 'openid profile' });
    await expect(client.start()).resolves.toBe(true);
    const form = service.requests[0] as URLSearchParams;
    expect(form.get('code')).toBe('the-code');
    expect(await challengeFor(form.get('code_verifier') as string)).toBe(sent.get('code_challenge'));
    expect(client.identity).toEqual({ userId: 'dispatcher-1', name: 'Dana Dispatcher', roles: ['dispatcher', 'controller'] });
    await expect(client.accessToken()).resolves.toBe(accessToken());
    expect(window.location.search).toBe('');
    expect(window.location.hash).toBe('#recovery');
    const stored = [sessionStorage, localStorage].flatMap((store) => Object.keys(store).map((key) => store.getItem(key)));
    expect(JSON.stringify(stored)).not.toContain(accessToken());
  });

  it('refuses an answer with another state', async () => {
    const { client } = await signIn(signInService());
    window.history.replaceState(null, '', '/?code=x&state=forged');
    await expect(client.start()).rejects.toThrow('did not match');
  });

  it.each([
    ['another nonce', { idToken: { nonce: 'other' } }, 'could not be verified'],
    ['another audience', { idToken: { aud: ['someone-else'] } }, 'could not be verified'],
    ['no CrewOps role', { access: { realm_access: { roles: ['offline_access'] } } }, 'no CrewOps role'],
  ])('refuses %s', async (_name, overrides, message) => {
    const { client } = await signIn(signInService(overrides));
    await expect(client.start()).rejects.toThrow(message);
    expect(client.identity).toBeNull();
  });

  it('falls back to the subject when the token has no names', async () => {
    const { client } = await signIn(signInService({ access: { preferred_username: undefined, name: '' } }));
    await client.start();
    expect(client.identity).toMatchObject({ userId: 'u-1', name: 'u-1' });
  });

  it('refuses a sign-in service with another name, or one that is down', async () => {
    signInService({ issuer: 'https://evil.test' });
    await expect(new OidcClient(settings, vi.fn()).signIn()).rejects.toThrow('different name');
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 400 })));
    await expect(new OidcClient(settings, vi.fn()).signIn()).rejects.toThrow('refused the request');
  });

  it('treats a sign-in service error as a refusal', async () => {
    const service = signInService();
    const { client, sent } = await signIn(service);
    window.history.replaceState(null, '', `/?error=access_denied&state=${sent.get('state')}`);
    await expect(client.start()).rejects.toThrow('refused the sign-in');
  });

  it('renews before the token ends, once for calls at the same time', async () => {
    const service = signInService();
    const { client } = await signIn(service);
    vi.useFakeTimers();
    await client.start();
    await vi.advanceTimersByTimeAsync(240_000);
    expect(service.requests.at(-1)?.get('refresh_token')).toBe('refresh-1');
    expect(service.requests).toHaveLength(2);
    await Promise.all([client.headers(true), client.headers(true)]);
    expect(service.requests).toHaveLength(3);
  });

  it('survives a lost connection while renewing but ends when the service says no', async () => {
    let answer: () => Response = () => { throw new TypeError('offline'); };
    const { client } = await signIn(signInService({ refresh: () => answer() }));
    await client.start();
    const ended = vi.fn();
    client.listen(ended);
    await expect(client.headers(true)).rejects.toMatchObject({ name: 'NetworkError' });
    answer = () => new Response('{}', { status: 503 });
    await expect(client.headers(true)).rejects.toMatchObject({ name: 'NetworkError' });
    expect(ended).not.toHaveBeenCalled();
    answer = () => new Response('{}', { status: 400 });
    await expect(client.headers(true)).rejects.toMatchObject({ status: 401 });
    expect(ended).toHaveBeenCalledOnce();
    client.onRejected();
    expect(ended).toHaveBeenCalledOnce();
  });

  it('signs in silently after a refresh and shows the button when that is not possible', async () => {
    const service = signInService();
    const { client, navigate } = await signIn(service);
    await client.start();
    void new OidcClient(settings, navigate).start();
    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(2));
    const silent = new URL(navigate.mock.calls[1]?.[0] as string).searchParams;
    expect(silent.get('prompt')).toBe('none');
    window.history.replaceState(null, '', `/?error=login_required&state=${silent.get('state')}`);
    await expect(new OidcClient(settings, navigate).start()).resolves.toBe(false);
  });

  it('forgets everything at sign-out', async () => {
    const { client, navigate } = await signIn(signInService());
    await client.start();
    await client.signOut();
    const url = new URL(navigate.mock.calls.at(-1)?.[0] as string);
    expect(url.pathname).toMatch(/logout$/);
    expect(url.searchParams.get('id_token_hint')).toBeTruthy();
    await expect(client.headers()).rejects.toMatchObject({ status: 401 });
  });

  it('says signed out when the service has no sign-out page', async () => {
    const { client } = await signIn(signInService({ endSession: false }));
    await client.start();
    const ended = vi.fn();
    client.listen(ended);
    await client.signOut();
    expect(ended).toHaveBeenCalledWith('You are signed out.');
  });
});

describe('console in oidc mode', () => {
  it('shows a sign-in button, then the console with a bearer token and a live socket', async () => {
    vi.stubGlobal('WebSocket', QuietSocket);
    const service = signInService();
    const first = render(<App />);
    const button = await screen.findByRole('button', { name: 'Sign in' });
    service.fetchMock.mockImplementationOnce(async () => { throw new TypeError('offline'); });
    await userEvent.click(button);
    expect(await screen.findByText(/cannot be reached/)).toBeInTheDocument();
    first.unmount();

    await signIn(service);
    render(<App />);
    expect(await screen.findByText('Dana Dispatcher')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Recovery' }));
    expect(await screen.findByText(/No scenarios yet/)).toBeInTheDocument();
    for (const [url, init] of service.fetchMock.mock.calls) {
      if (!url.startsWith('/api/')) continue;
      expect((init?.headers as Record<string, string>).Authorization).toMatch(/^Bearer /);
    }
    await waitFor(() => expect(sockets.at(-1)?.url).toMatch(/^ws:\/\/.*\/ws\/notifications\?access_token=/));
    act(() => sockets.at(-1)?.onopen?.());
    expect(await screen.findByText('Live')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  });

  it('says why when the sign-in failed or ended, and the sign-in button tries again', async () => {
    vi.stubGlobal('WebSocket', QuietSocket);
    const service = signInService({ refresh: () => new Response('{}', { status: 400 }) });
    window.history.replaceState(null, '', '/?error=access_denied&state=x');
    const failed = render(<App />);
    expect(await screen.findByText(/did not match this browser tab/)).toBeInTheDocument();
    failed.unmount();

    await signIn(service);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<App />);
    expect(await screen.findByText('Dana Dispatcher')).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(240_000); });
    expect(await screen.findByText(/Your sign-in has ended/)).toBeInTheDocument();
  });
});
