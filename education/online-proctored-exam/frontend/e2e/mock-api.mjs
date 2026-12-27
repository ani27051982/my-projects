// Author: Animesh Kumar Dubey
// A small in-memory stand-in for the exam API, following docs/api-contracts.md. For browser tests only.
import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import { seedBanks, seedExams, seedReviews, notice, passages } from './mock-data.mjs';
import { startMockOidc } from './mock-oidc.mjs';

const PORT = Number(process.env.PORT ?? 8000);

class Refusal extends Error {
  constructor(status, code, message) {
    super(message);
    Object.assign(this, { status, code });
  }
}
const conflict = (message) => new Refusal(409, 'CONFLICT', message);
const notFound = () => new Refusal(404, 'NOT_FOUND', 'nothing with this ID');
const invalid = (message) => new Refusal(400, 'INVALID_REQUEST', message);
const forbidden = (message) => new Refusal(403, 'FORBIDDEN', message);
const now = () => new Date().toISOString();

let db;
function reset() {
  db = {
    exams: seedExams(), banks: seedBanks(), attempts: new Map(), sessions: new Map(), windows: new Map(), reviews: seedReviews(),
    accommodations: [], durationSeconds: null, unavailable: false, calls: [],
  };
}
reset();

const drawn = (exam) => exam.draws.reduce((sum, { count }) => sum + count, 0);
const summary = ({ questions, draws, published_at: _published, shuffle_questions: _mixed, shuffle_options: _options, ...exam }) => ({
  ...exam, question_count: questions.filter(({ bank_id }) => !bank_id).length + drawn({ draws }), server_time: now(),
});
const withoutSolution = ({ correct_option: _hidden, bank_id: _bank, ...question }) => question;

/** The exam's own questions, then the first ones of every bank. The real service chooses them at random. */
const paperOf = (exam) => [
  ...exam.questions.filter(({ bank_id }) => !bank_id),
  ...exam.draws.flatMap(({ bank_id, count }) => exam.questions.filter((question) => question.bank_id === bank_id).slice(0, count)),
];
const examOf = (examId) => db.exams.find(({ exam_id }) => exam_id === examId) ?? (() => { throw notFound(); })();

function show(attempt) {
  const { startKey: _key, marks: _marks, ...rest } = attempt;
  const exam = examOf(attempt.exam_id);
  const paper = attempt.question_ids.map((id) => withoutSolution(exam.questions.find((question) => question.id === id)));
  return { ...rest, questions: paper, server_time: now() };
}

function close(attempt, reason) {
  Object.assign(attempt, { status: 'submitted', submit_reason: reason, submitted_at: now() });
}

function ownAttempt(attemptId, user) {
  const attempt = db.attempts.get(attemptId);
  if (!attempt) throw notFound();
  if (user.role === 'student' && attempt.student_id !== user.id) throw forbidden('this attempt belongs to someone else');
  if (attempt.status === 'in_progress' && Date.parse(attempt.expires_at) <= Date.now()) close(attempt, 'time_expired');
  return attempt;
}

const ownAttempts = (user) => [...db.attempts.values()]
  .filter(({ student_id }) => student_id === user.id)
  .map(({ attempt_id }) => show(ownAttempt(attempt_id, user)))
  .reverse();

const current = (examId, user) => [...db.attempts.keys()]
  .map((id) => db.attempts.get(id))
  .filter(({ exam_id, student_id }) => exam_id === examId && student_id === user.id)
  .map(({ attempt_id }) => ownAttempt(attempt_id, user))
  .find(({ status }) => status === 'in_progress');

function startAttempt(examId, user) {
  const open = current(examId, user);
  if (open) return show(open);
  const exam = examOf(examId);
  if (exam.opens_at && Date.parse(exam.opens_at) > Date.now()) throw conflict('the exam has not opened yet');
  const before = [...db.attempts.values()].filter(({ exam_id, student_id }) => exam_id === examId && student_id === user.id);
  if (before.length >= exam.max_attempts) throw conflict('no attempts left');
  const seconds = db.durationSeconds ?? exam.duration_minutes * 60;
  const attempt = {
    attempt_id: `att-${randomUUID().slice(0, 8)}`, exam_id: examId, exam_version: exam.version,
    attempt_number: before.length + 1, student_id: user.id, status: 'in_progress', submit_reason: null, sequence: 0,
    answers: {}, marks: [], question_ids: paperOf(exam).map(({ id }) => id), created_at: now(), expires_at: new Date(Date.now() + seconds * 1000).toISOString(),
    submitted_at: null,
  };
  db.attempts.set(attempt.attempt_id, attempt);
  return show(attempt);
}

