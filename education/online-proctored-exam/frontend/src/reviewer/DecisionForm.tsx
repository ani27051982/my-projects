// Author: Animesh Kumar Dubey
import { useState, type FormEvent } from 'react';
import type { Outcome } from '../api/types';
import { Dialog } from '../components/Dialog';
import { Field } from '../components/Field';
import { Message } from '../components/Message';
import { useAction } from '../lib/useAction';
import { useApi } from '../session';
import type { DecisionDraft } from './ReviewerWorkspace';

const CHOICES: { outcome: Outcome; label: string; detail: string }[] = [
  { outcome: 'no_action', label: 'No action', detail: 'Nothing here needs more attention.' },
  { outcome: 'needs_follow_up', label: 'Needs a follow-up', detail: 'Talk to the student or the instructor first.' },
  { outcome: 'confirmed_violation', label: 'An exam rule was broken', detail: 'Only with evidence beyond the score.' },
];

interface Props {
  caseId: string;
  draft: DecisionDraft;
  onDraft: (draft: DecisionDraft) => void;
  onDecided: () => Promise<void>;
}

export function DecisionForm({ caseId, draft, onDraft, onDecided }: Props) {
  const api = useApi();
  const [problems, setProblems] = useState<{ outcome?: string; reason?: string }>({});
  const [confirming, setConfirming] = useState(false);
  const { busy, error, run } = useAction();

  const record = (outcome: Outcome) => run(async () => {
    await api.decide(caseId, outcome, draft.reason.trim());
    await onDecided();
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    const found = {
      ...(draft.outcome ? {} : { outcome: 'Choose an outcome.' }),
      ...(draft.reason.trim() ? {} : { reason: 'Write the reason. The student reads it.' }),
    };
    setProblems(found);
    if (!draft.outcome || Object.keys(found).length > 0) return;
    if (draft.outcome === 'confirmed_violation') setConfirming(true);
    else void record(draft.outcome);
  }

  return (
    <form className="card stack" noValidate aria-labelledby="decision-title" onSubmit={submit}>
      <h2 id="decision-title">Your decision</h2>
      <fieldset className="choices" aria-describedby={problems.outcome ? 'outcome-error' : undefined}>
        <legend>Outcome</legend>
        {CHOICES.map(({ outcome, label, detail }) => (
          <label key={outcome} className="choice">
            <input type="radio" name="outcome" checked={draft.outcome === outcome} onChange={() => onDraft({ ...draft, outcome })} />
            <span><strong>{label}</strong><small>{detail}</small></span>
          </label>
        ))}
        {problems.outcome && <p id="outcome-error" className="field-error">{problems.outcome}</p>}
      </fieldset>
      <Field label="Reason for this case" hint="The student sees this text and can appeal. You can decide once." error={problems.reason}>
        {(control) => (
          <textarea {...control} rows={4} maxLength={4_000} value={draft.reason} onChange={(event) => onDraft({ ...draft, reason: event.target.value })} />
        )}
      </Field>
      <Message tone="error">{error}</Message>
      <button type="submit" className="button button-primary" disabled={busy}>Record decision</button>

      {confirming && (
        <Dialog title="Record that a rule was broken?" onClose={() => setConfirming(false)}>
          <p>This can have serious results for the student and can't be changed, only appealed.</p>
          <p>Is there evidence beyond the score, and did you look at what makes the signals uncertain?</p>
          <div className="button-row">
            <button type="button" className="button" onClick={() => setConfirming(false)}>Go back</button>
            <button
              type="button"
              className="button button-primary"
              disabled={busy}
              onClick={() => { setConfirming(false); void record('confirmed_violation'); }}
            >
              Yes, record it
            </button>
          </div>
        </Dialog>
      )}
    </form>
  );
}
