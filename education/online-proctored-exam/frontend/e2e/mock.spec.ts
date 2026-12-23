// Author: Animesh Kumar Dubey
// Failure paths and a look at every page. These need the mock API, because they break things on purpose.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { expect, test, type Page } from '@playwright/test';
import type { AxeResults } from 'axe-core';
import { mock, MOCK_URL, noSidewaysScroll, openAs, watchProblems, watchThirdParties } from './helpers';

test.skip(!MOCK_URL || process.env.AUTH_MODE === 'oidc', 'needs MOCK_URL and local mode');
test.beforeEach(async ({ request }) => { await mock(request, 'reset'); });

const axeSource = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'), 'utf8');
const PICTURES = 'e2e/artifacts/screenshots';
const WINDOW_KEYS = [
  'sequence', 'started_at', 'duration_seconds', 'focus_loss_count', 'focus_away_seconds', 'fullscreen_exit_count',
  'paste_count', 'network_drop_count', 'camera_seconds', 'face_missing_seconds', 'multiple_faces_seconds',
  'gaze_away_seconds', 'low_light_seconds', 'microphone_seconds', 'voice_seconds', 'typing_seconds', 'typing_rhythm_shift',
].sort();

async function startPractice(page: Page) {
  await openAs(page, 'Student 1');
  await page.getByRole('listitem').filter({ hasText: 'Practice' }).getByRole('button', { name: 'Get ready' }).click();
  await page.getByRole('button', { name: 'Start exam' }).click();
  await expect(page.getByRole('timer')).toBeVisible();
}

async function startProctored(page: Page, choices: string[]) {
  await openAs(page, 'Student 1');
  await page.getByRole('listitem').filter({ hasText: 'Foundations' }).getByRole('button', { name: 'Get ready' }).click();
  for (const name of choices) await page.getByRole('checkbox', { name: new RegExp(`^${name}`) }).check();
  await page.getByRole('button', { name: 'Start exam with my choices' }).click();
  await expect(page.getByRole('timer')).toBeVisible();
}

const panelRow = (page: Page, signal: string) =>
  page.getByRole('region', { name: 'What is measured now' }).getByRole('listitem').filter({ hasText: signal });

async function look(page: Page, name: string) {
  const audit = await page.evaluate(`${axeSource}; axe.run(document, { resultTypes: ['violations'] })`) as AxeResults;
  expect(audit.violations.map(({ id, nodes }) => `${id}: ${nodes.map(({ html }) => html).join(' | ')}`)).toEqual([]);
  for (const [label, width] of [['desktop', 1280], ['360px', 360]] as const) {
    await page.setViewportSize({ width, height: 900 });
    await noSidewaysScroll(page);
    await page.screenshot({ path: `${PICTURES}/${name}-${label}.png`, fullPage: true });
  }
  await page.setViewportSize({ width: 1280, height: 900 });
}

test('text typed offline is saved when the connection returns', async ({ page, context, request }) => {
  await startPractice(page);
  await page.getByLabel('Your answer').fill('Before');
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  await context.setOffline(true);
  await page.getByLabel('Your answer').fill('Written on a train');
  await expect(page.getByText('Offline, will retry')).toBeVisible();

  await page.getByRole('button', { name: 'Submit exam' }).click();
  await page.getByRole('button', { name: 'Submit now' }).click();
  await expect(page.getByRole('alert')).toContainText('nothing was submitted');
  await page.keyboard.press('Escape');

  await context.setOffline(false);
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  const { attempts } = await mock(request, 'state');
  expect(attempts[0].answers['q-2']).toBe('Written on a train');
  expect(attempts[0].status).toBe('in_progress');
});

test('a stale sequence is caught up without losing text', async ({ page, request }) => {
  await startPractice(page);
  const { attempts: [attempt] } = await mock(request, 'state');
  await mock(request, 'bump', { attempt_id: attempt.attempt_id, sequence: 40 });
  await page.getByLabel('Your answer').fill('Still here');
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  const { attempts } = await mock(request, 'state');
  expect(attempts[0].answers['q-2']).toBe('Still here');
  expect(attempts[0].sequence).toBeGreaterThan(40);
});

