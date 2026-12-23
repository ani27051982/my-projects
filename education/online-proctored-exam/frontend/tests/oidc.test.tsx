// Author: Animesh Kumar Dubey
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from '../src/App';
import { OidcClient } from '../src/auth/oidc';
import { base64Url, challengeFor, readClaims } from '../src/auth/pkce';

const AUTHORITY = 'https://id.test/realms/exam';
const settings = { authority: AUTHORITY, clientId: 'exam-web' };

const part = (value: unknown) => base64Url(new TextEncoder().encode(JSON.stringify(value)));
const jwt = (claims: unknown) => `${part({ alg: 'RS256' })}.${part(claims)}.signature`;
const accessToken = (changes = {}) => jwt({ sub: 'student-1', tenant_id: 'demo-tenant', role: 'student', name: 'Zoë', ...changes });

/** A sign-in service in a fetch stub. `overrides` change single answers. */
function signInService(overrides: {
  issuer?: string; idToken?: object; access?: object; refresh?: () => Response; discovery?: object; tokens?: object; redeem?: () => Response;
} = {}) {
  const requests: URLSearchParams[] = [];
  let nonce = '';
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/config.json') return json({ auth_mode: 'oidc', oidc_authority: AUTHORITY, oidc_client_id: 'exam-web' });
    if (url.startsWith('/api/')) return json([]);
    if (url.endsWith('openid-configuration')) {
      return json({
        issuer: overrides.issuer ?? AUTHORITY, authorization_endpoint: `${AUTHORITY}/auth`,
        token_endpoint: `${AUTHORITY}/token`, end_session_endpoint: `${AUTHORITY}/logout`, ...overrides.discovery,
      });
    }
    const form = init?.body as URLSearchParams;
    requests.push(form);
    if (form.get('grant_type') === 'refresh_token' && overrides.refresh) return overrides.refresh();
    if (form.get('grant_type') === 'authorization_code' && overrides.redeem) return overrides.redeem();
    return json({
      access_token: accessToken(overrides.access), refresh_token: `refresh-${requests.length}`, expires_in: 300,
      id_token: jwt({ iss: AUTHORITY, aud: 'exam-web', nonce, ...overrides.idToken }), ...overrides.tokens,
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

afterEach(() => vi.useRealTimers());

describe('PKCE', () => {
  it('matches the example in RFC 7636', async () => {
    await expect(challengeFor('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).resolves.toBe('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM');
    expect(() => readClaims('opaque')).toThrow('not a JWT');
  });
});

describe('OIDC client', () => {
  it('sends state, nonce and an S256 challenge, then redeems the code with the verifier', async () => {
    const service = signInService();
    window.location.hash = '/room/e-1';
    const { client, sent } = await signIn(service);
    expect(Object.fromEntries(sent)).toMatchObject({ response_type: 'code', client_id: 'exam-web', code_challenge_method: 'S256', scope: 'openid profile' });
    await expect(client.start()).resolves.toBe(true);
    const form = service.requests[0] as URLSearchParams;
    expect(form.get('code')).toBe('the-code');
    expect(await challengeFor(form.get('code_verifier') as string)).toBe(sent.get('code_challenge'));
    expect(client.identity).toEqual({ tenantId: 'demo-tenant', userId: 'student-1', role: 'student', name: 'Zoë' });
    await expect(client.headers()).resolves.toEqual({ Authorization: `Bearer ${accessToken()}` });
    expect(window.location.search).toBe('');
    expect(window.location.hash).toBe('#/room/e-1');
    expect(JSON.stringify({ ...sessionStorage, ...localStorage })).not.toContain(accessToken());
  });

  it('refuses an answer with another state', async () => {
    const { client } = await signIn(signInService());
    window.history.replaceState(null, '', '/?code=x&state=forged');
    await expect(client.start()).rejects.toThrow('did not match');
  });

  it.each([
    ['another nonce', { idToken: { nonce: 'other' } }, 'could not be verified'],
    ['another audience', { idToken: { aud: ['someone-else'] } }, 'could not be verified'],
    ['an answer without an ID token', { tokens: { id_token: undefined } }, 'could not be verified'],
    ['no role', { access: { role: undefined } }, 'no role'],
  ])('refuses %s', async (_name, overrides, message) => {
    const { client } = await signIn(signInService(overrides));
    await expect(client.start()).rejects.toThrow(message);
    expect(client.identity).toBeNull();
  });

  it.each([
    ['a refusal', 'error=access_denied', 'refused the sign-in. Try again'],
    ['an answer with an empty error and no code', 'error=', 'refused the request'],
  ])('passes on %s of the sign-in service', async (_name, answer, message) => {
    const service = signInService({ redeem: () => new Response('{}', { status: 400 }) });
    const { client, sent } = await signIn(service);
    window.history.replaceState(null, '', `/?${answer}&state=${sent.get('state')}`);
    await expect(client.start()).rejects.toThrow(message);
    expect(client.identity).toBeNull();
    expect(window.location.search).toBe('');
  });

  it.each([
    [{ name: undefined, preferred_username: 'zoe' }, 'zoe'],
    [{ name: undefined }, 'student-1'],
  ])('calls someone without a name by what the token has: %j', async (access, name) => {
    const { client } = await signIn(signInService({ access }));
    await client.start();
    expect(client.identity?.name).toBe(name);
  });

  it('refuses a sign-in service with another name', async () => {
    signInService({ issuer: 'https://evil.test' });
    await expect(new OidcClient(settings, vi.fn()).signIn()).rejects.toThrow('different name');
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

  it('keeps the earlier refresh and ID tokens when a renewal brings no new ones, and assumes five minutes', async () => {
    const answer = () => new Response(JSON.stringify({ access_token: accessToken() }));
    const service = signInService({ refresh: answer, tokens: { expires_in: undefined } });
    const { client, navigate } = await signIn(service);
    vi.useFakeTimers();
    await client.start();
    await vi.advanceTimersByTimeAsync(239_000);
    expect(service.requests).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1_000);
    await vi.advanceTimersByTimeAsync(240_000);
    expect(service.requests.slice(1).map((form) => form.get('refresh_token'))).toEqual(['refresh-1', 'refresh-1']);
    await client.signOut();
    expect(new URL(navigate.mock.lastCall?.[0] as string).searchParams.get('id_token_hint')).toBeTruthy();
  });

  it('tries an early renewal that failed again with the next call', async () => {
    let lost = true;
    const answer = () => {
      if (lost) throw new TypeError('offline');
      return new Response(JSON.stringify({ access_token: accessToken({ name: 'Renewed' }) }));
    };
    const { client } = await signIn(signInService({ refresh: answer }));
    vi.useFakeTimers();
    await client.start();
    client.onEnded = vi.fn();
    await vi.advanceTimersByTimeAsync(240_000);
    expect(client.onEnded).not.toHaveBeenCalled();
    expect(client.identity?.name).toBe('Zoë');
    lost = false;
    await expect(client.headers()).resolves.toEqual({ Authorization: `Bearer ${accessToken({ name: 'Renewed' })}` });
  });

  it('ends when there is nothing to renew with', async () => {
    const service = signInService({ tokens: { refresh_token: undefined } });
    const { client } = await signIn(service);
    await client.start();
    client.onEnded = vi.fn();
    await expect(client.headers(true)).rejects.toMatchObject({ status: 401 });
    expect(client.onEnded).toHaveBeenCalledWith('Your sign-in has ended. Sign in again to go on.');
    expect(service.requests).toHaveLength(1);
  });

  it('ends once when the API keeps refusing the caller', async () => {
    const { client } = await signIn(signInService());
    await client.start();
    client.onRejected();
    expect(client.identity).toBeNull();
    client.onEnded = vi.fn();
    client.onRejected();
    expect(client.onEnded).not.toHaveBeenCalled();
  });

  it('survives a lost connection while renewing but ends when the service says no', async () => {
    let answer: () => Response = () => { throw new TypeError('offline'); };
    const { client } = await signIn(signInService({ refresh: () => answer() }));
    await client.start();
    client.onEnded = vi.fn();
    await expect(client.headers(true)).rejects.toMatchObject({ name: 'NetworkError' });
    answer = () => new Response('{}', { status: 503 });
    await expect(client.headers(true)).rejects.toMatchObject({ name: 'NetworkError' });
    expect(client.onEnded).not.toHaveBeenCalled();
    answer = () => new Response('{}', { status: 400 });
    await expect(client.headers(true)).rejects.toMatchObject({ status: 401 });
    expect(client.onEnded).toHaveBeenCalledOnce();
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
    await client.signOut();
    expect(new URL(navigate.mock.lastCall?.[0] as string).searchParams.has('id_token_hint')).toBe(false);
  });

  it('signs out here when the service has no sign-out page', async () => {
    const { client, navigate } = await signIn(signInService({ discovery: { end_session_endpoint: undefined } }));
    await client.start();
    client.onEnded = vi.fn();
    navigate.mockClear();
    await client.signOut();
    expect(client.onEnded).toHaveBeenCalledWith('You are signed out.');
    expect(client.identity).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
  });
});

/** The page itself can't leave for another site in a test, so this notes where it wanted to go. */
function watchNavigation() {
  const assign = vi.fn();
  vi.stubGlobal('location', { origin: window.location.origin, pathname: '/', search: '', hash: '', assign });
  return assign;
}

describe('app in oidc mode', () => {
  it('goes to the sign-in page with the button, and says when it cannot be reached', async () => {
    const service = signInService();
    render(<App />);
    const button = await screen.findByRole('button', { name: 'Sign in' });
    const assign = watchNavigation();
    service.fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    await userEvent.click(button);
    expect(await screen.findByRole('status')).toHaveTextContent('could not be reached');
    expect(assign).not.toHaveBeenCalled();
    await userEvent.click(button);
    await waitFor(() => expect(assign).toHaveBeenCalledOnce());
    expect(assign.mock.calls[0]?.[0]).toMatch(/^https:\/\/id\.test\/realms\/exam\/auth\?/);
  });

  it('signs out at the sign-in service', async () => {
    await signIn(signInService());
    render(<App />);
    const button = await screen.findByRole('button', { name: 'Sign out' });
    const assign = watchNavigation();
    await userEvent.click(button);
    await waitFor(() => expect(assign).toHaveBeenCalledOnce());
    expect(assign.mock.calls[0]?.[0]).toMatch(/^https:\/\/id\.test\/realms\/exam\/logout\?/);
  });

  it('closes the workspace even when the sign-out page has a broken address', async () => {
    await signIn(signInService({ discovery: { end_session_endpoint: 'not an address' } }));
    render(<App />);
    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.queryByText('Zoë')).toBeNull();
  });

  it('shows a sign-in button, then the workspace for the role, with a bearer token and no identity headers', async () => {
    const service = signInService({ access: { role: 'admin' } });
    const first = render(<App />);
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Demo user')).toBeNull();
    first.unmount();

    await signIn(service);
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Exams' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Reviews' }));
    expect(await screen.findByRole('heading', { name: 'Review queue' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Exams' }));
    expect(await screen.findByRole('heading', { name: 'Exams' })).toBeInTheDocument();
    for (const [url, init] of service.fetchMock.mock.calls) {
      if (!url.startsWith('/api/')) continue;
      expect(Object.keys(init?.headers ?? {})).toEqual(['Authorization']);
    }
  });

  it('says why when the sign-in failed or ended', async () => {
    const service = signInService({ refresh: () => new Response('{}', { status: 400 }) });
    window.history.replaceState(null, '', '/?error=access_denied&state=x');
    const failed = render(<App />);
    expect(await screen.findByText(/did not match this browser tab/)).toBeInTheDocument();
    failed.unmount();

    await signIn(service);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<App />);
    expect(await screen.findByText('Zoë')).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(240_000); });
    expect(await screen.findByText(/Your sign-in has ended/)).toBeInTheDocument();
  });
});
