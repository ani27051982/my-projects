// Author: Animesh Kumar Dubey
import type { ExamSummary } from '../api/types';
import { LoadState, Message } from '../components/Message';
import { plural, windowText } from '../lib/format';
import { goTo } from '../lib/useHashRoute';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';

export function ExamsPage() {
  const api = useApi();
  const exams = useLoad(api.listExams, 'exams');
  return (
    <>
      <header className="page-head page-head-row">
        <div>
          <h1>Exams</h1>
          <p className="lead">Write a draft, check it, then publish it for your students.</p>
        </div>
        <div className="button-row">
          <button type="button" className="button" onClick={() => goTo('banks')}>Question banks</button>
          <button type="button" className="button button-primary" onClick={() => goTo('new')}>New exam</button>
        </div>
      </header>
      <LoadState loading={exams.loading && !exams.data} error={exams.error} onRetry={() => void exams.reload()} />
      {exams.data?.length === 0 && <p className="card empty">There are no exams yet.</p>}
      <ul className="card-list">
        {exams.data?.map((exam) => <ExamRow key={exam.exam_id} exam={exam} onChanged={exams.reload} />)}
      </ul>
    </>
  );
}

function ExamRow({ exam, onChanged }: { exam: ExamSummary; onChanged: () => Promise<void> }) {
  const api = useApi();
  const { busy, error, run } = useAction();
  const published = exam.status === 'published';
  const dates = windowText(exam.opens_at, exam.closes_at);
  const publish = () => run(async () => {
    await api.publishExam(exam.exam_id);
    await onChanged();
  });
  return (
    <li className="card exam-card">
      <div>
        <h2>{exam.title} <span className={published ? 'badge badge-on' : 'badge'}>{published ? 'Published' : 'Draft'}</span></h2>
        <p className="facts">
          <span>{plural(exam.duration_minutes, 'minute')}</span>
          <span>{plural(exam.question_count, 'question')}</span>
          <span>{plural(exam.max_attempts, 'attempt')}</span>
          <span>{exam.proctored ? 'Proctored' : 'Not proctored'}</span>
        </p>
        {dates && <p className="muted">{dates}</p>}
        <Message tone="error">{error}</Message>
      </div>
      <div className="button-row">
        {!published && (
          <button type="button" className="button button-primary" disabled={busy} onClick={() => void publish()}>Publish</button>
        )}
        {published && (
          <button type="button" className="button" onClick={() => goTo('marking', exam.exam_id)}>Mark answers</button>
        )}
        <button type="button" className="button" onClick={() => goTo('accommodations', exam.exam_id)}>Accommodations</button>
        <button type="button" className="button" onClick={() => goTo('new', exam.exam_id)}>Copy to a new draft</button>
      </div>
    </li>
  );
}
