// Author: Animesh Kumar Dubey
import { useState, type FormEvent } from 'react';
import { ATTEMPTS_PER_PAGE } from '../api/examApi';
import type { AttemptForMarking, Question } from '../api/types';
import { Field } from '../components/Field';
import { LoadState, Message } from '../components/Message';
import { dateTimeText } from '../lib/format';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';

export function MarkingPage({ examId }: { examId: string }) {
  const api = useApi();
  const page = useLoad(async () => {
    const [exam, attempts] = await Promise.all([api.getExam(examId), api.listAttempts(examId)]);
    return { exam, attempts };
  }, examId);
  const [older, setOlder] = useState<AttemptForMarking[][]>([]);
  const { busy, error, run } = useAction();

  if (!page.data) return <LoadState loading={page.loading} error={page.error} onRetry={() => void page.reload()} />;
  const { exam } = page.data;
  const pages = [page.data.attempts, ...older];
  const attempts = pages.flat().filter(({ status }) => status === 'submitted');
  const lastPage = pages.at(-1) ?? [];
  const showOlder = () => run(async () => {
    const next = await api.listAttempts(examId, lastPage.at(-1)?.attempt_id);
    setOlder((now) => [...now, next]);
  });
  const questions = exam.questions.filter(({ type }) => type === 'short_text');
  /** Every student can have other questions. Attempts from before question banks have all of them. */
  const paperOf = ({ question_ids }: AttemptForMarking) =>
    questions.filter(({ id }) => question_ids.length === 0 || question_ids.includes(id));
  return (
    <>
      <header className="page-head">
        <p><a href="#/">All exams</a></p>
        <h1>Mark {exam.title}</h1>
        <p className="lead">Multiple choice is marked automatically. Short text answers wait for you.</p>
      </header>
      {questions.length === 0 && <p className="card empty">This exam has no short text questions.</p>}
      {questions.length > 0 && attempts.length === 0 && <p className="card empty">No attempt has been submitted yet.</p>}
      {questions.length > 0 && attempts.map((attempt) => (
        <section key={attempt.attempt_id} className="card" aria-labelledby={`attempt-${attempt.attempt_id}`}>
          <h2 id={`attempt-${attempt.attempt_id}`}>{attempt.student_id}, attempt {attempt.attempt_number}</h2>
          {attempt.submitted_at && <p className="muted">Submitted {dateTimeText(attempt.submitted_at)}</p>}
          {paperOf(attempt).map((question) => <MarkForm key={question.id} attempt={attempt} question={question} />)}
        </section>
      ))}
      {questions.length > 0 && lastPage.length === ATTEMPTS_PER_PAGE && (
        <div className="card stack">
          <p>These are the newest {pages.flat().length} attempts. There can be older ones.</p>
          <Message tone="error">{error}</Message>
          <button type="button" className="button" disabled={busy} onClick={() => void showOlder()}>Show older attempts</button>
        </div>
      )}
    </>
  );
}

function MarkForm({ attempt, question }: { attempt: AttemptForMarking; question: Question }) {
  const api = useApi();
  const earlier = attempt.marks.find(({ question_id }) => question_id === question.id);
  const [points, setPoints] = useState(earlier ? String(earlier.points) : '');
  const [comment, setComment] = useState(earlier?.comment ?? '');
  const [problem, setProblem] = useState('');
  const [saved, setSaved] = useState(Boolean(earlier));
  const { busy, error, run } = useAction();

  function save(event: FormEvent) {
    event.preventDefault();
    const value = Number(points);
    const valid = /^\d+$/.test(points.trim()) && value <= question.points;
    setProblem(valid ? '' : `Use a whole number from 0 to ${question.points}.`);
    if (!valid) return;
    void run(async () => {
      await api.saveMark(attempt.attempt_id, { question_id: question.id, points: value, comment: comment.trim() });
      setSaved(true);
    });
  }

  return (
    <form className="mark-form" noValidate onSubmit={save} aria-label={`Mark for ${attempt.student_id}: ${question.prompt}`}>
      <h3>{question.prompt}</h3>
      <blockquote className="answer-text">{attempt.answers[question.id] || 'No answer'}</blockquote>
      <div className="field-row">
        <Field label={`Points, at most ${question.points}`} error={problem}>
          {(control) => (
            <input {...control} inputMode="numeric" value={points} onChange={(event) => { setPoints(event.target.value); setSaved(false); }} />
          )}
        </Field>
        <Field label="Comment for the student">
          {(control) => (
            <textarea {...control} rows={2} maxLength={2_000} value={comment} onChange={(event) => { setComment(event.target.value); setSaved(false); }} />
          )}
        </Field>
      </div>
      <Message tone="error">{error}</Message>
      <div className="button-row">
        <button type="submit" className="button" disabled={busy}>{earlier ? 'Change mark' : 'Save mark'}</button>
        <Message tone="good">{saved && 'Marked'}</Message>
      </div>
    </form>
  );
}
