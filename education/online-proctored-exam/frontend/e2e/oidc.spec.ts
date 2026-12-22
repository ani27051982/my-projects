// Author: Animesh Kumar Dubey
// The real redirect flow against the mock sign-in service, which checks the PKCE verifier.
import { expect, test } from '@playwright/test';
import { mock, MOCK_URL, watchProblems } from './helpers';

test.skip(!MOCK_URL || process.env.AUTH_MODE !== 'oidc', 'needs MOCK_URL and the app in oidc mode');

test('signs in, renews, survives a refresh and signs out', async ({ page, request }) => {
  const problems = watchProblems(page);
  await mock(request, 'reset');
  await page.goto('/');
  await expect(page.getByLabel('Demo user')).toHaveCount(0);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Your exams' })).toBeVisible();
  expect(page.url()).not.toContain('code=');
  expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage, ...localStorage }))).not.toMatch(/eyJ/);

  await page.getByRole('listitem').filter({ hasText: 'Practice' }).getByRole('button', { name: 'Get ready' }).click();
  await page.getByRole('button', { name: 'Start exam' }).click();
  await page.getByLabel('Your answer').fill('kept');
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  await page.waitForTimeout(13_000); // Longer than the token's life.
  await page.getByLabel('Your answer').fill('kept after renewal');
  await expect(page.getByLabel('Your answer')).toHaveValue('kept after renewal');
  await expect.poll(async () => (await mock(request, 'state')).attempts[0].answers['q-2']).toBe('kept after renewal');

  await page.reload();
  await expect(page.getByLabel('Your answer')).toHaveValue('kept after renewal');
  const { calls } = await mock(request, 'state') as { calls: { headers: string[] }[] };
  expect(calls.every(({ headers }) => headers.includes('authorization') && !headers.some((name) => name.startsWith('x-user')))).toBe(true);

  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  expect(problems).toEqual([]);
});
