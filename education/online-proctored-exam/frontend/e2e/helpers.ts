// Author: Animesh Kumar Dubey
import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test';

export const MOCK_URL = process.env.MOCK_URL;

export async function openAs(page: Page, person: string): Promise<void> {
  await page.goto('/');
  await page.getByLabel('Demo user').selectOption({ label: person });
}

/** Every address the page asked for that is not on `allowed` origins. */
export function watchThirdParties(page: Page, allowed: string[]): string[] {
  const others: string[] = [];
  page.on('request', (request) => {
    const { origin, protocol } = new URL(request.url());
    if (protocol.startsWith('http') && !allowed.includes(origin)) others.push(request.url());
  });
  return others;
}

/** Console errors and blocked resources, a broken content security policy included. */
export function watchProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on('pageerror', (error) => problems.push(error.message));
  page.on('console', (message) => {
    // 404 and 409 are ordinary answers of this API, and MediaPipe writes its start-up notes as errors.
    if (message.type() === 'error' && !/status of (404|409)|^INFO:/.test(message.text())) problems.push(message.text());
  });
  return problems;
}

export async function mock(request: APIRequestContext, action: string, data: object = {}) {
  const response = await request.post(`${MOCK_URL}/__mock/${action}`, { data });
  expect(response.ok()).toBe(true);
  return response.json();
}

export async function noSidewaysScroll(page: Page): Promise<void> {
  const [content, visible] = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
  expect(content).toBeLessThanOrEqual(visible as number);
}

/** Calls the API through the web server, as one of the demo users of local mode. */
export function apiAs(request: APIRequestContext, userId: string, role: string) {
  const identity = { 'X-Tenant-ID': 'demo-tenant', 'X-User-ID': userId, 'X-User-Role': role };
  return {
    async call(method: string, path: string, data?: object, headers: Record<string, string> = {}) {
      const response = await request.fetch(`/api${path}`, { method, data, headers: { ...identity, ...headers } });
      const text = await response.text();
      expect(response.ok(), `${method} ${path}: ${response.status()} ${text}`).toBe(true);
      return text ? JSON.parse(text) : undefined;
    },
  };
}

/** A picture at desktop width, from the top or from `start` on, and one of the whole page at 360 px. */
export async function picture(page: Page, name: string, start?: Locator): Promise<void> {
  const folder = 'e2e/artifacts/journey';
  if (start) await start.evaluate((element) => window.scrollTo(0, element.getBoundingClientRect().top + window.scrollY - 24));
  else await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: `${folder}/${name}-desktop.png` });
  await page.setViewportSize({ width: 360, height: 740 });
  await noSidewaysScroll(page);
  await page.screenshot({ path: `${folder}/${name}-360px.png`, fullPage: true });
  await page.setViewportSize({ width: 1280, height: 900 });
}
