// Author: Animesh Kumar Dubey
// The whole story in the browser against the real local stack, with the demo users. Only the signals that
// call for a review are sent through the API, because a fake camera has no second person in it.
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { apiAs, MOCK_URL, noSidewaysScroll, openAs, picture, watchProblems, watchThirdParties } from './helpers';

const title = process.env.EXAM_TITLE || `Reliable web services ${Date.now()}`;
const typed = 'The clock of a computer at home can be wrong, or be changed. The server has one clock for everyone.';
const WINDOW_SECONDS = 15;
/** The server refuses more measured time than has passed, so more windows mean a longer test. */
const WINDOWS = Number(process.env.SIGNAL_WINDOWS ?? 8);

const student2: { examId: string; attemptId: string } = { examId: '', attemptId: '' };
let problems: string[] = [];
let thirdParties: string[] = [];

test.describe.configure({ mode: 'serial' });
test.skip(Boolean(MOCK_URL) || process.env.AUTH_MODE === 'oidc', 'needs the real stack in local mode');

test.beforeEach(({ page, baseURL }) => {
  problems = watchProblems(page);
  thirdParties = watchThirdParties(page, [baseURL as string]);
});
test.afterEach(() => {
  expect(problems).toEqual([]);
  expect(thirdParties).toEqual([]);
});

const card = (page: Page) => page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: title }) });
const panelRow = (page: Page, signal: string) =>
  page.getByRole('region', { name: 'What is measured now' }).getByRole('listitem').filter({ hasText: signal });

/** A fresh browser with nothing in its storage finds the result, as on another computer. */
async function openResult(page: Page, person: string) {
  await openAs(page, person);
  const results = page.getByRole('region', { name: 'Results and reviews' });
  await results.getByRole('link', { name: `${title}, attempt 1` }).click();
  await expect(page.getByRole('heading', { name: 'Result', exact: true })).toBeVisible();
}

async function openCase(page: Page, person: string, status: string) {
  await openAs(page, person);
  await page.getByLabel('Show').selectOption({ label: status });
  await page.getByRole('link', { name: `Attempt ${student2.attemptId}` }).click();
  await expect(page.getByRole('heading', { name: 'Timeline' })).toBeVisible();
}

/** Student 2 agrees to everything and answers. The measurements follow in `sendWindows`. */
async function startStudent2(request: APIRequestContext) {
  const { call } = apiAs(request, 'student-2', 'student');
  const attempt = await call('POST', `/v1/exams/${student2.examId}/attempts`, undefined, { 'Idempotency-Key': crypto.randomUUID() });
  student2.attemptId = attempt.attempt_id;
  const { version } = await call('GET', '/v1/proctoring/notice');
  await call('PUT', `/v1/attempts/${attempt.attempt_id}/proctor/consent`,
    { notice_version: version, camera: true, microphone: true, keystrokes: true });
  const answers = ['A sequence number that has to go up', 'So that one clock counts for all students.', 'Doing the same thing twice'];
  for (const [index, answer] of answers.entries()) {
    await call('PUT', `/v1/attempts/${attempt.attempt_id}/answers`, { question_id: `q-${index + 1}`, answer, sequence: index + 1 });
  }
}

/** Mostly quiet, with a few windows in which a second face and a voice were noticed. */
async function sendWindows(request: APIRequestContext) {
  const { call } = apiAs(request, 'student-2', 'student');
  const { consented_at } = await call('GET', `/v1/attempts/${student2.attemptId}/proctor`);
  const began = Date.parse(consented_at);
  const enoughTime = began + (WINDOWS * WINDOW_SECONDS - 55) * 1000;
  test.setTimeout(90_000 + Math.max(0, enoughTime - Date.now()));
  await new Promise((resolve) => { setTimeout(resolve, enoughTime - Date.now()); });
  for (let index = 0; index < WINDOWS; index += 1) {
    const company = index >= 3 && index <= 6;
    await call('POST', `/v1/attempts/${student2.attemptId}/proctor/windows`, {
      sequence: index + 1, started_at: new Date(began + index * WINDOW_SECONDS * 1000).toISOString(), duration_seconds: WINDOW_SECONDS,
      focus_loss_count: index === 1 ? 1 : 0, focus_away_seconds: index === 1 ? 4 : 0, fullscreen_exit_count: 0, paste_count: 0,
      network_drop_count: 0, camera_seconds: WINDOW_SECONDS, face_missing_seconds: 0, multiple_faces_seconds: company ? 11 : 0,
      gaze_away_seconds: company ? 7 : 1, low_light_seconds: index % 6 === 5 ? 6 : 0, microphone_seconds: WINDOW_SECONDS,
      voice_seconds: company ? 12 : 0, typing_seconds: index % 3 === 0 ? 0 : 7, typing_rhythm_shift: index % 3 === 0 ? 0 : 0.4,
    });
  }
}

