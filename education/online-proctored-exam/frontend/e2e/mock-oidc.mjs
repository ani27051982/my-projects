// Author: Animesh Kumar Dubey
// A sign-in service that lets everyone in as one student. It checks the PKCE verifier like a real one. Tests only.
import { createHash, randomUUID } from 'node:crypto';
import { createServer } from 'node:http';

const TOKEN_SECONDS = 12;
const part = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');
const jwt = (claims) => `${part({ alg: 'none' })}.${part(claims)}.x`;

export function startMockOidc(port) {
  const issuer = `http://localhost:${port}/realms/exam`;
  const codes = new Map();
  let signedIn = false;

  function tokens(nonce) {
    const user = { sub: 'student-1', tenant_id: 'demo-tenant', role: 'student', name: 'Student 1' };
    return {
      access_token: jwt({ ...user, iss: issuer, aud: 'exam-api', jti: randomUUID() }),
      id_token: jwt({ iss: issuer, aud: 'exam-web', sub: user.sub, nonce }),
      refresh_token: randomUUID(), expires_in: TOKEN_SECONDS, token_type: 'Bearer',
    };
  }

  function authorize(query, response) {
    const back = new URL(query.get('redirect_uri'));
    back.searchParams.set('state', query.get('state'));
    if (query.get('prompt') === 'none' && !signedIn) {
      back.searchParams.set('error', 'login_required');
    } else {
      signedIn = true;
      const code = randomUUID();
      codes.set(code, { challenge: query.get('code_challenge'), nonce: query.get('nonce') });
      back.searchParams.set('code', code);
    }
    response.writeHead(302, { Location: back.toString() }).end();
  }

  async function token(request, response) {
    let text = '';
    for await (const chunk of request) text += chunk;
    const form = new URLSearchParams(text);
    const send = (status, body) => response.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body));
    if (form.get('grant_type') === 'refresh_token') return send(200, tokens());
    const issued = codes.get(form.get('code'));
    codes.delete(form.get('code'));
    const challenge = createHash('sha256').update(form.get('code_verifier') ?? '').digest('base64url');
    if (!issued || issued.challenge !== challenge) return send(400, { error: 'invalid_grant' });
    return send(200, tokens(issued.nonce));
  }

  createServer((request, response) => {
    const url = new URL(request.url, issuer);
    response.setHeader('Access-Control-Allow-Origin', '*');
    const path = url.pathname.replace('/realms/exam', '');
    if (path === '/.well-known/openid-configuration') {
      response.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({
        issuer, authorization_endpoint: `${issuer}/auth`, token_endpoint: `${issuer}/token`, end_session_endpoint: `${issuer}/logout`,
      }));
    } else if (path === '/auth') authorize(url.searchParams, response);
    else if (path === '/token') void token(request, response);
    else if (path === '/logout') {
      signedIn = false;
      response.writeHead(302, { Location: url.searchParams.get('post_logout_redirect_uri') }).end();
    } else response.writeHead(404).end();
  }).listen(port);
}
