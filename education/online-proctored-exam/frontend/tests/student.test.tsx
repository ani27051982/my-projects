// Author: Animesh Kumar Dubey
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { markPassed } from '../src/student/countdown';
import { StudentWorkspace } from '../src/student/StudentWorkspace';
import {
  Answer, attemptWith, exam, fakeServer, notice, offline, refuse, renderAs, sessionWith, summary, type Call,
} from './support';

const CURRENT = 'GET /v1/exams/e-1/attempts/current';
const ANSWERS = 'PUT /v1/attempts/a-1/answers';
const SUBMIT = 'POST /v1/attempts/a-1/submit';
const ATTEMPT = 'GET /v1/attempts/a-1';
const RESULT = 'GET /v1/attempts/a-1/result';
const REVIEW = 'GET /v1/attempts/a-1/review';

const waitingResult = {
  attempt_id: 'a-1', status: 'awaiting_marking', score: null, max_score: 4,
  questions: [
    { question_id: 'q-1', points: 1, max_points: 1, marked_by: 'auto', comment: null },
    { question_id: 'q-2', points: null, max_points: 3, marked_by: null, comment: null },
  ],
};

/** A server that keeps one attempt, like the real one. */
function examServer(initial = attemptWith(), extra: Record<string, unknown> = {}) {
  let attempt = initial;
  const update = (changes: object) => { attempt = { ...attempt, ...changes }; return attempt; };
  const server = fakeServer({
    'GET /v1/exams': [summary],
    'GET /v1/exams/e-1': exam,
    'GET /v1/attempts': () => (attempt.attempt_id === 'none' ? [] : [attempt]),
    [CURRENT]: () => (attempt.status === 'in_progress' ? attempt : undefined),
    [ATTEMPT]: () => attempt,
    [ANSWERS]: ({ body }: Call) => update({ sequence: body.sequence, answers: { ...attempt.answers, [body.question_id]: body.answer } }),
    [SUBMIT]: () => update({ status: 'submitted', submit_reason: 'student', submitted_at: '2026-12-22T10:05:00Z' }),
    [RESULT]: waitingResult,
    ...extra,
  });
  return { ...server, attempt: () => attempt, update };
}

const enterRoom = async () => {
  window.location.hash = '/room/e-1';
  const view = renderAs('student-1', <StudentWorkspace />);
  await screen.findByRole('timer');
  return view;
};
const answerBox = () => screen.getByRole('textbox', { name: 'Your answer' });

beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); });