function saveAnswer(attemptId, user, { question_id, answer, sequence }) {
  const attempt = ownAttempt(attemptId, user);
  if (attempt.status !== 'in_progress') throw conflict('exam time is over');
  const question = examOf(attempt.exam_id).questions.find(({ id }) => id === question_id);
  if (!question) throw invalid('question does not belong to this exam');
  if (question.type === 'multiple_choice' && !question.options.includes(answer)) throw invalid('answer is not one of the options');
  if (sequence === attempt.sequence && attempt.answers[question_id] === answer) return show(attempt);
  if (!(sequence > attempt.sequence)) throw conflict('stale sequence');
  attempt.answers[question_id] = answer;
  attempt.sequence = sequence;
  return show(attempt);
}

function result(attemptId, user) {
  const attempt = ownAttempt(attemptId, user);
  const questions = examOf(attempt.exam_id).questions.filter(({ id }) => attempt.question_ids.includes(id)).map(({ id, type, points, correct_option }) => {
    const mark = attempt.marks.find(({ question_id }) => question_id === id);
    if (type === 'multiple_choice') {
      const right = attempt.answers[id] === correct_option;
      return { question_id: id, points: right ? points : 0, max_points: points, marked_by: 'auto', comment: null };
    }
    return { question_id: id, points: mark?.points ?? null, max_points: points, marked_by: mark ? 'instructor' : null, comment: mark?.comment ?? null };
  });
  const open = questions.some(({ marked_by }) => !marked_by);
  const status = attempt.status === 'in_progress' ? 'in_progress' : open ? 'awaiting_marking' : 'final';
  const sum = (field) => questions.reduce((total, question) => total + (question[field] ?? 0), 0);
  return { attempt_id: attemptId, status, score: status === 'final' ? sum('points') : null, max_score: sum('max_points'), questions };
}

function consent(attemptId, user, choices) {
  const attempt = ownAttempt(attemptId, user);
  const off = db.accommodations.find(({ exam_id, student_id }) => exam_id === attempt.exam_id && student_id === user.id)?.disabled_signals ?? [];
  const optional = ['camera', 'microphone', 'keystrokes'].filter((signal) => choices[signal] && !off.includes(signal));
  const session = {
    attempt_id: attemptId, ...choices, withdrawn: false, active_signals: ['browser', ...optional], windows_received: 0,
    consented_at: now(),
  };
  db.sessions.set(attemptId, session);
  return session;
}

function withdraw(attemptId) {
  const session = db.sessions.get(attemptId);
  if (!session) throw notFound();
  Object.assign(session, { withdrawn: true, active_signals: ['browser'] });
  return session;
}

function receiveWindow(attemptId, user, measured) {
  ownAttempt(attemptId, user);
  const session = db.sessions.get(attemptId);
  if (!session) throw conflict('no proctoring session');
  const windows = db.windows.get(attemptId) ?? [];
  if (!windows.some(({ sequence }) => sequence === measured.sequence)) windows.push(measured);
  db.windows.set(attemptId, windows);
  session.windows_received = Math.max(session.windows_received, measured.sequence);
  return { active_signals: session.active_signals };
}

const caseOf = (caseId) => db.reviews.find(({ case_id }) => case_id === caseId) ?? (() => { throw notFound(); })();
const listed = ({ risk: _risk, session: _session, timeline: _timeline, ...item }) => item;
/** The attempts of the invented cases are not in the list. They ended long ago. */
const attemptStatus = ({ attempt_id }) => db.attempts.get(attempt_id)?.status ?? 'submitted';

