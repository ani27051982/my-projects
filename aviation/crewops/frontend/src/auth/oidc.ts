// Author: Animesh Kumar Dubey
import { ApiError, NetworkError, type AuthSource } from '../api/http';
import { rolesFrom, type Identity } from './identity';
import { challengeFor, randomToken, readClaims } from './pkce';

interface Discovery {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
}

interface TokenResponse {
  access_token: string;
  refresh_token?: string;
  id_token?: string;
  expires_in?: number;
}

interface Tokens {
  access: string;
  refresh?: string;
  id?: string;
  expiresAt: number;
}

/** What has to survive the trip to the sign-in page and back. Never a token. */
interface PendingSignIn {
  state: string;
  nonce: string;
  verifier: string;
  hash: string;
}

export interface OidcSettings {
  authority: string;
  clientId: string;
}

const PENDING_KEY = 'crewops.sign-in';
const RETURNING_KEY = 'crewops.signed-in-before';
const DEFAULT_LIFETIME_SECONDS = 300;
const LONGEST_MARGIN_MS = 60_000;

const goTo = (url: string) => window.location.assign(url);
const text = (value: unknown): string | undefined => (typeof value === 'string' && value ? value : undefined);

/** Authorization code flow with PKCE. Tokens live in this object only, so a refresh signs in again silently. */
export class OidcClient implements AuthSource {
  identity: Identity | null = null;
  onEnded: (message: string) => void = () => undefined;

  private tokens: Tokens | null = null;
  private discovery?: Promise<Discovery>;
  private renewal?: Promise<void>;
  private renewTimer?: ReturnType<typeof setTimeout>;
  private started?: Promise<boolean>;

  constructor(private readonly settings: OidcSettings, private readonly navigate = goTo) {}

  /** True when someone is signed in. False means: show the sign-in button. */
  start(): Promise<boolean> {
    this.started ??= this.resume();
    return this.started;
  }

  async signIn(silent = false): Promise<void> {
    const { authorization_endpoint } = await this.discover();
    const pending: PendingSignIn = {
      state: randomToken(), nonce: randomToken(), verifier: randomToken(), hash: window.location.hash,
    };
    sessionStorage.setItem(PENDING_KEY, JSON.stringify(pending));
    const url = new URL(authorization_endpoint);
    url.search = new URLSearchParams({
      ...Object.fromEntries(url.searchParams),
      response_type: 'code',
      client_id: this.settings.clientId,
      redirect_uri: this.redirectUri(),
      scope: 'openid profile',
      state: pending.state,
      nonce: pending.nonce,
      code_challenge: await challengeFor(pending.verifier),
      code_challenge_method: 'S256',
      ...(silent ? { prompt: 'none' } : {}),
    }).toString();
    this.navigate(url.toString());
  }

  async signOut(): Promise<void> {
    const idToken = this.tokens?.id;
    this.forget();
    const { end_session_endpoint } = await this.discover();
    if (!end_session_endpoint) return this.onEnded('You are signed out.');
    const url = new URL(end_session_endpoint);
    url.searchParams.set('client_id', this.settings.clientId);
    url.searchParams.set('post_logout_redirect_uri', this.redirectUri());
    if (idToken) url.searchParams.set('id_token_hint', idToken);
    this.navigate(url.toString());
  }

  async headers(renew = false): Promise<Record<string, string>> {
    if (renew || (this.tokens && Date.now() >= this.tokens.expiresAt)) await this.renew();
    if (!this.tokens) throw new ApiError(401, 'SIGNED_OUT', 'Your sign-in has ended.');
    return { Authorization: `Bearer ${this.tokens.access}` };
  }

  /** Who to tell when the sign-in ends on its own. */
  listen(onEnded: (message: string) => void): void {
    this.onEnded = onEnded;
  }

  /** The current access token, renewed first when it is about to end. Used by the live feed. */
  async accessToken(): Promise<string> {
    const headers = await this.headers();
    return (headers.Authorization ?? '').replace(/^Bearer /, '');
  }

  onRejected(): void {
    this.end('Your sign-in has ended. Sign in again to go on.');
  }

  private async resume(): Promise<boolean> {
    const params = new URLSearchParams(window.location.search);
    if (params.has('state') && (params.has('code') || params.has('error'))) return this.finishSignIn(params);
    if (!sessionStorage.getItem(RETURNING_KEY)) return false;
    sessionStorage.removeItem(RETURNING_KEY);
    await this.signIn(true);
    return new Promise(() => undefined); // The page is on its way to the sign-in service.
  }

