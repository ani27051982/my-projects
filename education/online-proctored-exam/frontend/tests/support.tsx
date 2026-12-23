// Author: Animesh Kumar Dubey
import { render } from '@testing-library/react';
import type { ReactNode } from 'react';
import { vi } from 'vitest';
import type { Attempt, Exam, ExamSummary, ProctorSession } from '../src/api/types';
import { PERSONAS, personaAuth } from '../src/auth/identity';
import { SessionProvider } from '../src/session';

export interface Call {
  method: string;
  path: string;
  body: any;
  headers: Record<string, string>;
}
type Handler = (call: Call) => unknown;

export class Answer {
  constructor(readonly status: number, readonly body?: unknown) {}
}
export const refuse = (status: number, code: string, message: string) => new Answer(status, { error: { code, message } });
export const offline = (): never => { throw new TypeError('Failed to fetch'); };

/** Replaces fetch. Routes are written like `GET /v1/exams`; an unknown one answers 404. */
export function fakeServer(routes: Record<string, unknown | Handler>) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    const call: Call = {
      method: init.method ?? 'GET',
      path: String(url).replace(/^\/api/, ''),
      body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body,
      headers: (init.headers ?? {}) as Record<string, string>,
    };
    calls.push(call);
    const route = routes[`${call.method} ${call.path}`];
    const result = typeof route === 'function' ? await (route as Handler)(call) : route;
    const { status, body } = result instanceof Answer ? result
      : new Answer(result === undefined ? 404 : 200, result ?? { error: { code: 'NOT_FOUND', message: 'nothing here' } });
    return new Response(body === undefined || status === 204 ? null : JSON.stringify(body), { status });
  });
  vi.stubGlobal('fetch', fetchMock);
  return { routes, calls, sent: (route: string) => calls.filter(({ method, path }) => `${method} ${path}` === route) };
}

export function renderAs(userId: string, ui: ReactNode) {
  const identity = PERSONAS.find((persona) => persona.userId === userId)!;
  return render(<SessionProvider identity={identity} auth={personaAuth(identity)}>{ui}</SessionProvider>);
}

export const exam: Exam = {
  exam_id: 'e-1', title: 'Safe saving', description: 'Two questions', duration_minutes: 30, max_attempts: 1,
  proctored: false, status: 'published', version: 1, published_at: '2026-12-01T09:00:00Z', question_count: 2,
  opens_at: null, closes_at: null, draws: [], shuffle_questions: false, shuffle_options: false,
  questions: [
    { id: 'q-1', prompt: 'Pick one', type: 'multiple_choice', options: ['Red', 'Blue'], points: 1 },
    { id: 'q-2', prompt: 'Explain why', type: 'short_text', options: [], points: 3 },
  ],
};
export const summary: ExamSummary = {
  exam_id: 'e-1', title: 'Safe saving', description: 'Two questions', duration_minutes: 30, max_attempts: 1,
  proctored: false, question_count: 2, opens_at: null, closes_at: null, status: 'published', version: 1,
  server_time: '2026-12-22T10:00:00Z',
};

export function attemptWith(changes: Partial<Attempt> = {}): Attempt {
  return {
    attempt_id: 'a-1', exam_id: 'e-1', exam_version: 1, attempt_number: 1, student_id: 'student-1',
    status: 'in_progress', submit_reason: null, sequence: 0, answers: {},
    question_ids: ['q-1', 'q-2'], questions: exam.questions,
    created_at: '2026-12-22T10:00:00Z', expires_at: '2026-12-22T10:30:00Z', submitted_at: null,
    server_time: '2026-12-22T10:00:00Z', ...changes,
  };
}

export function sessionWith(changes: Partial<ProctorSession> = {}): ProctorSession {
  return {
    attempt_id: 'a-1', notice_version: 'n1', camera: false, microphone: false, keystrokes: false, withdrawn: false,
    active_signals: ['browser'], windows_received: 0, consented_at: '2026-12-22T10:00:00Z', ...changes,
  };
}

export const notice = {
  version: 'n1', retention_days: 30, sections: [{ title: 'What happens', text: 'Numbers only.' }],
};

/** A media stream with tracks that remember being stopped. */
export function fakeStream(kind: 'video' | 'audio') {
  const track = Object.assign(new EventTarget(), { kind, stop: vi.fn() });
  const stream = { getTracks: () => [track], getVideoTracks: () => [track], getAudioTracks: () => [track] };
  return { track, stream: stream as unknown as MediaStream };
}