function openCase({ attempt_id }) {
  const attempt = db.attempts.get(attempt_id);
  if (!attempt) throw notFound();
  const item = {
    case_id: `case-${randomUUID().slice(0, 8)}`, attempt_id, source: 'manual', status: 'open', score: null, reviewer_id: null,
    outcome: null, reason: null, created_at: now(), decided_at: null, appeal: null,
    risk: null, session: db.sessions.get(attempt_id) ?? null, timeline: db.windows.get(attempt_id) ?? [],
  };
  db.reviews.push(item);
  return item;
}

function decide(caseId, user, body) {
  const item = caseOf(caseId);
  if (item.status !== 'open') throw conflict('already decided');
  if (attemptStatus(item) === 'in_progress') throw conflict('the exam is still running; decide when it has been submitted');
  return Object.assign(item, { ...body, status: 'decided', reviewer_id: user.id, decided_at: now() });
}

function decideAppeal(caseId, user, body) {
  const item = caseOf(caseId);
  if (item.reviewer_id === user.id) throw forbidden('a different reviewer has to decide the appeal');
  Object.assign(item.appeal, { ...body, reviewer_id: user.id, decided_at: now() });
  return Object.assign(item, { status: 'closed' });
}

function appeal(attemptId, { statement }) {
  const item = db.reviews.find(({ attempt_id }) => attempt_id === attemptId) ?? (() => { throw notFound(); })();
  item.appeal = { statement, created_at: now(), reviewer_id: null, outcome: null, reason: null, decided_at: null };
  item.status = 'appealed';
  return studentReview(attemptId);
}

function studentReview(attemptId) {
  const item = db.reviews.find(({ attempt_id }) => attempt_id === attemptId);
  if (!item) throw notFound();
  const { reviewer_id: _hidden, ...own } = item.appeal ?? {};
  return { status: item.status, outcome: item.outcome, reason: item.reason, decided_at: item.decided_at, appeal: item.appeal && own };
}

function createExam(body) {
  const exam = { ...body, exam_id: `exam-${randomUUID().slice(0, 8)}`, status: 'draft', version: 1, published_at: null };
  db.exams.push(exam);
  return exam;
}

const bankOf = (bankId) => db.banks.find(({ bank_id }) => bank_id === bankId) ?? (() => { throw notFound(); })();

function bankSummary({ questions, ...bank }) {
  const [first, ...others] = questions.map(({ points }) => points);
  return { ...bank, question_count: questions.length, points: others.every((points) => points === first) ? first : null };
}

function createBank(body) {
  const bank = { ...body, bank_id: `bank-${randomUUID().slice(0, 8)}`, version: 1, updated_at: now() };
  db.banks.push(bank);
  return bank;
}

function replaceBank(bankId, { version, ...body }) {
  const bank = bankOf(bankId);
  if (version !== bank.version) throw conflict('somebody else changed this bank');
  return Object.assign(bank, body, { version: bank.version + 1, updated_at: now() });
}

function deleteBank(bankId) {
  bankOf(bankId);
  db.banks = db.banks.filter(({ bank_id }) => bank_id !== bankId);
}

/** Copies the banks' questions, so that a later change to a bank does not reach the exam. */
function publish(examId) {
  const exam = examOf(examId);
  const copies = exam.draws.flatMap(({ bank_id }) => bankOf(bank_id).questions.map((question) => ({ ...question, id: `${bank_id}_${question.id}`, bank_id })));
  return Object.assign(exam, { questions: [...exam.questions, ...copies], status: 'published', published_at: now() });
}

function visibleExam(examId, user) {
  const exam = examOf(examId);
  if (user.role !== 'student') return exam;
  return { ...exam, questions: [], draws: [] };
}

function saveAccommodation(examId, studentId, body) {
  const saved = { exam_id: examId, student_id: studentId, ...body };
  db.accommodations = [...db.accommodations.filter((item) => item.student_id !== studentId || item.exam_id !== examId), saved];
  // Both also count for an attempt that is open now. Time is only added, and signals are only switched off.
  const open = current(examId, { id: studentId, role: 'student' });
  if (open) {
    const minutes = (examOf(examId).duration_minutes * (100 + (body.extra_time_percent ?? 0))) / 100;
    const expires = Math.max(Date.parse(open.expires_at), Date.parse(open.created_at) + minutes * 60_000);
    open.expires_at = new Date(expires).toISOString();
    const session = db.sessions.get(open.attempt_id);
    if (session) session.active_signals = session.active_signals.filter((signal) => !body.disabled_signals?.includes(signal));
  }
  return saved;
}

