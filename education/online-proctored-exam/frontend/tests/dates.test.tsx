// Author: Animesh Kumar Dubey
import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { InstructorWorkspace } from '../src/instructor/InstructorWorkspace';
import { dateTimeText, windowText } from '../src/lib/format';
import { StudentWorkspace } from '../src/student/StudentWorkspace';
import { attemptWith, exam, fakeServer, renderAs, summary } from './support';

const OPENS = '2026-12-22T09:00:00Z';
const CLOSES = '2026-12-22T17:00:00Z';
const dated = { ...summary, opens_at: OPENS, closes_at: CLOSES };

describe('dates in words', () => {
  it('names both ends, one of them, or nothing', () => {
    expect(windowText(OPENS, CLOSES)).toBe(`Can be started from ${dateTimeText(OPENS)} to ${dateTimeText(CLOSES)}`);
    expect(windowText(OPENS, null)).toBe(`Can be started from ${dateTimeText(OPENS)}`);
    expect(windowText(null, CLOSES)).toBe(`Can be started until ${dateTimeText(CLOSES)}`);
    expect(windowText(null, null)).toBe('');
  });
});

describe('when an exam can be started', () => {
  beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); });

  const cardAt = async (now: string, attempts: object[] = []) => {
    // The computer's own clock is wrong by years, and that must not matter.
    vi.setSystemTime(Date.parse('2020-01-01T00:00:00Z'));
    fakeServer({ 'GET /v1/exams': [{ ...dated, server_time: now }], 'GET /v1/attempts': attempts });
    renderAs('student-1', <StudentWorkspace />);
    const card = (await screen.findByRole('heading', { name: 'Safe saving' })).closest('li') as HTMLElement;
    expect(within(card).getByText(windowText(OPENS, CLOSES))).toBeInTheDocument();
    return within(card);
  };

  it('has no start button before the first moment', async () => {
    const card = await cardAt('2026-12-22T08:59:00Z');
    expect(card.getByText('Not open yet')).toBeInTheDocument();
    expect(card.queryByRole('button')).toBeNull();
  });

  it('has one in between', async () => {
    const card = await cardAt('2026-12-22T12:00:00Z');
    expect(card.getByRole('button', { name: 'Get ready' })).toBeInTheDocument();
    expect(card.queryByText(/Not open yet|Closed/)).toBeNull();
  });

  it('has none after the last moment', async () => {
    const card = await cardAt('2026-12-22T17:01:00Z');
    expect(card.getByText('Closed')).toBeInTheDocument();
    expect(card.queryByRole('button')).toBeNull();
  });

  it('shows and removes the button by itself while the list stays open', async () => {
    const card = await cardAt('2026-12-22T06:30:00Z');
    expect(card.getByText('Not open yet')).toBeInTheDocument();
    const waitHours = async (hours: number) => {
      for (let half = 0; half < hours * 2; half += 1) await act(() => vi.advanceTimersByTimeAsync(1_800_000));
    };
    await waitHours(3);
    expect(card.getByRole('button', { name: 'Get ready' })).toBeInTheDocument();
    await waitHours(8);
    expect(card.getByText('Closed')).toBeInTheDocument();
  });

  it('lets an open attempt go on after the last moment', async () => {
    const attempt = attemptWith({ expires_at: '2026-12-22T17:20:00Z', server_time: '2026-12-22T17:01:00Z' });
    const card = await cardAt('2026-12-22T17:01:00Z', [attempt]);
    expect(card.getByRole('button', { name: 'Continue' })).toBeInTheDocument();
    expect(card.queryByText('Closed')).toBeNull();
  });

  it('tells the student the last moment before they start', async () => {
    fakeServer({ 'GET /v1/exams': [dated] });
    window.location.hash = '/start/e-1';
    renderAs('student-1', <StudentWorkspace />);
    expect(await screen.findByText(/then have the whole time/)).toHaveTextContent(`You can start until ${dateTimeText(CLOSES)}`);
  });

  it('shows staff the dates and whether an exam is proctored', async () => {
    fakeServer({ 'GET /v1/exams': [{ ...dated, proctored: true }, { ...summary, exam_id: 'e-2', title: 'Any time' }] });
    renderAs('instructor-1', <InstructorWorkspace />);
    const [first, second] = await screen.findAllByRole('listitem');
    expect(first).toHaveTextContent(windowText(OPENS, CLOSES));
    expect(within(first as HTMLElement).getByText('Proctored')).toBeInTheDocument();
    expect(second).not.toHaveTextContent('Can be started');
    expect(within(second as HTMLElement).getByText('Not proctored')).toBeInTheDocument();
  });

  it('never copies the dates of the last exam', async () => {
    fakeServer({ 'GET /v1/question-banks': [], 'GET /v1/exams': [dated], 'GET /v1/exams/e-1': { ...exam, opens_at: OPENS, closes_at: CLOSES } });
    renderAs('instructor-1', <InstructorWorkspace />);
    await userEvent.click(await screen.findByRole('button', { name: 'Copy to a new draft' }));
    expect(await screen.findByLabelText('Can be started from')).toHaveValue('');
    expect(screen.getByLabelText('Last moment to start')).toHaveValue('');
  });
});
