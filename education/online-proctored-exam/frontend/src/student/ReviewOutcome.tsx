// Author: Animesh Kumar Dubey
import { useState, type FormEvent } from 'react';
import type { StudentReview } from '../api/types';
import { Field } from '../components/Field';
import { Message } from '../components/Message';
import { dateTimeText } from '../lib/format';
import { useAction } from '../lib/useAction';
import { useApi } from '../session';

const OUTCOMES = {
  no_action: 'A reviewer looked at this attempt. No action is needed.',
  needs_follow_up: 'A reviewer looked at this attempt and wants to follow up with you.',
  confirmed_violation: 'A reviewer decided that an exam rule was broken.',
} as const;
const APPEAL_OUTCOMES = {
  upheld: 'A second reviewer kept the decision.',
  overturned: 'A second reviewer took the decision back.',
} as const;

const SHORTEST = 20;
const LONGEST = 4_000;

interface Props {
  attemptId: string;
  review: StudentReview;
  onAppealed: () => Promise<void>;
}

export function ReviewOutcome({ attemptId, review, onAppealed }: Props) {
  const { outcome, appeal } = review;
  return (
    <section className="card" aria-labelledby="review-title">
      <h2 id="review-title">Review</h2>
      {!outcome && <p>A person is looking at this attempt. That alone says nothing about you. You will see the outcome here.</p>}
      {outcome && (
        <>
          <p>{OUTCOMES[outcome]}</p>
          <p><strong>Reason given:</strong> {review.reason}</p>
          {review.decided_at && <p className="muted">Decided {dateTimeText(review.decided_at)}.</p>}
        </>
      )}
      {appeal && (
        <div className="quoted">
          <h3>Your appeal</h3>
          <p>{appeal.statement}</p>
          <p>
            {appeal.outcome
              ? <>{APPEAL_OUTCOMES[appeal.outcome]} <strong>Reason given:</strong> {appeal.reason}</>
              : 'A second reviewer, not the first one, will decide.'}
          </p>
        </div>
      )}
      {outcome && outcome !== 'no_action' && !appeal && <AppealForm attemptId={attemptId} onAppealed={onAppealed} />}
    </section>
  );
}

function AppealForm({ attemptId, onAppealed }: Pick<Props, 'attemptId' | 'onAppealed'>) {
  const api = useApi();
  const [statement, setStatement] = useState('');
  const [problem, setProblem] = useState('');
  const { busy, error, run } = useAction();

  function send(event: FormEvent) {
    event.preventDefault();
    const text = statement.trim();
    if (text.length < SHORTEST) return setProblem(`Write at least ${SHORTEST} characters.`);
    setProblem('');
    void run(async () => {
      await api.appeal(attemptId, text);
      await onAppealed();
    });
  }

  return (
    <form className="stack" onSubmit={send}>
      <h3>Do you disagree?</h3>
      <Field
        label="Your side of it"
        hint="A different reviewer reads this together with the case. You can appeal once."
        error={problem}
      >
        {(control) => (
          <textarea {...control} rows={5} maxLength={LONGEST} value={statement} onChange={(event) => setStatement(event.target.value)} />
        )}
      </Field>
      <Message tone="error">{error}</Message>
      <button type="submit" className="button button-primary" disabled={busy}>Send appeal</button>
    </form>
  );
}
