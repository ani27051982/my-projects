// Author: Animesh Kumar Dubey
// Tokens from Keycloak with the crewops-e2e client (password grant, development realm only). Each virtual user
// keeps its own tokens and asks again a minute before they expire, so long runs keep working.
import http from 'k6/http';
import encoding from 'k6/encoding';

const KEYCLOAK = __ENV.KEYCLOAK_URL || 'http://localhost:8180';
const REALM = __ENV.KEYCLOAK_REALM || 'crewops';
const CLIENT = __ENV.KEYCLOAK_CLIENT || 'crewops-e2e';
const PASSWORD = __ENV.CREWOPS_DEV_PASSWORD || 'dev-only-password';

const cache = {};

function expiresAt(token) {
  try {
    const payload = token.split('.')[1];
    return JSON.parse(encoding.b64decode(payload, 'rawurl', 's')).exp * 1000;
  } catch (e) {
    return Date.now() + 240 * 1000;
  }
}

export function signIn(user) {
  const res = http.post(
    `${KEYCLOAK}/realms/${REALM}/protocol/openid-connect/token`,
    { grant_type: 'password', client_id: CLIENT, username: user, password: PASSWORD },
    { tags: { name: 'keycloak token' } },
  );
  if (res.status !== 200) {
    throw new Error(`Keycloak refused ${user}: ${res.status} ${res.body}`);
  }
  const token = res.json('access_token');
  cache[user] = { token, until: expiresAt(token) - 60 * 1000 };
  return token;
}

export function token(user) {
  const entry = cache[user];
  return entry && entry.until > Date.now() ? entry.token : signIn(user);
}
