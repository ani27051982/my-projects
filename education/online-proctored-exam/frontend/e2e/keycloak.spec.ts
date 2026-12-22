// Author: Animesh Kumar Dubey
// Sign-in with a real Keycloak and the API's prod profile: the stack of docker-compose.auth.yml.
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { MOCK_URL, watchProblems } from './helpers';

// The same development-only default as in docker-compose.auth.yml.
const PASSWORD = process.env.EXAM_DEMO_PASSWORD || 'local-development-only';
const PEOPLE = [
  { user: 'student-1', name: 'Student One', heading: 'Your exams' },
  { user: 'student-2', name: 'Student Two', heading: 'Your exams' },
  { user: 'instructor-1', name: 'Instructor One', heading: 'Exams' },
  { user: 'reviewer-1', name: 'Reviewer One', heading: 'Review queue' },
  { user: 'reviewer-2', name: 'Reviewer Two', heading: 'Review queue' },
];
const demoExam = '/api/v1/exams/demo-exam';

interface Tokens { access_token: string; id_token: string }

test.skip(Boolean(MOCK_URL) || process.env.AUTH_MODE !== 'oidc', 'needs the stack of docker-compose.auth.yml');

async function signIn(page: Page, user: string): Promise<Tokens> {
  await page.goto('/');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByLabel('Username or email').fill(user);
  await page.getByRole('textbox', { name: 'Password' }).fill(PASSWORD);
  const answer = page.waitForResponse((response) => response.url().endsWith('/protocol/openid-connect/token'));
  await page.getByRole('button', { name: 'Sign In' }).click();
  return (await answer).json();
}

const claimsOf = (token: string) => JSON.parse(Buffer.from(token.split('.')[1] as string, 'base64url').toString());
const bearer = (token: string, more: Record<string, string> = {}) => ({ headers: { Authorization: `Bearer ${token}`, ...more } });
const statusOf = async (request: APIRequestContext, path: string, token?: string) =>
  (await request.get(path, token ? bearer(token) : {})).status();

for (const { user, name, heading } of PEOPLE) {
  test(`${user} signs in, gets the right workspace and signs out`, async ({ page }) => {
    const problems = watchProblems(page);
    const { access_token } = await signIn(page, user);
    await expect(page.getByRole('heading', { level: 1, name: heading, exact: true })).toBeVisible();
    await expect(page.getByText(name)).toBeVisible();
    await expect(page.getByLabel('Demo user')).toHaveCount(0);

    const claims = claimsOf(access_token);
    expect(claims).toMatchObject({ aud: 'exam-api', sub: user, tenant_id: 'demo-tenant', role: user.replace(/-\d$/, '') });
    expect(claims.exp - claims.iat).toBeLessThanOrEqual(300);
    expect(page.url()).not.toMatch(/code=|state=/);
    expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage, ...localStorage }))).not.toMatch(/eyJ/);

    await page.getByRole('button', { name: 'Sign out' }).click();
    await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('textbox', { name: 'Password' })).toBeVisible(); // Keycloak forgot the person too.
    expect(problems).toEqual([]);
  });
}

test('a student works on after a refresh and after the token was renewed', async ({ page }) => {
  test.setTimeout(150_000);
  const sent: Record<string, string>[] = [];
  page.on('request', (request) => { if (request.url().includes('/api/v1/')) sent.push(request.headers()); });
  await signIn(page, 'student-1');
  await page.getByRole('listitem').filter({ hasText: 'Foundations of secure systems' }).getByRole('button').click();
  const without = page.getByRole('button', { name: /^Start exam without/ });
  await expect(without.or(page.getByRole('timer'))).toBeVisible();
  if (await without.isVisible()) await without.click();
  await page.getByLabel('Your answer').fill(`Before the refresh ${Date.now()}`);
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  const text = await page.getByLabel('Your answer').inputValue();

  await page.reload(); // The token was only in memory, so this signs in again without a question.
  await expect(page.getByLabel('Your answer')).toHaveValue(text);
  const first = sent.at(-1)?.authorization;
  await page.waitForResponse((response) => response.url().endsWith('/token') && response.ok(), { timeout: 90_000 });
  await page.getByLabel('Your answer').fill(`${text}, and after the renewal`);
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  expect(sent.at(-1)?.authorization).not.toBe(first);
  expect(sent.every((headers) => headers.authorization?.startsWith('Bearer ') && !headers['x-user-id'] && !headers['x-user-role'])).toBe(true);
});

test('the API believes the signed token and nothing else', async ({ page, request }) => {
  const { access_token: token, id_token } = await signIn(page, 'student-2');

  expect(await statusOf(request, '/api/v1/exams')).toBe(401);
  expect((await request.get('/api/v1/exams', {
    headers: { 'X-Tenant-ID': 'demo-tenant', 'X-User-ID': 'instructor-1', 'X-User-Role': 'instructor' },
  })).status()).toBe(401);
  expect(await statusOf(request, '/api/v1/exams', token)).toBe(200);
  expect(await statusOf(request, `${demoExam}/attempts`, token)).toBe(403);
  expect(await statusOf(request, '/api/v1/reviews', token)).toBe(403);

  // Signed by the same Keycloak, but made for the web app and not for the API.
  expect(claimsOf(id_token).aud).toBe('exam-web');
  expect(await statusOf(request, '/api/v1/exams', id_token)).toBe(401);
  // The same token with another role written into it: the signature no longer fits.
  const [head, , signature] = token.split('.');
  const forged = Buffer.from(JSON.stringify({ ...claimsOf(token), role: 'admin' })).toString('base64url');
  expect(await statusOf(request, '/api/v1/exams', `${head}.${forged}.${signature}`)).toBe(401);

  const spoofed = bearer(token, { 'X-Tenant-ID': 'other', 'X-User-ID': 'student-1', 'X-User-Role': 'instructor' });
  expect((await request.get(`${demoExam}/attempts`, spoofed)).status()).toBe(403);
  const exam = await (await request.get(demoExam, spoofed)).text();
  expect(exam).toContain('Foundations of secure systems');
  expect(exam).not.toContain('correct_option');
  const started = await request.post(`${demoExam}/attempts`, bearer(token, {
    'X-Tenant-ID': 'other', 'X-User-ID': 'student-1', 'X-User-Role': 'instructor', 'Idempotency-Key': crypto.randomUUID(),
  }));
  expect(started.status()).toBe(201);
  expect((await started.json()).student_id).toBe('student-2');

  for (const path of ['/api/actuator/health', '/api/actuator/prometheus']) expect(await statusOf(request, path, token)).toBe(404);
  expect((await request.get('/actuator/health')).headers()['content-type']).toContain('text/html'); // The web app itself.
});
