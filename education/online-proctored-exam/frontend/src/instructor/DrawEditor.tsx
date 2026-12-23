// Author: Animesh Kumar Dubey
import type { QuestionBankSummary } from '../api/types';
import { Field } from '../components/Field';
import { plural } from '../lib/format';
import { newDraw, type DraftErrors, type DrawDraft } from './examDraft';

interface Props {
  banks: readonly QuestionBankSummary[];
  draws: readonly DrawDraft[];
  errors: DraftErrors;
  onChange: (update: (draws: readonly DrawDraft[]) => DrawDraft[]) => void;
}

/** Which question banks the exam draws from, and how many questions each student gets of each. */
export function DrawEditor({ banks, draws, errors, onChange }: Props) {
  const changeOne = (key: string, changes: Partial<DrawDraft>) =>
    onChange((now) => now.map((draw) => (draw.key === key ? { ...draw, ...changes } : draw)));
  return (
    <section className="card" aria-labelledby="draws-title">
      <h2 id="draws-title">From question banks</h2>
      <p className="hint">
        Every student gets a different selection with the same number of points. Publishing copies the questions, so a
        later change to a bank doesn't reach this exam.
      </p>
      {banks.length === 0 && <p>You have no question banks yet. <a href="#/bank">Write one</a></p>}
      {draws.map((draw, index) => (
        <div key={draw.key} className="field-row" role="group" aria-label={`Selection ${index + 1}`}>
          <Field label="Question bank" error={errors[`${draw.key}.bank`]}>
            {(control) => (
              <select {...control} value={draw.bankId} onChange={(event) => changeOne(draw.key, { bankId: event.target.value })}>
                <option value="">Choose one</option>
                {banks.map((bank) => (
                  <option key={bank.bank_id} value={bank.bank_id}>{bank.name} ({plural(bank.question_count, 'question')})</option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Questions per student" error={errors[`${draw.key}.count`]}>
            {(control) => (
              <input {...control} inputMode="numeric" value={draw.count} onChange={(event) => changeOne(draw.key, { count: event.target.value })} />
            )}
          </Field>
          <button type="button" className="button button-small" onClick={() => onChange((now) => now.filter(({ key }) => key !== draw.key))}>
            Remove selection {index + 1}
          </button>
        </div>
      ))}
      {banks.length > draws.length && (
        <div className="button-row">
          <button type="button" className="button" onClick={() => onChange((now) => [...now, newDraw()])}>Draw from a question bank</button>
        </div>
      )}
    </section>
  );
}
