// Author: Animesh Kumar Dubey
import type { Question, Result, ResultQuestion } from '../api/types';
import { LoadState, Message } from '../components/Message';
import { dateTimeText } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { ReviewOutcome } from './ReviewOutcome';

export function ResultPage({ attemptId, lostText }: { attemptId: string; lostText: boolean }) {
  const api = useApi();
  const page = useLoad(async () => {
    const attempt = await api.getAttempt(attemptId);
    const [result, review, exam] = await Promise.all([
      api.getResult(attemptId), api.getAttemptReview(attemptId), api.getExam(attempt.exam_id),
    ]);
    return { attempt, result, review, exam };
  }, attemptId);

  if (!page.data) return <LoadState loading={page.loading} error={page.error} onRetry={() => void page.reload()} />;
  const { attempt, result, review, exam } = page.data;
  return (
    <>
      <header className="page-head">
        <p><a href="#/">All exams</a></p>
        <h1>{exam.title}</h1>
        <p className="lead">
          {attempt.submitted_at ? `Submitted ${dateTimeText(attempt.submitted_at)}.` : 'This attempt is still open.'}{' '}
          {attempt.submit_reason === 'time_expired' && 'Time ran out, so your saved answers were submitted for you.'}
        </p>
        <p className="muted">Receipt: attempt <code>{attemptId}</code>. You find this page again under your exams.</p>
      </header>
      <Message tone="warning">
        {lostText && 'Time ran out before your last change reached the server. Your result uses the answers saved before it.'}
      </Message>
      <section className="card" aria-labelledby="result-title">
        <h2 id="result-title">Result</h2>
        <Score result={result} />
        <ol className="result-list">
          {result.questions.map((marked) => (
            <QuestionResult
              key={marked.question_id}
              question={attempt.questions?.find(({ id }) => id === marked.question_id)}
              marked={marked}
              answer={attempt.answers[marked.question_id]}
            />
          ))}
        </ol>
        <button type="button" className="button" onClick={() => void page.reload()}>Check again</button>
      </section>
      {review && <ReviewOutcome attemptId={attemptId} review={review} onAppealed={page.reload} />}
    </>
  );
}

function Score({ result }: { result: Result }) {
  if (result.status === 'final') return <p className="score">{result.score} <span>of {result.max_score} points</span></p>;
  return (
    <p>
      {result.status === 'awaiting_marking'
        ? 'Your instructor still has to mark some answers. The total appears here afterwards.'
        : 'This attempt is not submitted yet.'}
    </p>
  );
}

function QuestionResult({ question, marked, answer }: { question?: Question; marked: ResultQuestion; answer?: string }) {
  return (
    <li>
      <div>
        <strong>{question?.prompt ?? marked.question_id}</strong>
        <p className="answer-text">{answer || 'No answer'}</p>
        {marked.comment && <p className="muted">Comment: {marked.comment}</p>}
      </div>
      <span className="points">
        {marked.marked_by ? `${marked.points ?? 0} of ${marked.max_points}` : `Not marked yet, ${marked.max_points} possible`}
      </span>
    </li>
  );
}
