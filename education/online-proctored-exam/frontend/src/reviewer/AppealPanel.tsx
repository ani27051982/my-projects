// Author: Animesh Kumar Dubey
import { useState, type FormEvent } from 'react';
import type { AppealOutcome, ReviewCaseDetail } from '../api/types';
import { Field } from '../components/Field';
import { Message } from '../components/Message';
import { dateTimeText } from '../lib/format';
import { useAction } from '../lib/useAction';
import { useApi } from '../session';
import { APPEAL_WORDS } from './words';

interface Props {
  item: ReviewCaseDetail;
  viewerId: string;
  onDecided: () => Promise<void>;
}

export function AppealPanel({ item, viewerId, onDecided }: Props) {
  const { appeal } = item;
  if (!appeal) return null;
  return (
    <section className="card" aria-labelledby="appeal-title">
      <h2 id="appeal-title">The student's appeal</h2>
      <blockquote>{appeal.statement}</blockquote>
      <p className="muted">Sent {dateTimeText(appeal.created_at)}</p>
      {appeal.outcome && (
        <p>
          <strong>{APPEAL_WORDS[appeal.outcome]}.</strong> {appeal.reason}
          {appeal.reviewer_id && <span className="muted"> By {appeal.reviewer_id}</span>}
        </p>
      )}
      {!appeal.outcome && viewerId === item.reviewer_id && (
        <Message tone="warning">You made the first decision, so a different reviewer has to decide this appeal.</Message>
      )}
      {!appeal.outcome && viewerId !== item.reviewer_id && <AppealForm caseId={item.case_id} onDecided={onDecided} />}
    </section>
  );
}

function AppealForm({ caseId, onDecided }: { caseId: string; onDecided: Props['onDecided'] }) {
  const api = useApi();
  const [outcome, setOutcome] = useState<AppealOutcome | null>(null);
  const [reason, setReason] = useState('');
  const [problems, setProblems] = useState<{ outcome?: string; reason?: string }>({});
  const { busy, error, run } = useAction();

  function submit(event: FormEvent) {
    event.preventDefault();
    const found = {
      ...(outcome ? {} : { outcome: 'Choose an outcome.' }),
      ...(reason.trim() ? {} : { reason: 'Write the reason. The student reads it.' }),
    };
    setProblems(found);
    if (!outcome || Object.keys(found).length > 0) return;
    void run(async () => {
      await api.decideAppeal(caseId, outcome, reason.trim());
      await onDecided();
    });
  }

  return (
    <form className="stack" noValidate onSubmit={submit}>
      <fieldset className="choices" aria-describedby={problems.outcome ? 'appeal-outcome-error' : undefined}>
        <legend>Decide the appeal</legend>
        {(['overturned', 'upheld'] as const).map((value) => (
          <label key={value} className="choice">
            <input type="radio" name="appeal-outcome" checked={outcome === value} onChange={() => setOutcome(value)} />
            <span>{APPEAL_WORDS[value]}</span>
          </label>
        ))}
        {problems.outcome && <p id="appeal-outcome-error" className="field-error">{problems.outcome}</p>}
      </fieldset>
      <Field label="Reason for the appeal decision" error={problems.reason}>
        {(control) => <textarea {...control} rows={4} maxLength={4_000} value={reason} onChange={(event) => setReason(event.target.value)} />}
      </Field>
      <Message tone="error">{error}</Message>
      <button type="submit" className="button button-primary" disabled={busy}>Record appeal decision</button>
    </form>
  );
}