test('an instructor writes and publishes an exam', async ({ page, request }) => {
  await openAs(page, 'Instructor 1');
  await page.getByRole('button', { name: 'New exam' }).click();
  await page.getByRole('button', { name: 'Save draft' }).click();
  await expect(page.getByLabel('Title')).toBeFocused();

  await page.getByLabel('Title').fill(title);
  await page.getByLabel('Description').fill('Three questions on saving data safely. Closed book.');
  const first = page.getByRole('region', { name: 'Question 1: multiple choice' });
  await first.getByLabel('Question', { exact: true }).fill('What stops a delayed save from replacing a newer answer?');
  await first.getByLabel('Option 1', { exact: true }).fill('A longer timeout');
  await first.getByLabel('Option 2', { exact: true }).fill('A sequence number that has to go up');
  await first.getByLabel('Option 2 is correct').check();
  await first.getByLabel('Points').fill('2');
  await page.getByRole('button', { name: 'Add short text question' }).click();
  const second = page.getByRole('region', { name: 'Question 2: short text' });
  await second.getByLabel('Question', { exact: true }).fill('Why does the server keep the exam time, and not the browser?');
  await second.getByLabel('Points').fill('4');
  await page.getByRole('button', { name: 'Add multiple choice question' }).click();
  const third = page.getByRole('region', { name: 'Question 3: multiple choice' });
  await third.getByLabel('Question', { exact: true }).fill('What does an idempotency key protect against?');
  await third.getByLabel('Option 1', { exact: true }).fill('Doing the same thing twice');
  await third.getByLabel('Option 2', { exact: true }).fill('A weak password');
  await third.getByLabel('Option 1 is correct').check();
  await picture(page, 'instructor-editor');
  await page.getByRole('button', { name: 'Save draft' }).click();

  await card(page).getByRole('button', { name: 'Publish' }).click();
  await expect(card(page).getByText('Published')).toBeVisible();
  await picture(page, 'instructor-exams');

  const exams = await apiAs(request, 'student-2', 'student').call('GET', '/v1/exams') as { exam_id: string; title: string }[];
  student2.examId = exams.find((exam) => exam.title === title)?.exam_id ?? '';
  await startStudent2(request);
});