describe('exam list and start', () => {
  it('starts an exam that is not proctored', async () => {
    const server = examServer(attemptWith({ attempt_id: 'none', status: 'submitted' }), {
      'POST /v1/exams/e-1/attempts': () => server.update({ attempt_id: 'a-1', status: 'in_progress' }),
    });
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByText('1 of 1 attempt left')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Results and reviews' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Get ready' }));
    expect(await screen.findByText('This exam is not proctored. Nothing is measured.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Start exam' }));
    expect(await screen.findByRole('timer')).toHaveTextContent('30:00');
    const [start] = server.sent('POST /v1/exams/e-1/attempts');
    expect(start?.headers['Idempotency-Key']?.length).toBeGreaterThanOrEqual(8);
    expect(start?.headers).toMatchObject({ 'X-Tenant-ID': 'demo-tenant', 'X-User-ID': 'student-1', 'X-User-Role': 'student' });
    expect(localStorage).toHaveLength(0);
  });

  it('lists finished attempts of every exam from the server', async () => {
    const submitted = { status: 'submitted', submitted_at: '2026-12-22T10:05:00Z' } as const;
    fakeServer({
      'GET /v1/exams': [{ ...summary, max_attempts: 3 }, { ...summary, exam_id: 'e-2', title: 'Networks' }],
      'GET /v1/attempts': [
        attemptWith({ attempt_id: 'late', attempt_number: 2, server_time: '2026-12-22T10:30:02Z' }),
        attemptWith({ attempt_id: 'net', exam_id: 'e-2', ...submitted }),
        attemptWith({ attempt_id: 'old', exam_id: 'gone', ...submitted }),
        attemptWith(submitted),
      ],
    });
    renderAs('student-1', <StudentWorkspace />);
    const results = await screen.findByRole('region', { name: 'Results and reviews' });
    expect(within(results).getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Safe saving, attempt 2', '#/result/late'], ['Networks, attempt 1', '#/result/net'],
      ['Earlier exam, attempt 1', '#/result/old'], ['Safe saving, attempt 1', '#/result/a-1'],
    ]);
    expect(within(results).getByText('Time is over, being submitted')).toBeInTheDocument();
    expect(screen.getByText('1 of 3 attempts left')).toBeInTheDocument();
    expect(screen.getByText('No attempts left')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Get ready' })).toHaveLength(1);
  });

  it('repeats the same idempotency key after a lost answer', async () => {
    let lost = true;
    const server = examServer(attemptWith(), {
      'POST /v1/exams/e-1/attempts': () => { if (lost) { lost = false; return offline(); } return server.attempt(); },
    });
    window.location.hash = '/start/e-1';
    renderAs('student-1', <StudentWorkspace />);
    const start = await screen.findByRole('button', { name: 'Start exam' });
    await userEvent.click(start);
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached');
    await userEvent.click(start);
    await screen.findByRole('timer');
    const keys = server.sent('POST /v1/exams/e-1/attempts').map(({ headers }) => headers['Idempotency-Key']);
    expect(keys[0]).toBe(keys[1]);
  });

  it('asks for consent before a proctored exam and starts even if saving the choice fails', async () => {
    const proctored = { ...exam, proctored: true };
    const server = examServer(attemptWith(), {
      'GET /v1/exams': [{ ...summary, proctored: true }], 'GET /v1/exams/e-1': proctored, 'GET /v1/proctoring/notice': notice,
      'POST /v1/exams/e-1/attempts': () => server.attempt(),
      'PUT /v1/attempts/a-1/proctor/consent': new Answer(500),
      'GET /v1/attempts/a-1/proctor': sessionWith(),
    });
    window.location.hash = '/start/e-1';
    renderAs('student-1', <StudentWorkspace />);
    await userEvent.click(await screen.findByRole('button', { name: /Start exam without/ }));
    expect(await screen.findByRole('heading', { name: 'What is measured now' })).toBeInTheDocument();
    expect(server.sent('PUT /v1/attempts/a-1/proctor/consent')[0]?.body).toEqual({ notice_version: 'n1', camera: false, microphone: false, keystrokes: false });
  });

  it('offers to continue an open attempt, and says when there is none', async () => {
    const server = examServer();
    const view = renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByText('Attempt 1 of 1')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Continue' }));
    await screen.findByRole('timer');
    view.unmount();
    server.update({ status: 'submitted' });
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByRole('heading', { name: 'No open attempt' })).toBeInTheDocument();
  });

  it('does not offer a start for an exam that is not listed', async () => {
    examServer();
    window.location.hash = '/start/e-9';
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByRole('alert')).toHaveTextContent('This exam is not open for you.');
    expect(screen.queryByRole('button', { name: 'Start exam' })).toBeNull();
  });

  it('names a proctored exam in the list', async () => {
    fakeServer({ 'GET /v1/exams': [{ ...summary, proctored: true }], 'GET /v1/attempts': [] });
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByText('Proctored')).toBeInTheDocument();
  });

  it('shows an error with a way to try again', async () => {
    const server = fakeServer({ 'GET /v1/exams': offline, 'GET /v1/attempts': [] });
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached');
    server.routes['GET /v1/exams'] = [];
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('No exam is open for you right now.')).toBeInTheDocument();
  });
});

