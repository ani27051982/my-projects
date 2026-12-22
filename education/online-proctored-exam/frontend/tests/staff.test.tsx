// Author: Animesh Kumar Dubey
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { ProctorWindow, ReviewCaseDetail } from '../src/api/types';
import { checkDraft, draftFrom, emptyDraft, toNewExam } from '../src/instructor/examDraft';
import { InstructorWorkspace } from '../src/instructor/InstructorWorkspace';
import { ReviewerWorkspace } from '../src/reviewer/ReviewerWorkspace';
import { LANES, levelOf, toColumns } from '../src/reviewer/timelineModel';
import { scoreText } from '../src/reviewer/words';
import { Answer, attemptWith, exam, fakeServer, offline, refuse, renderAs, sessionWith, summary, type Call } from './support';

const user = userEvent;

describe('exam draft', () => {
  it('finds every kind of mistake', () => {
    const draft = emptyDraft();
    const [question] = draft.questions;
    const key = question!.key;
    expect(checkDraft({ ...draft, duration: '0', attempts: '11', questions: [{ ...question!, points: 'x' }] })).toMatchObject({
      title: expect.any(String), duration: expect.any(String), attempts: expect.any(String),
      [`${key}.prompt`]: expect.any(String), [`${key}.points`]: expect.any(String), [`${key}.options`]: expect.stringContaining('at least two'),
    });
    const options = (texts: string[], correct: number | null) =>
      checkDraft({ ...draft, title: 'T', questions: [{ ...question!, prompt: 'P', options: texts, correct }] })[`${key}.options`];
    expect(options(['A', 'A '], 0)).toContain('the same');
    expect(options(['A', 'B'], null)).toContain('Choose');
    expect(options(['A', 'B'], 1)).toBeUndefined();
    expect(checkDraft({ ...draft, title: 'T', questions: [] }).questions).toBeDefined();
  });

  it('turns a copied exam back into the contract shape', () => {
    const source = { ...exam, questions: [{ ...exam.questions[0]!, correct_option: 'Blue' }, exam.questions[1]!] };
    expect(toNewExam(draftFrom(source))).toEqual({
      title: 'Safe saving (copy)', description: 'Two questions', duration_minutes: 30, max_attempts: 1, proctored: false,
      questions: [
        { id: 'q-1', prompt: 'Pick one', type: 'multiple_choice', options: ['Red', 'Blue'], correct_option: 'Blue', points: 1 },
        { id: 'q-2', prompt: 'Explain why', type: 'short_text', options: [], points: 3 },
      ],
    });
  });
});

