// Author: Animesh Kumar Dubey
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { InstructorWorkspace } from '../src/instructor/InstructorWorkspace';
import { ReviewerWorkspace } from '../src/reviewer/ReviewerWorkspace';
import { StudentWorkspace } from '../src/student/StudentWorkspace';
import { attemptWith, exam, fakeServer, offline, renderAs, summary } from './support';

const reviewCase = {
  case_id: '1', attempt_id: 'a-1', source: 'manual', status: 'closed', score: null, reviewer_id: null, outcome: null,
  reason: null, created_at: '2026-12-22T11:00:00Z', decided_at: null, appeal: null, risk: null, session: null, timeline: [],
};
const result = { attempt_id: 'a-1', status: 'awaiting_marking', score: null, max_score: 4, questions: [] };

const student = { user: 'student-1', view: <StudentWorkspace /> };
const instructor = { user: 'instructor-1', view: <InstructorWorkspace /> };
const reviewer = { user: 'reviewer-1', view: <ReviewerWorkspace /> };

/** Every page that loads something: its address, the request that fails first, and the heading once it works. */
it.each([
  { ...student, hash: '/start/e-1', lost: 'GET /v1/exams', others: {}, answer: [summary], heading: 'Ready?' },
  {
    ...student, hash: '/room/e-1', lost: 'GET /v1/exams/e-1/attempts/current', answer: attemptWith(), heading: 'Safe saving',
    others: { 'GET /v1/exams/e-1': exam },
  },
  {
    ...student, hash: '/result/a-1', lost: 'GET /v1/attempts/a-1/result', answer: result, heading: 'Result',
    others: { 'GET /v1/exams/e-1': exam, 'GET /v1/attempts/a-1': attemptWith({ status: 'submitted' }) },
  },
  { ...instructor, hash: '/', lost: 'GET /v1/exams', others: {}, answer: [summary], heading: 'Safe saving Published' },
  { ...instructor, hash: '/new', lost: 'GET /v1/question-banks', others: {}, answer: [], heading: 'Details' },
  {
    ...instructor, hash: '/marking/e-1', lost: 'GET /v1/exams/e-1/attempts', answer: [], heading: 'Mark Safe saving',
    others: { 'GET /v1/exams/e-1': exam },
  },
  {
    ...instructor, hash: '/accommodations/e-1', lost: 'GET /v1/exams/e-1/accommodations', answer: [], heading: 'Accommodations for Safe saving',
    others: { 'GET /v1/exams/e-1': exam },
  },
  { ...reviewer, hash: '/case/1', lost: 'GET /v1/reviews/1', others: {}, answer: reviewCase, heading: 'Attempt a-1' },
])('loads $hash again when the connection is back ($user)', async ({ user, view, hash, lost, others, answer, heading }) => {
  const server = fakeServer({ ...others, [lost]: offline });
  window.location.hash = hash;
  renderAs(user, view);
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached');
  expect(screen.queryByRole('heading', { name: heading })).toBeNull();
  server.routes[lost] = answer;
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('heading', { name: heading })).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('loads the review queue again when the connection is back', async () => {
  const server = fakeServer({ 'GET /v1/reviews?status=open': offline });
  renderAs('reviewer-1', <ReviewerWorkspace />);
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached');
  server.routes['GET /v1/reviews?status=open'] = [reviewCase];
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('link', { name: 'Attempt a-1' })).toBeInTheDocument();
});
