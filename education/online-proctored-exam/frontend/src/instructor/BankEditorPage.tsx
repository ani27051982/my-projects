// Author: Animesh Kumar Dubey
import type { NewQuestionBank } from '../api/types';
import { Field } from '../components/Field';
import { LoadState, Message } from '../components/Message';
import { goTo } from '../lib/useHashRoute';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { bankDraftFrom, checkBank, emptyBank, toNewBank, type BankDraft } from './examDraft';
import { QuestionList } from './QuestionList';
import { useDraftForm } from './useDraftForm';

/** A new question bank, or an existing one to change. */
export function BankEditorPage({ bankId }: { bankId?: string }) {
  const api = useApi();
  const start = useLoad(async () => (bankId ? api.getBank(bankId) : null), bankId ?? '');
  const bank = start.data;
  return (
    <>
      <header className="page-head">
        <p><a href="#/banks">All question banks</a></p>
        <h1>{bankId ? 'Edit question bank' : 'New question bank'}</h1>
        <p className="lead">Give all questions the same points, then exams can draw from them.</p>
      </header>
      <LoadState loading={start.loading} error={start.error} onRetry={() => void start.reload()} />
      {bank !== undefined && !start.error && (
        <BankForm
          start={bank ? bankDraftFrom(bank) : emptyBank()}
          onSave={(ready) => (bank ? api.replaceBank(bank.bank_id, bank.version, ready) : api.createBank(ready))}
        />
      )}
    </>
  );
}

function BankForm({ start, onSave }: { start: BankDraft; onSave: (bank: NewQuestionBank) => Promise<unknown> }) {
  const { form, draft, setDraft, change, errors, problem, busy, error, submit } = useDraftForm(
    start, checkBank, async (ready) => { await onSave(toNewBank(ready)); goTo('banks'); },
  );
  return (
    <form ref={form} className="stack" noValidate onSubmit={submit}>
      <section className="card" aria-labelledby="bank-title">
        <h2 id="bank-title">Details</h2>
        <Field label="Name" error={errors.name}>
          {(control) => <input {...control} maxLength={200} value={draft.name} onChange={(event) => change({ name: event.target.value })} />}
        </Field>
        <Field label="Description" hint="Optional. Only staff see it.">
          {(control) => (
            <textarea {...control} rows={2} maxLength={2_000} value={draft.description} onChange={(event) => change({ description: event.target.value })} />
          )}
        </Field>
      </section>
      <QuestionList
        questions={draft.questions}
        errors={errors}
        onChange={(update) => setDraft((now) => ({ ...now, questions: update(now.questions) }))}
      />
      <Message tone="error">{problem}</Message>
      <Message tone="error">{error}</Message>
      <button type="submit" className="button button-primary" disabled={busy}>Save question bank</button>
    </form>
  );
}