test('a student chooses what is measured, writes, refreshes and submits', async ({ page }) => {
  await openAs(page, 'Student 1');
  await picture(page, 'student-exams');
  await card(page).getByRole('button', { name: 'Get ready' }).click();
  for (const name of ['Camera', 'Microphone', 'Typing rhythm']) {
    await expect(page.getByRole('checkbox', { name: new RegExp(`^${name}`) })).not.toBeChecked();
    await page.getByRole('checkbox', { name: new RegExp(`^${name}`) }).check();
  }
  await picture(page, 'student-consent', page.getByRole('group', { name: 'What may be measured' }));
  await page.getByRole('button', { name: 'Start exam with my choices' }).click();

  await page.getByRole('radio', { name: 'A sequence number that has to go up' }).check();
  await page.getByLabel('Your answer').pressSequentially(typed.slice(0, 40));
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  await page.getByLabel('Your answer').pressSequentially(typed.slice(40));
  await page.reload();

  await expect(page.getByLabel('Your answer')).toHaveValue(typed);
  await expect(page.getByRole('radio', { name: 'A sequence number that has to go up' })).toBeChecked();
  await expect(panelRow(page, 'Camera')).toContainText('On', { timeout: 30_000 });
  await expect(panelRow(page, 'Microphone')).toContainText('On');
  if (process.env.FAKE_CAMERA) await expect(panelRow(page, 'Camera')).toContainText('One face in view.', { timeout: 40_000 });
  await page.getByRole('radio', { name: 'Doing the same thing twice' }).check();
  await expect(page.getByText(/^Saved at/)).toBeVisible();
  await picture(page, 'student-room');
  const sent = page.waitForResponse((response) => response.url().endsWith('/proctor/windows'), { timeout: 20_000 });
  expect((await sent).status()).toBe(202);

  await page.getByRole('button', { name: 'Stop measuring me' }).click();
  await expect(panelRow(page, 'Camera')).toContainText('You stopped this.');
  await page.getByRole('button', { name: 'Submit exam' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Submit now' }).click();
  await expect(page.getByText('still has to mark')).toBeVisible();
});

test('the instructor marks it and the student sees the total', async ({ page }) => {
  await openAs(page, 'Instructor 1');
  await card(page).getByRole('button', { name: 'Mark answers' }).click();
  await expect(page.getByText(typed)).toBeVisible();
  await page.getByLabel(/^Points/).fill('3');
  await page.getByLabel('Comment for the student').fill('Right. Add what happens when the connection drops.');
  await page.getByRole('button', { name: 'Save mark' }).click();
  await expect(page.getByText('Marked', { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Change mark' })).toBeVisible();
  await expect(page.getByLabel(/^Points/)).toHaveValue('3');
  await picture(page, 'instructor-marking');

  await openAs(page, 'Student 1');
  await expect(card(page).getByText('No attempts left')).toBeVisible();
  await picture(page, 'student-home');
  await openResult(page, 'Student 1');
  await expect(page.getByText('6 of 7 points')).toBeVisible();
  await expect(page.getByText('Right. Add what happens when the connection drops.')).toBeVisible();
  await picture(page, 'student-result');
});

test('signals open a case and a reviewer decides it', async ({ page, request }) => {
  await sendWindows(request);
  await openAs(page, 'Reviewer 1');
  const link = page.getByRole('link', { name: `Attempt ${student2.attemptId}` });
  await expect(async () => {
    await page.getByRole('button', { name: 'Refresh' }).click();
    await expect(link).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 40_000 });
  await apiAs(request, 'student-2', 'student').call('POST', `/v1/attempts/${student2.attemptId}/submit`);
  await picture(page, 'reviewer-queue');

  await link.click();
  await expect(page.getByText(/at or above the review line/)).toBeVisible();
  await expect(page.getByText(/^More than one face was seen/)).toBeVisible();
  await expect(page.getByText(`Show all ${WINDOWS} windows as a table`)).toBeVisible();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByText(/Exam conduct, Other people in the room/)).toBeVisible();
  await page.getByRole('slider', { name: 'Moment' }).fill('4');
  await picture(page, 'reviewer-case');
  await picture(page, 'reviewer-timeline', page.getByRole('region', { name: 'Timeline' }));

  await page.getByRole('radio', { name: /Needs a follow-up/ }).check();
  await page.getByLabel('Reason for this case').fill('A second person was in view and a voice was heard for about a minute. Please tell us who it was.');
  await page.getByRole('button', { name: 'Record decision' }).click();
  await expect(page.getByRole('heading', { name: 'First decision: Needs a follow-up' })).toBeVisible();
});

test('the student appeals, and only a second reviewer can settle it', async ({ page }) => {
  await openResult(page, 'Student 2');
  await expect(page.getByText(/Please tell us who it was/)).toBeVisible();
  await expect(page.getByText('reviewer-1')).toHaveCount(0);
  await page.getByLabel('Your side of it').fill('My sister came in to get her charger and asked me where it was. We did not talk about the exam.');
  await picture(page, 'student-appeal', page.getByRole('region', { name: 'Review' }));
  await page.getByRole('button', { name: 'Send appeal' }).click();
  await expect(page.getByText('A second reviewer, not the first one, will decide.')).toBeVisible();

  await openCase(page, 'Reviewer 1', 'Appealed');
  await expect(page.getByText('a different reviewer has to decide this appeal')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Record appeal decision' })).toHaveCount(0);

  await openCase(page, 'Reviewer 2', 'Appealed');
  await page.getByRole('radio', { name: 'Take the first decision back' }).check();
  await page.getByLabel('Reason for the appeal decision').fill('A short visit by a family member is not a violation.');
  await picture(page, 'reviewer-appeal', page.getByRole('region', { name: 'First decision' }));
  await page.getByRole('button', { name: 'Record appeal decision' }).click();
  await expect(page.getByText('A short visit by a family member is not a violation.')).toBeVisible();

  await openResult(page, 'Student 2');
  await expect(page.getByText('A second reviewer took the decision back.')).toBeVisible();
  await picture(page, 'student-review', page.getByRole('region', { name: 'Review' }));
});

test('a reviewer opens a case by hand when no signal asked for one', async ({ page, request }) => {
  const [own] = await apiAs(request, 'student-1', 'student').call('GET', '/v1/attempts') as { attempt_id: string }[];
  await openAs(page, 'Reviewer 1');
  await page.getByLabel('Attempt ID').fill(own?.attempt_id ?? '');
  await page.getByRole('button', { name: 'Open case' }).click();
  await expect(page.getByText('Opened by a person')).toBeVisible();
  await expect(page.getByText(/Not measured: Camera, Microphone, Typing rhythm/)).toBeVisible();
  await page.getByRole('radio', { name: /No action/ }).check();
  await page.getByLabel('Reason for this case').fill('Nothing here needs more attention.');
  await page.getByRole('button', { name: 'Record decision' }).click();
  await expect(page.getByRole('heading', { name: 'First decision: No action' })).toBeVisible();
});

test('two students get different papers from one question bank', async ({ page, request }) => {
  const bank = `Networks ${Date.now()}`;
  const drawn = `Drawn from ${bank}`;
  const teacher = apiAs(request, 'instructor-1', 'instructor');
  await openAs(page, 'Instructor 1');
  await page.getByRole('button', { name: 'Question banks' }).click();
  await page.getByRole('button', { name: 'New question bank' }).click();
  await page.getByLabel('Name').fill(bank);
  const first = page.getByRole('region', { name: 'Question 1: multiple choice' });
  await first.getByLabel('Question', { exact: true }).fill('Which layer finds the way between networks?');
  await first.getByLabel('Option 1', { exact: true }).fill('Network');
  await first.getByLabel('Option 2', { exact: true }).fill('Transport');
  await first.getByLabel('Option 1 is correct').check();
  await page.getByRole('button', { name: 'Save question bank' }).click();
  await expect(page.getByRole('heading', { name: bank })).toBeVisible();
  await picture(page, 'instructor-banks');

  // Typing twenty questions is no test of anything, so the rest comes through the API.
  const banks = await teacher.call('GET', '/v1/question-banks') as { bank_id: string; name: string }[];
  const saved = await teacher.call('GET', `/v1/question-banks/${banks.find(({ name }) => name === bank)?.bank_id}`);
  const [example] = saved.questions;
  const questions = Array.from({ length: 20 }, (_, index) => ({ ...example, id: `q-${index + 1}`, prompt: `Question number ${index + 1}` }));
  await teacher.call('PUT', `/v1/question-banks/${saved.bank_id}`, { version: saved.version, name: bank, description: '', questions });

  await page.goto('/#/new');
  await page.getByLabel('Title').fill(drawn);
  await page.getByRole('button', { name: 'Draw from a question bank' }).click();
  await page.getByLabel('Question bank', { exact: true }).selectOption({ label: `${bank} (20 questions)` });
  await page.getByLabel('Questions per student').fill('6');
  await page.getByRole('button', { name: /^Remove question 1/ }).click();
  await picture(page, 'instructor-draws', page.getByRole('region', { name: 'From question banks' }));
  await page.getByRole('button', { name: 'Save draft' }).click();
  const exam = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: drawn }) });
  await exam.getByRole('button', { name: 'Publish' }).click();
  await expect(exam.getByText('Published')).toBeVisible();

  const exams = await teacher.call('GET', '/v1/exams') as { exam_id: string; title: string }[];
  const examId = exams.find((item) => item.title === drawn)?.exam_id;
  const papers: string[] = [];
  for (const student of ['student-1', 'student-2']) {
    const attempt = await apiAs(request, student, 'student')
      .call('POST', `/v1/exams/${examId}/attempts`, undefined, { 'Idempotency-Key': crypto.randomUUID() });
    expect(attempt.questions).toHaveLength(6);
    papers.push(attempt.question_ids.join());
  }
  expect(papers[0]).not.toBe(papers[1]); // Six of twenty: the same paper twice is a chance of 1 in 38,760.
});

test('nothing scrolls sideways at 360 px', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  for (const person of ['Student 1', 'Instructor 1', 'Reviewer 1']) {
    await openAs(page, person);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await noSidewaysScroll(page);
  }
});