describe('writing an exam', () => {
  it('saves by itself and shows progress', async () => {
    const server = examServer();
    await enterRoom();
    fireEvent.click(screen.getByRole('radio', { name: 'Blue' }));
    fireEvent.change(answerBox(), { target: { value: 'Because' } });
    expect(screen.getByText('Not saved yet')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/^Saved at/)).toBeInTheDocument());
    expect(server.attempt().answers).toEqual({ 'q-1': 'Blue', 'q-2': 'Because' });
    expect(screen.getByText('2 of 2 answered')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Question 2, answered' }));
    expect(screen.getByRole('heading', { name: /Explain why/ })).toHaveFocus();
  });

  it('comes back after a refresh with saved and unsaved text', async () => {
    const server = examServer(attemptWith({ sequence: 5, answers: { 'q-1': 'Red', 'q-2': 'Old' } }));
    sessionStorage.setItem('northstar.drafts.a-1', JSON.stringify({ 'q-2': { text: 'Old and new', expected: ['Old'], others: [] } }));
    await enterRoom();
    expect(answerBox()).toHaveValue('Old and new');
    expect(screen.getByRole('radio', { name: 'Red' })).toBeChecked();
    await waitFor(() => expect(server.attempt().answers['q-2']).toBe('Old and new'));
    expect(server.sent(ANSWERS)[0]?.body.sequence).toBe(6);
    expect(sessionStorage.getItem('northstar.drafts.a-1')).toBeNull();
  });

  it('keeps newer typing when an older save answers, and takes other answers from the server', async () => {
    let finish: () => void = () => undefined;
    const server = examServer(attemptWith(), {
      [ANSWERS]: ({ body }: Call) => new Promise((resolve) => {
        finish = () => resolve(attemptWith({ sequence: body.sequence, answers: { 'q-1': 'Red', 'q-2': body.answer } }));
      }),
    });
    await enterRoom();
    fireEvent.change(answerBox(), { target: { value: 'one' } });
    await waitFor(() => expect(server.sent(ANSWERS)).toHaveLength(1));
    fireEvent.change(answerBox(), { target: { value: 'one two' } });
    await act(async () => finish());
    expect(answerBox()).toHaveValue('one two');
    expect(screen.getByRole('radio', { name: 'Red' })).toBeChecked();
  });

  it('goes on after another tab saved, without losing what was typed here', async () => {
    let stale = true;
    const server = examServer(attemptWith(), {
      [ANSWERS]: ({ body }: Call) => {
        if (stale) {
          stale = false;
          server.update({ sequence: 9, answers: { 'q-1': 'Red' } });
          return refuse(409, 'CONFLICT', 'stale sequence');
        }
        return server.update({ sequence: body.sequence, answers: { ...server.attempt().answers, [body.question_id]: body.answer } });
      },
    });
    await enterRoom();
    fireEvent.change(answerBox(), { target: { value: 'Typed here' } });
    await waitFor(() => expect(server.attempt().answers).toEqual({ 'q-1': 'Red', 'q-2': 'Typed here' }));
    expect(server.sent(ANSWERS).map(({ body }) => body.sequence)).toEqual([1, 10]);
    expect(screen.getByRole('radio', { name: 'Red' })).toBeChecked();
    expect(answerBox()).toHaveValue('Typed here');
  });

  it('keeps an answer from another computer and offers the text typed here', async () => {
    const server = examServer();
    server.routes[ANSWERS] = ({ body }: Call) => (body.sequence <= server.attempt().sequence
      ? refuse(409, 'CONFLICT', 'stale sequence')
      : server.update({ sequence: body.sequence, answers: { ...server.attempt().answers, [body.question_id]: body.answer } }));
    await enterRoom();
    server.update({ sequence: 3, answers: { 'q-2': 'The whole answer' } });
    fireEvent.change(answerBox(), { target: { value: 'Half a sen' } });
    await waitFor(() => expect(answerBox()).toHaveValue('The whole answer'));
    expect(screen.getByText('One answer has two versions')).toBeInTheDocument();
    expect(screen.getByText('Half a sen')).toBeInTheDocument();
    expect(server.attempt().answers).toEqual({ 'q-2': 'The whole answer' });

    await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
    await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('has two versions, so nothing was submitted');
    await userEvent.click(screen.getByRole('button', { name: 'Keep working' }));

    await userEvent.click(screen.getByRole('button', { name: 'Use this version' }));
    expect(answerBox()).toHaveValue('Half a sen');
    await waitFor(() => expect(server.attempt().answers).toEqual({ 'q-2': 'Half a sen' }));
    expect(screen.getByText('The whole answer')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Drop this version' }));
    expect(screen.queryByText('The whole answer')).toBeNull();
    expect(server.sent(SUBMIT)).toHaveLength(0);
  });

  it.each(['at zero, with extra time', 'after a refused submit'])('goes on with an answer from another computer that is read %s', async (when) => {
    const server = examServer(attemptWith({ server_time: when.startsWith('at zero') ? '2026-12-22T10:29:58Z' : '2026-12-22T10:00:00Z' }), {
      [SUBMIT]: refuse(409, 'CONFLICT', 'try later'),
    });
    server.routes[ANSWERS] = ({ body }: Call) => (body.sequence <= server.attempt().sequence
      ? refuse(409, 'CONFLICT', 'stale sequence')
      : server.update({ sequence: body.sequence, answers: { ...server.attempt().answers, [body.question_id]: body.answer } }));
    await enterRoom();
    server.update({ sequence: 3, answers: { 'q-2': 'Theirs' }, expires_at: '2026-12-22T10:45:00Z' });
    if (when.startsWith('at zero')) await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    else {
      await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
      await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
      await userEvent.click(await screen.findByRole('button', { name: 'Keep working' }));
    }
    await waitFor(() => expect(answerBox()).toHaveValue('Theirs'));
    fireEvent.change(answerBox(), { target: { value: 'Theirs and more' } });
    await waitFor(() => expect(server.attempt().answers).toEqual({ 'q-2': 'Theirs and more' }));
    expect(screen.queryByText('One answer has two versions')).toBeNull();
  });

  it('shows a kept version that was an empty answer', async () => {
    sessionStorage.setItem('northstar.drafts.a-1', JSON.stringify({ 'q-2': { text: '', expected: ['Old'], others: [] } }));
    examServer(attemptWith({ sequence: 2, answers: { 'q-2': 'New' } }));
    await enterRoom();
    expect(answerBox()).toHaveValue('New');
    expect(await screen.findByText('No answer')).toBeInTheDocument();
  });

  it('takes no older text from an answer that arrives late', async () => {
    let late: (attempt: object) => void = () => undefined;
    const server = examServer(attemptWith({ sequence: 1, answers: { 'q-2': 'Old' } }));
    await enterRoom();
    server.routes[ATTEMPT] = () => new Promise((resolve) => { late = resolve; });
    fireEvent(document, new Event('visibilitychange'));
    await waitFor(() => expect(server.sent(ATTEMPT)).toHaveLength(1));
    const old = server.attempt();
    fireEvent.change(answerBox(), { target: { value: 'New' } });
    await waitFor(() => expect(screen.getByText(/^Saved at/)).toBeInTheDocument());
    await act(async () => late(old));
    await act(async () => undefined);
    expect(answerBox()).toHaveValue('New');
  });

  it('stays usable when the attempt cannot be read again, and lets the page close with nothing unsaved', async () => {
    const server = examServer(attemptWith({ answers: { 'q-2': 'Saved' } }), { [ATTEMPT]: offline });
    await enterRoom();
    fireEvent(window, new Event('online'));
    await waitFor(() => expect(server.sent(ATTEMPT)).toHaveLength(1));
    await act(async () => undefined);
    expect(answerBox()).toHaveValue('Saved');
    expect(screen.queryByRole('alert')).toBeNull();
    expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(true);
  });

  it('opens an attempt that comes without its questions', async () => {
    examServer(attemptWith({ questions: undefined }));
    await enterRoom();
    expect(screen.getByRole('timer')).toHaveTextContent('30:00');
    expect(screen.getByText('0 of 0 answered')).toBeInTheDocument();
  });

  it('closes the question with Escape, but not while the exam is being submitted', async () => {
    let finish: () => void = () => undefined;
    const server = examServer(attemptWith(), {
      [SUBMIT]: () => new Promise((resolve) => { finish = () => resolve(server.update({ status: 'submitted', submit_reason: 'student' })); }),
    });
    await enterRoom();
    const escape = () => fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }));
    await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
    escape();
    expect(screen.queryByRole('dialog')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
    await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
    escape();
    expect(screen.getByRole('button', { name: 'Submitting…' })).toBeDisabled();
    await waitFor(() => expect(server.sent(SUBMIT)).toHaveLength(1));
    await act(async () => finish());
    expect(await screen.findByRole('heading', { name: 'Result' })).toBeInTheDocument();
  });

  it('sends the last measurements before it submits, with times on the server clock', async () => {
    vi.spyOn(document, 'hasFocus').mockReturnValue(true);
    const WINDOWS = 'POST /v1/attempts/a-1/proctor/windows';
    const server = examServer(attemptWith(), {
      'GET /v1/exams/e-1': { ...exam, proctored: true },
      'GET /v1/attempts/a-1/proctor': sessionWith({ windows_received: 4 }),
      [WINDOWS]: new Answer(202),
    });
    await enterRoom();
    expect(await screen.findByText('You have not left this page.')).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
    await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
    expect(await screen.findByRole('heading', { name: 'Result' })).toBeInTheDocument();
    const order = server.calls.map(({ method, path }) => `${method} ${path}`).filter((call) => call === WINDOWS || call === SUBMIT);
    expect(order.slice(0, 2)).toEqual([WINDOWS, SUBMIT]);
    const [measured] = server.sent(WINDOWS);
    expect(measured?.body).toMatchObject({ sequence: 5, focus_loss_count: 0 });
    expect(measured?.body.started_at).toMatch(/^2026-12-22T10:00:0/);
  });

  it('sends typed text before it submits, and lists what is missing', async () => {
    const server = examServer();
    await enterRoom();
    fireEvent.change(answerBox(), { target: { value: 'Last words' } });
    await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
    const dialog = screen.getByRole('dialog', { name: 'Submit your exam?' });
    expect(within(dialog).getByText('Pick one')).toBeInTheDocument();
    expect(within(dialog).queryByText('Explain why')).toBeNull();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Submit now' }));
    expect(await screen.findByRole('heading', { name: 'Result' })).toBeInTheDocument();
    const order = server.calls.map(({ method, path }) => `${method} ${path}`).filter((call) => call === ANSWERS || call === SUBMIT);
    expect(order).toEqual([ANSWERS, SUBMIT]);
    expect(server.attempt().answers['q-2']).toBe('Last words');
  });

  it('does not submit while something is unsaved or refused', async () => {
    const server = examServer(attemptWith(), { [ANSWERS]: offline });
    await enterRoom();
    fireEvent.click(screen.getByRole('radio', { name: 'Red' }));
    fireEvent.change(answerBox(), { target: { value: 'x' } });
    await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
    expect(screen.getByText(/You answered every question/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('nothing was submitted');
    expect(screen.getByText('Offline, will retry')).toBeInTheDocument();
    expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(false);

    server.routes[ANSWERS] = refuse(400, 'INVALID_REQUEST', 'answer is too long');
    await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('did not accept'));
    await userEvent.click(screen.getByRole('button', { name: 'Keep working' }));
    expect(screen.getAllByText('Not saved: Answer is too long.')).toHaveLength(2);
    expect(server.sent(SUBMIT)).toHaveLength(0);
  });

  it('sends at once when the tab is hidden or the connection is back', async () => {
    const server = examServer();
    await enterRoom();
    fireEvent.change(answerBox(), { target: { value: 'quick' } });
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    await waitFor(() => expect(server.attempt().answers['q-2']).toBe('quick'));
    hidden.mockReturnValue(false);
    const before = server.sent(ATTEMPT).length;
    fireEvent(document, new Event('visibilitychange'));
    fireEvent(window, new Event('online'));
    await waitFor(() => expect(server.sent(ATTEMPT).length).toBe(before + 2));
  });

  it('shows a refused submit, and accepts one the server already did', async () => {
    const server = examServer(attemptWith(), { [SUBMIT]: refuse(409, 'CONFLICT', 'try later') });
    await enterRoom();
    await userEvent.click(screen.getByRole('button', { name: 'Submit exam' }));
    await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Try later.');
    server.update({ status: 'submitted', submit_reason: 'time_expired', submitted_at: '2026-12-22T10:30:00Z' });
    await userEvent.click(screen.getByRole('button', { name: 'Submit now' }));
    expect(await screen.findByText(/Time ran out, so your saved answers/)).toBeInTheDocument();
  });
});