  private async finishSignIn(params: URLSearchParams): Promise<boolean> {
    const pending = JSON.parse(sessionStorage.getItem(PENDING_KEY) ?? 'null') as PendingSignIn | null;
    sessionStorage.removeItem(PENDING_KEY);
    window.history.replaceState(null, '', window.location.pathname + (pending?.hash ?? ''));
    if (!pending || params.get('state') !== pending.state) {
      throw new Error('The sign-in answer did not match this browser tab. Sign in again.');
    }
    const error = params.get('error');
    if (error === 'login_required' || error === 'interaction_required') return false;
    if (error) throw new Error('The sign-in service refused the sign-in. Try again.');
    const tokens = await this.requestTokens({
      grant_type: 'authorization_code',
      code: params.get('code') ?? '',
      redirect_uri: this.redirectUri(),
      code_verifier: pending.verifier,
    });
    await this.checkIdToken(tokens.id_token, pending.nonce);
    this.keep(tokens);
    return true;
  }

  /** The ID token comes straight from the token endpoint over TLS, so its claims are checked, not its signature. */
  private async checkIdToken(idToken: string | undefined, nonce: string): Promise<void> {
    const claims = idToken ? readClaims(idToken) : {};
    const { issuer } = await this.discover();
    const audience = [claims.aud].flat();
    if (claims.iss !== issuer || !audience.includes(this.settings.clientId) || claims.nonce !== nonce) {
      throw new Error('The sign-in answer could not be verified. Sign in again.');
    }
  }

  private keep(response: TokenResponse): void {
    const claims = readClaims(response.access_token);
    const roles = rolesFrom(claims);
    if (roles.length === 0 || typeof claims.sub !== 'string') {
      throw new Error('Your account has no CrewOps role yet. Ask your administrator.');
    }
    const lifetime = (response.expires_in ?? DEFAULT_LIFETIME_SECONDS) * 1000;
    const renewIn = lifetime - Math.min(LONGEST_MARGIN_MS, lifetime / 2);
    this.tokens = {
      access: response.access_token,
      refresh: response.refresh_token ?? this.tokens?.refresh,
      id: response.id_token ?? this.tokens?.id,
      expiresAt: Date.now() + renewIn,
    };
    this.identity = {
      userId: text(claims.preferred_username) ?? claims.sub,
      name: text(claims.name) ?? text(claims.preferred_username) ?? claims.sub,
      roles,
    };
    sessionStorage.setItem(RETURNING_KEY, 'yes');
    clearTimeout(this.renewTimer);
    // A failed early renewal is not fatal: the next call to the API tries again.
    this.renewTimer = setTimeout(() => void this.renew().catch(() => undefined), renewIn);
  }

  private renew(): Promise<void> {
    this.renewal ??= this.requestRenewal().finally(() => { this.renewal = undefined; });
    return this.renewal;
  }

  private async requestRenewal(): Promise<void> {
    const refresh = this.tokens?.refresh;
    if (!refresh) return this.end('Your sign-in has ended. Sign in again to go on.');
    try {
      this.keep(await this.requestTokens({ grant_type: 'refresh_token', refresh_token: refresh }));
    } catch (error) {
      if (error instanceof NetworkError) throw error;
      this.end('Your sign-in has ended. Sign in again to go on.');
    }
  }

  private async requestTokens(fields: Record<string, string>): Promise<TokenResponse> {
    const { token_endpoint } = await this.discover();
    const response = await this.fetchJson(token_endpoint, {
      method: 'POST', body: new URLSearchParams({ ...fields, client_id: this.settings.clientId }),
    });
    return response as TokenResponse;
  }

  private discover(): Promise<Discovery> {
    this.discovery ??= this.loadDiscovery().catch((error: unknown) => {
      this.discovery = undefined;
      throw error;
    });
    return this.discovery;
  }

  private async loadDiscovery(): Promise<Discovery> {
    const { authority } = this.settings;
    const found = (await this.fetchJson(`${authority}/.well-known/openid-configuration`)) as Discovery;
    if (found.issuer.replace(/\/+$/, '') !== authority) {
      throw new Error('The sign-in service gave a different name than expected.');
    }
    return found;
  }

  private async fetchJson(url: string, init?: RequestInit): Promise<unknown> {
    let response: Response;
    try {
      response = await fetch(url, init);
    } catch {
      throw new NetworkError();
    }
    if (response.status >= 500) throw new NetworkError();
    if (!response.ok) throw new Error('The sign-in service refused the request. Sign in again.');
    return response.json();
  }

  private redirectUri(): string {
    return `${window.location.origin}/`;
  }

  private end(message: string): void {
    if (!this.tokens) return;
    this.forget();
    this.onEnded(message);
  }

  private forget(): void {
    clearTimeout(this.renewTimer);
    this.tokens = null;
    this.identity = null;
    sessionStorage.removeItem(RETURNING_KEY);
  }
}