function mark(attemptId, body) {
  const attempt = db.attempts.get(attemptId) ?? (() => { throw notFound(); })();
  attempt.marks = [...attempt.marks.filter(({ question_id }) => question_id !== body.question_id), { ...body, marked_by: 'instructor' }];
  return result(attemptId, { role: 'instructor' });
}

/** Up to 500, newest first, from the one that follows `after`. */
function attemptsOf(examId, after) {
  const all = [...db.attempts.values()].filter(({ exam_id }) => exam_id === examId).reverse();
  const from = after ? all.findIndex(({ attempt_id }) => attempt_id === after) + 1 : 0;
  if (after && from === 0) throw notFound();
  return all.slice(from, from + 500).map((attempt) => ({ ...show(attempt), marks: attempt.marks }));
}

const EVERYONE = ['student', 'instructor', 'reviewer', 'admin'];
const STAFF = ['instructor', 'admin'];
const REVIEWERS = ['reviewer', 'admin'];
const STUDENT = ['student'];

const routes = [
  ['GET', '/v1/exams', EVERYONE, ({ user }) => db.exams.filter(({ status }) => user.role !== 'student' || status === 'published').map(summary)],
  ['POST', '/v1/exams', STAFF, ({ body }) => createExam(body), 201],
  ['GET', '/v1/exams/:id', EVERYONE, ({ id, user }) => visibleExam(id, user)],
  ['POST', '/v1/exams/:id/publish', STAFF, ({ id }) => publish(id)],
  ['GET', '/v1/question-banks', STAFF, () => db.banks.map(bankSummary)],
  ['POST', '/v1/question-banks', STAFF, ({ body }) => createBank(body), 201],
  ['GET', '/v1/question-banks/:id', STAFF, ({ id }) => bankOf(id)],
  ['PUT', '/v1/question-banks/:id', STAFF, ({ id, body }) => replaceBank(id, body)],
  ['DELETE', '/v1/question-banks/:id', STAFF, ({ id }) => deleteBank(id), 204],
  ['GET', '/v1/exams/:id/attempts', STAFF, ({ id, query }) => attemptsOf(id, query.get('after'))],
  ['POST', '/v1/exams/:id/attempts', STUDENT, ({ id, user }) => startAttempt(id, user), 201],
  ['GET', '/v1/exams/:id/attempts/current', STUDENT, ({ id, user }) => show(current(id, user) ?? (() => { throw notFound(); })())],
  ['GET', '/v1/exams/:id/accommodations', STAFF, ({ id }) => db.accommodations.filter(({ exam_id }) => exam_id === id)],
  ['PUT', '/v1/exams/:id/accommodations/:other', STAFF, ({ id, other, body }) => saveAccommodation(id, other, body)],
  ['GET', '/v1/attempts', STUDENT, ({ user }) => ownAttempts(user)],
  ['GET', '/v1/attempts/:id', STUDENT, ({ id, user }) => show(ownAttempt(id, user))],
  ['PUT', '/v1/attempts/:id/answers', STUDENT, ({ id, user, body }) => saveAnswer(id, user, body)],
  ['POST', '/v1/attempts/:id/submit', STUDENT, ({ id, user }) => {
    const attempt = ownAttempt(id, user);
    if (attempt.status === 'in_progress') close(attempt, 'student');
    return show(attempt);
  }],
  ['GET', '/v1/attempts/:id/result', STUDENT, ({ id, user }) => result(id, user)],
  ['PUT', '/v1/attempts/:id/marks', STAFF, ({ id, body }) => mark(id, body)],
  ['GET', '/v1/proctoring/notice', EVERYONE, () => notice],
  ['PUT', '/v1/attempts/:id/proctor/consent', STUDENT, ({ id, user, body }) => consent(id, user, body)],
  ['DELETE', '/v1/attempts/:id/proctor/consent', STUDENT, ({ id }) => withdraw(id)],
  ['GET', '/v1/attempts/:id/proctor', STUDENT, ({ id }) => db.sessions.get(id) ?? (() => { throw notFound(); })()],
  ['POST', '/v1/attempts/:id/proctor/windows', STUDENT, ({ id, user, body }) => receiveWindow(id, user, body), 202],
  ['GET', '/v1/reviews', REVIEWERS, ({ query }) => db.reviews
    .filter(({ status }) => !query.get('status') || status === query.get('status'))
    .sort((a, b) => (b.score ?? 0) - (a.score ?? 0)).map(listed)],
  ['POST', '/v1/reviews', REVIEWERS, ({ body }) => listed(openCase(body)), 201],
  ['GET', '/v1/reviews/:id', REVIEWERS, ({ id }) => ({ ...caseOf(id), attempt_status: attemptStatus(caseOf(id)) })],
  ['PUT', '/v1/reviews/:id/decision', REVIEWERS, ({ id, user, body }) => listed(decide(id, user, body))],
  ['PUT', '/v1/reviews/:id/appeal-decision', REVIEWERS, ({ id, user, body }) => listed(decideAppeal(id, user, body))],
  ['GET', '/v1/attempts/:id/review', STUDENT, ({ id }) => studentReview(id)],
  ['POST', '/v1/attempts/:id/appeal', STUDENT, ({ id, body }) => appeal(id, body), 201],
  ['GET', '/v1/policies/search', REVIEWERS, ({ query }) => ({ passages: query.get('q')?.includes('nothing') ? [] : passages })],
];