describe('the timer', () => {
  it('announces only the marks that are passed', () => {
    expect([markPassed(601, 600), markPassed(600, 599), markPassed(301, 299), markPassed(61, 60), markPassed(200, 199)]).toEqual([10, null, 5, 1, null]);
  });

  it('announces politely, then saves and submits at zero', async () => {
    const server = examServer(attemptWith({ server_time: '2026-12-22T10:28:55Z' }));
    await enterRoom();
    expect(screen.getByRole('timer')).toHaveTextContent('1:05');
    await act(async () => { await vi.advanceTimersByTimeAsync(6_000); });
    expect(screen.getByText('1 minute left.')).toHaveAttribute('role', 'status');
    await act(async () => { await vi.advanceTimersByTimeAsync(58_600); });
    fireEvent.change(answerBox(), { target: { value: 'just in time' } });
    server.routes[SUBMIT] = offline;
    // The save's answer brings a server time, which here stands still. Move it on.
    server.update({ server_time: '2026-12-22T10:29:59.700Z' });
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    expect(await screen.findByText(/Time is over/)).toBeInTheDocument();
    expect(answerBox()).toHaveAttribute('readonly');
    expect(server.attempt().answers['q-2']).toBe('just in time');
    server.update({ status: 'submitted', submit_reason: 'time_expired', submitted_at: '2026-12-22T10:30:00Z' });
    server.routes[SUBMIT] = () => server.attempt();
    await act(async () => { await vi.advanceTimersByTimeAsync(4_000); });
    expect(await screen.findByRole('heading', { name: 'Result' })).toBeInTheDocument();
  });

  it('goes on at zero when the instructor gave extra time meanwhile', async () => {
    const server = examServer(attemptWith({ server_time: '2026-12-22T10:29:58Z' }));
    await enterRoom();
    server.update({ expires_at: '2026-12-22T10:45:00Z', server_time: '2026-12-22T10:30:00Z' });
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    await waitFor(() => expect(screen.getByRole('timer')).toHaveTextContent('14:5'));
    expect(screen.queryByText(/Time is over/)).toBeNull();
    expect(answerBox()).not.toHaveAttribute('readonly');
    expect(server.sent(SUBMIT)).toHaveLength(0);
  });

  it('says when the last change was lost because time ran out offline', async () => {
    const server = examServer(attemptWith({ server_time: '2026-12-22T10:29:58Z' }), { [ANSWERS]: offline, [SUBMIT]: offline });
    await enterRoom();
    fireEvent.change(answerBox(), { target: { value: 'too late' } });
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    server.update({ status: 'submitted', submit_reason: 'time_expired', submitted_at: '2026-12-22T10:30:00Z' });
    server.routes[SUBMIT] = () => server.attempt();
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    expect(await screen.findByText(/before your last change reached the server/)).toBeInTheDocument();
  });
});

