// Author: Animesh Kumar Dubey
// Tokens from Keycloak with the crewops-e2e client (password grant, development realm only).
//
// Keycloak's brute-force protection refuses a user's password sign-ins that arrive at the same moment (it locks
// the user for a second and answers 401), and every virtual user signing in at the start of a scenario is exactly
// that. So setup() signs each test user in once and hands the tokens to every virtual user (sessionsFor/adopt).
// When those tokens near their end, each virtual user signs in on its own, at a time spread by its number so the
// sign-ins do not coincide, and from then on renews with its own refresh token (the realm rotates refresh tokens,
// so a refresh token is never shared between virtual users). A refused sign-in is tried again a few times after a
// short pause.
import http from 'k6/http';
import encoding from 'k6/encoding';
import exec from 'k6/execution';
import { sleep } from 'k6';

const KEYCLOAK = __ENV.KEYCLOAK_URL || 'http://localhost:8180';
const REALM = __ENV.KEYCLOAK_REALM || 'crewops';
const CLIENT = __ENV.KEYCLOAK_CLIENT || 'crewops-e2e';
const PASSWORD = __ENV.CREWOPS_DEV_PASSWORD || 'dev-only-password';
const TOKEN_URL = `${KEYCLOAK}/realms/${REALM}/protocol/openid-connect/token`;
const ATTEMPTS = 4;

const cache = {};

function expiresAt(token) {
  try {
    const payload = token.split('.')[1];
    return JSON.parse(encoding.b64decode(payload, 'rawurl', 's')).exp * 1000;
  } catch (e) {
    return Date.now() + 240 * 1000;
  }
}

function vuNumber() {
  try {
    return exec.vu.idInTest || 0;
  } catch (e) {
    return 0; // setup() and teardown() run outside any virtual user
  }
}

function remember(user, body) {
  const token = body.access_token;
  cache[user] = { token, refresh: body.refresh_token, until: expiresAt(token) - 60 * 1000 };
  return token;
}

export function signIn(user) {
  let res;
  for (let attempt = 1; attempt <= ATTEMPTS; attempt++) {
    res = http.post(
      TOKEN_URL,
      { grant_type: 'password', client_id: CLIENT, username: user, password: PASSWORD },
      { tags: { name: 'keycloak token' } },
    );
    if (res.status === 200) return remember(user, res.json());
    if (attempt < ATTEMPTS) sleep(0.5 + Math.random() * attempt);
  }
  throw new Error(`Keycloak refused ${user}: ${res.status} ${res.body}`);
}

function renew(user, refreshToken) {
  const res = http.post(
    TOKEN_URL,
    { grant_type: 'refresh_token', client_id: CLIENT, refresh_token: refreshToken },
    { tags: { name: 'keycloak refresh' } },
  );
  return res.status === 200 ? remember(user, res.json()) : signIn(user);
}

// Tokens for each user, signed in one after another (call it from setup() and return the result in its data).
export function sessionsFor(users) {
  const sessions = {};
  for (const user of users) {
    token(user);
    sessions[user] = { token: cache[user].token, until: cache[user].until };
  }
  return sessions;
}

// Takes the tokens from setup() for any user this virtual user has none for yet. It never gets their refresh
// token, and it signs in for itself up to 50 s before the shared tokens' end, spread by its number.
export function adopt(sessions) {
  for (const [user, session] of Object.entries(sessions || {})) {
    if (!cache[user]) {
      cache[user] = { token: session.token, refresh: null, until: session.until - (vuNumber() % 100) * 500 };
    }
  }
}

export function token(user) {
  const entry = cache[user];
  if (entry && entry.until > Date.now()) return entry.token;
  return entry && entry.refresh ? renew(user, entry.refresh) : signIn(user);
}
