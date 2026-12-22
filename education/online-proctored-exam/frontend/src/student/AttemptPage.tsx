// Author: Animesh Kumar Dubey
import type { Attempt } from '../api/types';
import { LoadState } from '../components/Message';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { AttemptRoom } from './AttemptRoom';

interface Props {
  examId: string;
  onSubmitted: (attempt: Attempt, lostText: boolean) => void;
}

/** Finds the open attempt again after a refresh. */
export function AttemptPage({ examId, onSubmitted }: Props) {
  const api = useApi();
  const room = useLoad(async () => {
    const [exam, attempt] = await Promise.all([api.getExam(examId), api.currentAttempt(examId)]);
    return { exam, attempt };
  }, examId);

  if (!room.data) return <LoadState loading={room.loading} error={room.error} onRetry={() => void room.reload()} />;
  const { exam, attempt } = room.data;
  if (!attempt) {
    return (
      <section className="card">
        <h1>No open attempt</h1>
        <p>This attempt has ended or was never started. If time ran out, the answers you saved were submitted for you.</p>
        <p><a href="#/">Go to your exams and results</a></p>
      </section>
    );
  }
  return <AttemptRoom key={attempt.attempt_id} exam={exam} initial={attempt} onSubmitted={onSubmitted} />;
}
