// Author: Animesh Kumar Dubey
import type { Attempt, ExamSummary } from '../api/types';
import { LoadState } from '../components/Message';
import { dateTimeText, plural, windowText } from '../lib/format';
import { goTo } from '../lib/useHashRoute';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { useStartWindow } from './useStartWindow';

/** The server closes an attempt a few seconds after its time is over, so the deadline counts too. */
const isOpen = ({ status, expires_at, server_time }: Attempt) =>
  status === 'in_progress' && Date.parse(expires_at) > Date.parse(server_time);

export function ExamList() {
  const api = useApi();
  const page = useLoad(async () => {
    const [exams, attempts] = await Promise.all([api.listExams(), api.listOwnAttempts()]);
    return { exams, attempts };
  }, 'exams');
  const { exams = [], attempts = [] } = page.data ?? {};
  const finished = attempts.filter((attempt) => !isOpen(attempt));

  return (
    <>
      <header className="page-head">
        <h1>Your exams</h1>
        <p className="lead">Your answers are saved while you type. If you lose your connection, keep writing.</p>
      </header>
      <LoadState loading={page.loading && !page.data} error={page.error} onRetry={() => void page.reload()} />
      {page.data && exams.length === 0 && <p className="card empty">No exam is open for you right now.</p>}
      <ul className="card-list">
        {exams.map((exam) => (
          <ExamCard key={exam.exam_id} exam={exam} attempts={attempts.filter(({ exam_id }) => exam_id === exam.exam_id)} />
        ))}
      </ul>
      {finished.length > 0 && <Results exams={exams} attempts={finished} />}
    </>
  );
}

function attemptsText(allowed: number, used: number, open: boolean): string {
  if (open) return `Attempt ${used} of ${allowed}`;
  return allowed > used ? `${allowed - used} of ${plural(allowed, 'attempt')} left` : 'No attempts left';
}

function ExamCard({ exam, attempts }: { exam: ExamSummary; attempts: readonly Attempt[] }) {
  const open = attempts.some(isOpen);
  const left = exam.max_attempts > attempts.length;
  const window = useStartWindow(exam);
  const dates = windowText(exam.opens_at, exam.closes_at);
  return (
    <li className="card exam-card">
      <div>
        <h2>{exam.title}</h2>
        {exam.description && <p>{exam.description}</p>}
        <p className="facts">
          <span>{plural(exam.duration_minutes, 'minute')}</span>
          <span>{plural(exam.question_count, 'question')}</span>
          <span>{attemptsText(exam.max_attempts, attempts.length, open)}</span>
          {exam.proctored && <span>Proctored</span>}
        </p>
        {dates && <p className="muted">{dates}</p>}
        {open && <p className="open-note">Your attempt is open and the timer is running.</p>}
      </div>
      {open && <button type="button" className="button button-primary" onClick={() => goTo('room', exam.exam_id)}>Continue</button>}
      {!open && left && window === 'early' && <span className="badge">Not open yet</span>}
      {!open && left && window === 'late' && <span className="badge">Closed</span>}
      {!open && left && window === 'open' && (
        <button type="button" className="button button-primary" onClick={() => goTo('start', exam.exam_id)}>Get ready</button>
      )}
    </li>
  );
}

function Results({ exams, attempts }: { exams: readonly ExamSummary[]; attempts: readonly Attempt[] }) {
  const titleOf = (examId: string) => exams.find(({ exam_id }) => exam_id === examId)?.title ?? 'Earlier exam';
  return (
    <section className="card" aria-labelledby="results-title">
      <h2 id="results-title">Results and reviews</h2>
      <ul className="plain-list result-links">
        {attempts.map(({ attempt_id, exam_id, attempt_number, submitted_at }) => (
          <li key={attempt_id}>
            <a href={`#/result/${encodeURIComponent(attempt_id)}`}>{titleOf(exam_id)}, attempt {attempt_number}</a>
            <span className="muted">{submitted_at ? `Submitted ${dateTimeText(submitted_at)}` : 'Time is over, being submitted'}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