describe('result, review and appeal', () => {
  const submitted = attemptWith({ status: 'submitted', submit_reason: 'student', submitted_at: '2026-12-22T10:05:00Z', answers: { 'q-1': 'Red' } });
  const decided = { status: 'decided', outcome: 'needs_follow_up', reason: 'We have a question.', decided_at: '2026-12-22T12:00:00Z', appeal: null };

  it('opens a result from the list and shows the final marks', async () => {
    examServer(submitted, { [RESULT]: {
      ...waitingResult, status: 'final', score: 3,
      questions: [waitingResult.questions[0], { question_id: 'q-2', points: 2, max_points: 3, marked_by: 'instructor', comment: 'Good' }],
    } });
    renderAs('student-1', <StudentWorkspace />);
    await userEvent.click(await screen.findByRole('link', { name: 'Safe saving, attempt 1' }));
    expect(await screen.findByText('of 4 points')).toBeInTheDocument();
    expect(screen.getByText('2 of 3')).toBeInTheDocument();
    expect(screen.getByText('Comment: Good')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Review' })).toBeNull();
  });

  it('looks again for marks when asked', async () => {
    const server = examServer(submitted);
    window.location.hash = '/result/a-1';
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByText(/still has to mark some answers/)).toBeInTheDocument();
    expect(screen.getByText('Not marked yet, 3 possible')).toBeInTheDocument();
    server.routes[RESULT] = { ...waitingResult, status: 'final', score: 1 };
    await userEvent.click(screen.getByRole('button', { name: 'Check again' }));
    expect(await screen.findByText('of 4 points')).toBeInTheDocument();
  });

  it('says when the attempt is still open, and names questions that no longer come with it', async () => {
    examServer(attemptWith({ questions: undefined }), { [RESULT]: { ...waitingResult, status: 'in_progress' } });
    window.location.hash = '/result/a-1';
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByText('This attempt is still open.')).toBeInTheDocument();
    expect(screen.getByText('This attempt is not submitted yet.')).toBeInTheDocument();
    expect(screen.getAllByText(/^q-\d$/).map(({ textContent }) => textContent)).toEqual(['q-1', 'q-2']);
  });

  it('lets a student appeal once, with a long enough text', async () => {
    const server = examServer(submitted, {
      [REVIEW]: decided,
      'POST /v1/attempts/a-1/appeal': ({ body }: Call) => {
        server.routes[REVIEW] = { ...decided, status: 'appealed', appeal: { ...body, created_at: '2026-12-22T13:00:00Z', outcome: null, reason: null, decided_at: null } };
        return new Answer(201, {});
      },
    });
    window.location.hash = '/result/a-1';
    renderAs('student-1', <StudentWorkspace />);
    const box = await screen.findByLabelText('Your side of it');
    await userEvent.type(box, 'Too short');
    await userEvent.click(screen.getByRole('button', { name: 'Send appeal' }));
    expect(box).toBeInvalid();
    expect(box).toHaveAccessibleDescription(/at least 20 characters/);
    await userEvent.type(box, ', so here is some more text.');
    await userEvent.click(screen.getByRole('button', { name: 'Send appeal' }));
    expect(await screen.findByText(/A second reviewer, not the first one/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Your side of it')).toBeNull();
  });

  it.each([
    [{ ...decided, status: 'open', outcome: null, reason: null, decided_at: null }, /A person is looking at this attempt/],
    [{ ...decided, outcome: 'no_action' }, /No action is needed/],
    [{ ...decided, status: 'closed', appeal: { statement: 'Mine', created_at: '', outcome: 'overturned', reason: 'Convincing', decided_at: '' } }, /took the decision back/],
  ])('describes review state %#', async (review, text) => {
    examServer(submitted, { [REVIEW]: review });
    window.location.hash = '/result/a-1';
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Send appeal' })).toBeNull();
  });
});