test('submitting sends text typed a moment before', async ({ page, request }) => {
  await startPractice(page);
  await page.getByRole('button', { name: 'Submit exam' }).click();
  const dialog = page.getByRole('dialog', { name: 'Submit your exam?' });
  await expect(dialog.getByRole('listitem')).toHaveCount(2);
  for (let press = 0; press < 5; press += 1) {
    await page.keyboard.press('Tab');
    expect(await dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Submit exam' })).toBeFocused();

  await page.getByLabel('Your answer').fill('Last words');
  await page.getByRole('button', { name: 'Submit exam' }).click();
  await page.getByRole('button', { name: 'Submit now' }).click();
  // The words are on the page before the submit as well, so what the server has is what counts.
  await expect.poll(async () => (await mock(request, 'state')).attempts[0].submit_reason).toBe('student');
  await expect(page.getByText('Last words')).toBeVisible();
  const { attempts } = await mock(request, 'state');
  expect(attempts[0].answers['q-2']).toBe('Last words');
});

test('at zero the attempt is saved and submitted without a click', async ({ page, request }) => {
  await mock(request, 'set', { durationSeconds: 6 });
  await startPractice(page);
  await page.getByLabel('Your answer').pressSequentially('typed until close to the end', { delay: 80 });
  await expect(page.getByRole('heading', { name: 'Result' })).toBeVisible({ timeout: 15_000 });
  const { attempts } = await mock(request, 'state');
  expect(attempts[0].status).toBe('submitted');
  expect(attempts[0].answers['q-2']).toBe('typed until close to the end');
});

test('the face model runs on the device and only numbers leave it', async ({ page, baseURL, request }) => {
  const others = watchThirdParties(page, [baseURL as string]);
  const problems = watchProblems(page);
  await startProctored(page, ['Camera', 'Microphone', 'Typing rhythm']);
  await expect(panelRow(page, 'Camera')).toContainText('On', { timeout: 30_000 });
  await expect(panelRow(page, 'Microphone')).toContainText('On');
  if (process.env.FAKE_CAMERA) {
    await expect(panelRow(page, 'Camera')).toContainText('Learning your normal position');
    await expect(panelRow(page, 'Camera')).toContainText('One face in view.', { timeout: 40_000 });
  } else {
    await expect(panelRow(page, 'Camera')).toContainText('No face in view.');
  }
  await page.getByLabel('Your answer').first().pressSequentially('A few words, typed', { delay: 60 });
  await page.waitForTimeout(16_000);
  const state = await mock(request, 'state');
  const windows = Object.values(state.windows as Record<string, Record<string, number>[]>)[0] ?? [];
  console.log('last window', JSON.stringify(windows.at(-1)));
  expect(windows.length).toBeGreaterThan(0);
  for (const measured of windows) expect(Object.keys(measured).sort()).toEqual(WINDOW_KEYS);
  expect(windows.at(-1)?.camera_seconds).toBeGreaterThan(10);
  expect(windows.at(-1)?.microphone_seconds).toBeGreaterThan(10);
  expect(windows.at(-1)?.face_missing_seconds).toBe(process.env.FAKE_CAMERA ? 0 : windows.at(-1)?.camera_seconds);
  expect(others).toEqual([]);
  expect(problems).toEqual([]);
});

test('pasting and leaving full screen are counted, declining everything is fine', async ({ page, request }) => {
  await openAs(page, 'Student 2');
  await page.getByRole('listitem').filter({ hasText: 'Foundations' }).getByRole('button', { name: 'Get ready' }).click();
  await page.getByRole('button', { name: /Start exam without/ }).click();
  await expect(panelRow(page, 'Camera')).toContainText('You said no to this.');
  await page.getByRole('button', { name: /full screen/ }).click();
  await page.waitForFunction(() => Boolean(document.fullscreenElement));
  await page.evaluate(() => document.exitFullscreen());
  await page.getByLabel('Your answer').first().fill('copy me');
  await page.keyboard.press('Control+A');
  await page.keyboard.press('Control+C');
  await page.keyboard.press('Control+V');
  await page.waitForTimeout(1_000); // A window shorter than a second is not sent.
  await page.getByRole('button', { name: 'Submit exam' }).click();
  await page.getByRole('button', { name: 'Submit now' }).click();
  await expect(page.getByRole('heading', { name: 'Result' })).toBeVisible();
  const state = await mock(request, 'state');
  const [measured] = Object.values(state.windows as Record<string, Record<string, number>[]>)[0] ?? [];
  expect(measured).toMatchObject({ paste_count: 1, fullscreen_exit_count: 1, camera_seconds: 0, microphone_seconds: 0, typing_seconds: 0 });
});

test('pictures and an accessibility audit of every page', async ({ page }) => {
  test.setTimeout(180_000);
  await openAs(page, 'Student 1');
  await expect(page.getByRole('heading', { name: 'Practice' })).toBeVisible();
  await look(page, 'student-exams');
  await page.getByRole('button', { name: 'Get ready' }).first().click();
  await page.getByRole('checkbox', { name: /^Camera/ }).check();
  await page.getByRole('button', { name: 'Check my camera' }).click();
  await page.waitForTimeout(500);
  await look(page, 'student-consent');
  await page.getByRole('button', { name: 'Start exam with my choices' }).click();
  await page.getByRole('radio', { name: 'An ordered sequence number' }).check();
  await expect(panelRow(page, 'Camera')).toContainText('On', { timeout: 30_000 });
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  await look(page, 'student-room');
  await page.getByRole('button', { name: 'Submit exam' }).click();
  await look(page, 'student-submit');
  await page.getByRole('button', { name: 'Submit now' }).click();
  await expect(page.getByRole('heading', { name: 'Result' })).toBeVisible();
  await look(page, 'student-result');

  await openAs(page, 'Instructor 1');
  await expect(page.getByRole('heading', { name: 'Practice' })).toBeVisible();
  await look(page, 'instructor-exams');
  await page.goto('/#/new/exam-secure');
  await expect(page.getByRole('heading', { name: 'Question 4: short text' })).toBeVisible();
  await look(page, 'instructor-editor');
  await page.goto('/#/new');
  await page.getByRole('button', { name: 'Save draft' }).click();
  await expect(page.getByLabel('Title')).toBeFocused();
  await look(page, 'instructor-editor-errors');
  await page.goto('/#/banks');
  await expect(page.getByRole('heading', { name: 'Computer networks' })).toBeVisible();
  await look(page, 'instructor-banks');
  await page.goto('/#/bank/bank-networks');
  await expect(page.getByRole('heading', { name: 'Question 3: multiple choice' })).toBeVisible();
  await look(page, 'instructor-bank-editor');
  await page.goto('/#/accommodations/exam-secure');
  await page.getByLabel('Student ID').fill('student-2');
  await page.getByRole('checkbox', { name: 'Camera' }).check();
  await page.getByRole('button', { name: 'Save accommodation' }).click();
  await expect(page.getByRole('rowheader', { name: 'student-2' })).toBeVisible();
  await look(page, 'instructor-accommodations');
  await page.goto('/#/marking/exam-secure');
  await expect(page.getByRole('heading', { name: 'student-1, attempt 1' })).toBeVisible();
  await look(page, 'instructor-marking');

  await openAs(page, 'Reviewer 2');
  await expect(page.getByRole('link', { name: 'Attempt att-1001' })).toBeVisible();
  await look(page, 'reviewer-queue');
  await page.getByRole('link', { name: 'Attempt att-1001' }).click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByText('A second person passing through')).toBeVisible();
  await page.getByRole('slider', { name: 'Moment' }).fill('24');
  await look(page, 'reviewer-case');
  await page.getByRole('radio', { name: /An exam rule was broken/ }).check();
  await page.getByLabel('Reason for this case').fill('Example reason');
  await page.getByRole('button', { name: 'Record decision' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await look(page, 'reviewer-confirm');
  await page.keyboard.press('Escape');
  await page.goto('/#/case/case-3');
  await expect(page.getByRole('heading', { name: "The student's appeal" })).toBeVisible();
  await look(page, 'reviewer-appeal');
});

test('an exam that has not opened yet can not be started', async ({ page, request }) => {
  const { exams } = await mock(request, 'state') as { exams: { exam_id: string }[] };
  const opens_at = new Date(Date.now() + 3_600_000).toISOString();
  await mock(request, 'set', { exams: exams.map((exam) => (exam.exam_id === 'exam-practice' ? { ...exam, opens_at } : exam)) });
  await openAs(page, 'Student 1');
  const card = page.getByRole('listitem').filter({ hasText: 'Practice' });
  await expect(card).toBeVisible();
  await expect(card.getByRole('button', { name: 'Get ready' })).toHaveCount(0);
});

test('works at 200 percent zoom', async ({ page }) => {
  // Zooming a 1280 px window to 200 percent leaves 640 CSS pixels.
  await page.setViewportSize({ width: 640, height: 450 });
  await startPractice(page);
  await noSidewaysScroll(page);
  await page.getByLabel('Your answer').fill('zoomed');
  await expect(page.getByText(/^Saved at/)).toBeVisible();
});
