// Author: Animesh Kumar Dubey
// The dashboard with the numbers of the story in journey.spec.ts, for the picture in the README.
import { expect, test } from '@playwright/test';

const grafana = process.env.GRAFANA_URL;
test.skip(!grafana, 'needs GRAFANA_URL');

test('the dashboard shows the exam that was just taken', async ({ page }) => {
  await page.goto(`${grafana}/login`);
  await page.getByPlaceholder('email or username').fill('admin');
  await page.getByPlaceholder('password').fill('local-development-only'); // docker-compose.yml
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).not.toHaveURL(/login/);
  await page.setViewportSize({ width: 1440, height: 1300 });
  await page.goto(`${grafana}/d/proctoring-and-model?kiosk&from=now-30m&to=now`);
  const panels = page.locator('section[data-testid^="data-testid Panel header"]');
  await expect(panels.first()).toBeVisible();
  await page.waitForLoadState('networkidle');
  await expect(page.getByText('No data')).toHaveCount(0);
  await page.screenshot({ path: 'e2e/artifacts/journey/grafana-desktop.png' });
});