describe('instructor', () => {
  it('writes an exam with both question types and publishes it', async () => {
    const exams: object[] = [];
    const server = fakeServer({
      'GET /v1/exams': () => exams,
      'POST /v1/exams': ({ body }: Call) => { exams.push({ ...summary, ...body, status: 'draft' }); return new Answer(201, body); },
      'POST /v1/exams/e-1/publish': () => { Object.assign(exams[0]!, { status: 'published' }); return exams[0]; },
    });
    renderAs('instructor-1', <InstructorWorkspace />);
    expect(await screen.findByText('There are no exams yet.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'New exam' }));
    await user.click(await screen.findByRole('button', { name: 'Save draft' }));
    const title = screen.getByLabelText('Title');
    expect(title).toHaveFocus();
    expect(title).toHaveAccessibleDescription('Give the exam a title.');
    expect(server.sent('POST /v1/exams')).toHaveLength(0);

    await user.type(title, 'Networks');
    expect(title).toBeValid();
    expect(title).toHaveFocus();
    await user.type(screen.getByLabelText('Description'), 'Term 1');
    await user.clear(screen.getByLabelText('Duration in minutes'));
    await user.type(screen.getByLabelText('Duration in minutes'), '45');
    await user.clear(screen.getByLabelText('Attempts per student'));
    await user.type(screen.getByLabelText('Attempts per student'), '2');
    await user.click(screen.getByRole('switch', { name: /Proctored/ }));
    await user.type(screen.getByLabelText('Question'), 'Which layer?');
    await user.click(screen.getByRole('button', { name: 'Add option' }));
    for (const [index, text] of ['One', 'Two', 'Three'].entries()) await user.type(screen.getByLabelText(`Option ${index + 1}`), text);
    await user.click(screen.getByLabelText('Option 3 is correct'));
    await user.click(screen.getByRole('button', { name: 'Remove option 1' }));
    await user.click(screen.getByRole('button', { name: 'Add short text question' }));
    await user.click(screen.getByRole('button', { name: 'Add multiple choice question' }));
    await user.click(screen.getByRole('button', { name: 'Remove question 3' }));
    const second = screen.getByRole('region', { name: 'Question 2: short text' });
    await user.type(within(second).getByLabelText('Question'), 'Why?');
    await user.clear(within(second).getByLabelText('Points'));
    await user.type(within(second).getByLabelText('Points'), '4');
    await user.click(screen.getByRole('button', { name: 'Save draft' }));

    await user.click(await screen.findByRole('button', { name: 'Publish' }));
    expect(await screen.findByText('Published')).toBeInTheDocument();
    expect(server.sent('POST /v1/exams')[0]?.body).toEqual({
      title: 'Networks', description: 'Term 1', duration_minutes: 45, max_attempts: 2, proctored: false,
      questions: [
        { id: 'q-1', prompt: 'Which layer?', type: 'multiple_choice', options: ['Two', 'Three'], correct_option: 'Three', points: 1 },
        { id: 'q-2', prompt: 'Why?', type: 'short_text', options: [], points: 4 },
      ],
    });
  });

  it('marks short answers and refuses too many points', async () => {
    const attempts = [{ ...attemptWith({ status: 'submitted', submitted_at: '2026-12-22T10:05:00Z', answers: { 'q-2': 'Because' } }), marks: [] }, { ...attemptWith({ attempt_id: 'open' }), marks: [] }];
    const server = fakeServer({ 'GET /v1/exams/e-1': exam, 'GET /v1/exams/e-1/attempts': attempts, 'PUT /v1/attempts/a-1/marks': {} });
    window.location.hash = '/marking/e-1';
    renderAs('instructor-1', <InstructorWorkspace />);
    expect(await screen.findByText('Because')).toBeInTheDocument();
    const points = screen.getByLabelText('Points, at most 3');
    await user.type(points, '4');
    await user.click(screen.getByRole('button', { name: 'Save mark' }));
    expect(points).toHaveAccessibleDescription('Use a whole number from 0 to 3.');
    await user.clear(points);
    await user.type(points, '2');
    await user.type(screen.getByLabelText('Comment for the student'), 'Nice');
    await user.click(screen.getByRole('button', { name: 'Save mark' }));
    expect(await screen.findByText('Marked')).toBeInTheDocument();
    expect(server.sent('PUT /v1/attempts/a-1/marks')[0]?.body).toEqual({ question_id: 'q-2', points: 2, comment: 'Nice' });
  });

  it('shows an earlier mark and lets the instructor change it', async () => {
    const marks = [
      { question_id: 'q-1', points: 1, marked_by: 'auto', comment: null },
      { question_id: 'q-2', points: 2, marked_by: 'instructor', comment: 'Add an example' },
    ];
    fakeServer({ 'GET /v1/exams/e-1': exam, 'GET /v1/exams/e-1/attempts': [{ ...attemptWith({ status: 'submitted' }), marks }] });
    window.location.hash = '/marking/e-1';
    renderAs('instructor-1', <InstructorWorkspace />);
    expect(await screen.findByLabelText('Points, at most 3')).toHaveValue('2');
    expect(screen.getByLabelText('Comment for the student')).toHaveValue('Add an example');
    expect(screen.getByRole('button', { name: 'Change mark' })).toBeInTheDocument();
    expect(screen.getByText('Marked')).toBeInTheDocument();
  });

  it('saves accommodations without asking for a reason', async () => {
    const list: object[] = [];
    const server = fakeServer({
      'GET /v1/exams/e-1': exam, 'GET /v1/exams/e-1/accommodations': () => list,
      'PUT /v1/exams/e-1/accommodations/student-2': ({ body }: Call) => { list.push({ student_id: 'student-2', ...body }); return body; },
    });
    window.location.hash = '/accommodations/e-1';
    renderAs('instructor-1', <InstructorWorkspace />);
    await user.click(await screen.findByRole('button', { name: 'Save accommodation' }));
    expect(screen.getByLabelText('Student ID')).toHaveAccessibleDescription('Enter the student ID.');
    await user.type(screen.getByLabelText('Student ID'), 'student-2');
    await user.clear(screen.getByLabelText('Extra time in percent'));
    await user.type(screen.getByLabelText('Extra time in percent'), '50');
    await user.click(screen.getByRole('checkbox', { name: 'Camera' }));
    await user.click(screen.getByRole('checkbox', { name: 'Microphone' }));
    await user.click(screen.getByRole('checkbox', { name: 'Microphone' }));
    await user.click(screen.getByRole('button', { name: 'Save accommodation' }));
    expect(await screen.findByRole('rowheader', { name: 'student-2' })).toBeInTheDocument();
    expect(server.sent('PUT /v1/exams/e-1/accommodations/student-2')[0]?.body).toEqual({ extra_time_percent: 50, disabled_signals: ['camera'] });
  });

  it('copies an exam into a new draft', async () => {
    fakeServer({ 'GET /v1/exams/e-1': exam });
    window.location.hash = '/new/e-1';
    renderAs('instructor-1', <InstructorWorkspace />);
    expect(await screen.findByDisplayValue('Safe saving (copy)')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Explain why')).toBeInTheDocument();
  });
});

function windowAt(index: number, changes: Partial<ProctorWindow> = {}): ProctorWindow {
  return {
    sequence: index + 1, started_at: new Date(Date.parse('2026-12-22T10:00:00Z') + index * 15_000).toISOString(), duration_seconds: 15,
    focus_loss_count: 0, focus_away_seconds: 0, fullscreen_exit_count: 0, paste_count: 0, network_drop_count: 0,
    camera_seconds: 15, face_missing_seconds: 0, multiple_faces_seconds: 0, gaze_away_seconds: 0, low_light_seconds: 0,
    microphone_seconds: 0, voice_seconds: 0, typing_seconds: 5, typing_rhythm_shift: 0.5, ...changes,
  };
}

const reviewCase = (id: string, changes: Partial<ReviewCaseDetail> = {}): ReviewCaseDetail => ({
  case_id: id, attempt_id: `att-${id}`, source: 'risk_model', status: 'open', score: 0.8, reviewer_id: null, outcome: null,
  reason: null, created_at: '2026-12-22T11:00:00Z', decided_at: null, appeal: null,
  risk: {
    signal_id: 's', attempt_id: `att-${id}`, model_version: 'm1', model_kind: 'additive', score: 0.8, threshold: 0.6, requires_human_review: true,
    reasons: [{ feature: 'multiple_faces_share', label: 'More than one face was seen for about 12% of the usable camera time', value: 0.123, contribution: 2 }, { feature: 'something_new', label: 'Something new', value: 0.4, contribution: 0.5 }],
    data_quality: [{ code: 'low_light', message: 'Poor light for a while.' }], observed_seconds: 600,
  },
  session: sessionWith({ camera: true, active_signals: ['browser', 'camera'] }),
  timeline: [windowAt(0), windowAt(1, { multiple_faces_seconds: 12, paste_count: 1 })],
  ...changes,
});

it('never rounds a score up to certain', () => {
  expect([null, 0.764, 0.9949, 0.9991, 1].map(scoreText)).toEqual(['None', '0.76', '0.99', 'over 0.99', '1.00']);
});

describe('timeline model', () => {
  it('keeps short exams window by window and groups long ones', () => {
    expect(toColumns([])).toEqual([]);
    expect(toColumns([windowAt(0), windowAt(1)]).map(({ when }) => when)).toEqual(['0:00 to 0:15', '0:15 to 0:30']);
    const long = Array.from({ length: 480 }, (_, index) => windowAt(index, index === 7 ? { gaze_away_seconds: 15 } : {}));
    const columns = toColumns(long);
    expect(columns).toHaveLength(48);
    const gaze = LANES.findIndex(({ name }) => name === 'Looking away');
    expect(columns[0]?.cells[gaze]).toEqual({ level: 1, text: '15 s' });
  });

  it('tells nothing noticed from no reading, and leaves ordinary rhythm dark', () => {
    const [column] = toColumns([windowAt(0)]);
    const cell = (name: string) => column?.cells[LANES.findIndex((lane) => lane.name === name)];
    expect(cell('Voice heard')).toEqual({ level: null, text: 'No reading' });
    expect(cell('Several faces')?.level).toBe(0);
    expect(cell('Typing rhythm change')).toEqual({ level: 0, text: '0.5' });
    expect([0, 0.01, 0.5, 1, 3].map(levelOf)).toEqual([0, 1, 2, 4, 4]);
  });
});

describe('reviewer', () => {
  const open = async (id: string) => user.click(await screen.findByRole('link', { name: `Attempt att-${id}` }));

  it('filters the queue and opens a case by hand', async () => {
    const server = fakeServer({
      'GET /v1/reviews?status=open': [], 'GET /v1/reviews': [reviewCase('9', { source: 'manual', score: null })],
      'POST /v1/reviews': refuse(404, 'NOT_FOUND', 'no such attempt'),
    });
    renderAs('reviewer-1', <ReviewerWorkspace />);
    expect(await screen.findByText(/Nothing here/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Show'), 'All');
    expect(await screen.findByText('Opened by a person')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await user.type(screen.getByLabelText('Attempt ID'), 'att-x');
    await user.click(screen.getByRole('button', { name: 'Open case' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No such attempt.');
    server.routes['POST /v1/reviews'] = reviewCase('x');
    server.routes['GET /v1/reviews/x'] = reviewCase('x', { risk: null, session: null, timeline: [] });
    await user.click(screen.getByRole('button', { name: 'Open case' }));
    expect(await screen.findByText(/There is no score for this attempt/)).toBeInTheDocument();
    expect(screen.getByText('No measurements were received for this attempt.')).toBeInTheDocument();
  });

  it('shows reasons, cautions, missing signals and the timeline in words', async () => {
    fakeServer({
      'GET /v1/reviews/1': reviewCase('1'),
      'GET /v1/policies/search?q=other%20people%20in%20the%20room%2C%20Something%20new': { passages: [{ document_id: 'p-1', title: 'Conduct', section: 'Rooms', excerpt: 'Ask first.', score: 1 }] },
      'GET /v1/policies/search?q=zzz': { passages: [] },
    });
    window.location.hash = '/case/1';
    renderAs('reviewer-1', <ReviewerWorkspace />);
    expect(await screen.findByText(/The score is 0.80 of 1, at or above the review line of 0.60/)).toBeInTheDocument();
    expect(screen.getByText('+2.00')).toBeInTheDocument();
    expect(screen.getByText('Poor light for a while.')).toBeInTheDocument();
    expect(screen.getByText(/Not measured: Microphone, Typing rhythm/)).toBeInTheDocument();

    const slider = screen.getByRole('slider', { name: 'Moment' });
    expect(slider).toHaveAttribute('aria-valuetext', '0:00 to 0:15. Nothing noticed.');
    slider.focus();
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.change(slider, { target: { value: '1' } });
    expect(slider).toHaveAttribute('aria-valuetext', '0:15 to 0:30. Several faces: 12 s, Pasting: 1 time.');
    fireEvent.pointerEnter(document.querySelector('.lane-cells .cell') as Element);
    expect(slider).toHaveValue('0');
    await user.click(screen.getByText('Show all 2 windows as a table'));
    expect(within(screen.getByRole('table')).getAllByRole('row')).toHaveLength(3);

    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByText('Ask first.')).toBeInTheDocument();
    expect(screen.getByText('p-1')).toBeInTheDocument();
    await user.clear(screen.getByLabelText('Search the policies'));
    await user.type(screen.getByLabelText('Search the policies'), 'zzz');
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByText(/No policy text matches/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/cheat/i);
  });

  it('keeps a separate unfinished decision for every case', async () => {
    fakeServer({
      'GET /v1/reviews?status=open': [reviewCase('1'), reviewCase('2')],
      'GET /v1/reviews/1': reviewCase('1'), 'GET /v1/reviews/2': reviewCase('2'),
    });
    renderAs('reviewer-1', <ReviewerWorkspace />);
    await open('1');
    await user.type(await screen.findByLabelText('Reason for this case'), 'About one');
    await user.click(screen.getByRole('radio', { name: /No action/ }));
    await user.click(screen.getByRole('link', { name: 'Review queue' }));
    await open('2');
    expect(await screen.findByLabelText('Reason for this case')).toHaveValue('');
    expect(screen.getByRole('radio', { name: /No action/ })).not.toBeChecked();
    await user.click(screen.getByRole('link', { name: 'Review queue' }));
    await open('1');
    expect(await screen.findByLabelText('Reason for this case')).toHaveValue('About one');
  });

  it('asks for outcome and reason, and confirms before recording a broken rule', async () => {
    const server = fakeServer({ 'GET /v1/reviews/1': reviewCase('1'), 'PUT /v1/reviews/1/decision': offline });
    window.location.hash = '/case/1';
    renderAs('reviewer-1', <ReviewerWorkspace />);
    await user.click(await screen.findByRole('button', { name: 'Record decision' }));
    expect(screen.getByText('Choose an outcome.')).toBeInTheDocument();
    expect(screen.getByLabelText('Reason for this case')).toHaveAccessibleDescription(/Write the reason/);
    await user.type(screen.getByLabelText('Reason for this case'), 'Seen on the seating plan');
    await user.click(screen.getByRole('radio', { name: /An exam rule was broken/ }));
    await user.click(screen.getByRole('button', { name: 'Record decision' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Go back' }));
    expect(server.sent('PUT /v1/reviews/1/decision')).toHaveLength(0);
    await user.click(screen.getByRole('button', { name: 'Record decision' }));
    await user.click(screen.getByRole('button', { name: 'Yes, record it' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached');

    server.routes['PUT /v1/reviews/1/decision'] = ({ body }: Call) => {
      server.routes['GET /v1/reviews/1'] = reviewCase('1', { ...body, status: 'decided', reviewer_id: 'reviewer-1', decided_at: '2026-12-22T12:00:00Z' });
      return {};
    };
    await user.click(screen.getByRole('radio', { name: /Needs a follow-up/ }));
    await user.click(screen.getByRole('button', { name: 'Record decision' }));
    expect(await screen.findByRole('heading', { name: 'First decision: Needs a follow-up' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Record decision' })).toBeNull();
    expect(server.sent('PUT /v1/reviews/1/decision').at(-1)?.body).toEqual({ outcome: 'needs_follow_up', reason: 'Seen on the seating plan' });
  });

  it('blocks the first reviewer from the appeal and lets a second one decide', async () => {
    const appeal = { statement: 'It was my brother.', created_at: '2026-12-22T13:00:00Z', reviewer_id: null, outcome: null, reason: null, decided_at: null };
    const appealed = reviewCase('1', { status: 'appealed', outcome: 'needs_follow_up', reason: 'Phone', reviewer_id: 'reviewer-1', appeal });
    const server = fakeServer({
      'GET /v1/reviews/1': appealed,
      'PUT /v1/reviews/1/appeal-decision': ({ body }: Call) => {
        server.routes['GET /v1/reviews/1'] = { ...appealed, status: 'closed', appeal: { ...appeal, ...body, reviewer_id: 'reviewer-2' } };
        return {};
      },
    });
    window.location.hash = '/case/1';
    const first = renderAs('reviewer-1', <ReviewerWorkspace />);
    expect(await screen.findByText(/a different reviewer has to decide/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Record appeal decision' })).toBeNull();
    first.unmount();

    renderAs('reviewer-2', <ReviewerWorkspace />);
    await user.click(await screen.findByRole('button', { name: 'Record appeal decision' }));
    expect(screen.getByText('Choose an outcome.')).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Take the first decision back' }));
    await user.type(screen.getByLabelText('Reason for the appeal decision'), 'Plausible');
    await user.click(screen.getByRole('button', { name: 'Record appeal decision' }));
    await waitFor(() => expect(screen.getByText('Take the first decision back.')).toBeInTheDocument());
    expect(server.sent('PUT /v1/reviews/1/appeal-decision')[0]?.body).toEqual({ outcome: 'overturned', reason: 'Plausible' });
  });
});