function match(method, path) {
  const parts = path.split('/');
  for (const [verb, pattern, roles, handle, status = 200] of routes) {
    const wanted = pattern.split('/');
    if (verb !== method || wanted.length !== parts.length) continue;
    const params = {};
    const fits = wanted.every((part, index) => {
      if (!part.startsWith(':')) return part === parts[index];
      params[part.slice(1)] = decodeURIComponent(parts[index]);
      return true;
    });
    if (fits) return { roles, handle, status, params };
  }
  throw notFound();
}

/** Test controls, on the mock's own port only. */
function control(path, body) {
  if (path === '/__mock/reset') reset();
  if (path === '/__mock/set') Object.assign(db, body);
  if (path === '/__mock/bump') db.attempts.get(body.attempt_id).sequence = body.sequence;
  return { exams: db.exams, attempts: [...db.attempts.values()], windows: Object.fromEntries(db.windows), sessions: Object.fromEntries(db.sessions), calls: db.calls };
}

function userOf(headers) {
  const bearer = headers.authorization?.split(' ')[1];
  if (bearer) {
    const claims = JSON.parse(Buffer.from(bearer.split('.')[1], 'base64url').toString());
    return { id: claims.sub, role: claims.role };
  }
  if (!headers['x-user-id'] || !headers['x-tenant-id']) throw invalid('identity headers are missing');
  return { id: headers['x-user-id'], role: headers['x-user-role'] };
}

async function readBody(request) {
  let text = '';
  for await (const chunk of request) text += chunk;
  return text ? JSON.parse(text) : undefined;
}

createServer(async (request, response) => {
  const url = new URL(request.url, 'http://mock');
  const send = (status, body) => {
    response.writeHead(status, { 'Content-Type': 'application/json' });
    response.end(body === undefined ? '' : JSON.stringify(body));
  };
  try {
    const body = await readBody(request);
    if (url.pathname.startsWith('/__mock/')) return send(200, control(url.pathname, body));
    db.calls.push({ method: request.method, path: url.pathname, headers: Object.keys(request.headers) });
    if (db.unavailable) return send(503);
    const { roles, handle, status, params } = match(request.method, url.pathname.replace(/^\/api/, ''));
    const user = userOf(request.headers);
    if (!roles.includes(user.role)) throw forbidden('this role may not do that');
    send(status, handle({ ...params, user, body, query: url.searchParams }));
  } catch (error) {
    send(error.status ?? 500, { error: { code: error.code ?? 'INTERNAL', message: error.message }, timestamp: now() });
  }
}).listen(PORT, () => console.log(`Mock exam API on ${PORT}`));

startMockOidc(Number(process.env.OIDC_PORT ?? 9000));
