// Author: Animesh Kumar Dubey
import type { QuestionBankSummary } from '../api/types';
import { Field } from '../components/Field';
import { LoadState, Message } from '../components/Message';
import { Switch } from '../components/Switch';
import { goTo } from '../lib/useHashRoute';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { DrawEditor } from './DrawEditor';
import { checkDraft, draftFrom, emptyDraft, toNewExam, type ExamDraft } from './examDraft';
import { QuestionList } from './QuestionList';
import { useDraftForm } from './useDraftForm';

/** A new exam, empty or filled in from an existing one. */
export function ExamEditorPage({ copyOf }: { copyOf?: string }) {
  const api = useApi();
  const start = useLoad(async () => {
    const [banks, source] = await Promise.all([api.listBanks(), copyOf ? api.getExam(copyOf) : null]);
    return { banks, draft: source ? draftFrom(source) : emptyDraft() };
  }, copyOf ?? '');
  return (
    <>
      <header className="page-head">
        <p><a href="#/">All exams</a></p>
        <h1>New exam</h1>
        <p className="lead">A saved draft can't be edited later, only copied, so check it before you save.</p>
      </header>
      <LoadState loading={start.loading} error={start.error} onRetry={() => void start.reload()} />
      {start.data && <ExamForm start={start.data.draft} banks={start.data.banks} />}
    </>
  );
}

function ExamForm({ start, banks }: { start: ExamDraft; banks: readonly QuestionBankSummary[] }) {
  const api = useApi();
  const { form, draft, setDraft, change, errors, problem, busy, error, submit } = useDraftForm(
    start,
    (now) => checkDraft(now, banks),
    async (ready) => { await api.createExam(toNewExam(ready)); goTo(''); },
  );

  return (
    <form ref={form} className="stack" noValidate onSubmit={submit}>
      <section className="card" aria-labelledby="details-title">
        <h2 id="details-title">Details</h2>
        <Field label="Title" error={errors.title}>
          {(control) => <input {...control} maxLength={200} value={draft.title} onChange={(event) => change({ title: event.target.value })} />}
        </Field>
        <Field label="Description" hint="Optional. Students see it in their exam list.">
          {(control) => (
            <textarea {...control} rows={2} maxLength={2_000} value={draft.description} onChange={(event) => change({ description: event.target.value })} />
          )}
        </Field>
        <div className="field-row">
          <Field label="Duration in minutes" error={errors.duration}>
            {(control) => (
              <input {...control} inputMode="numeric" value={draft.duration} onChange={(event) => change({ duration: event.target.value })} />
            )}
          </Field>
          <Field label="Attempts per student" error={errors.attempts}>
            {(control) => (
              <input {...control} inputMode="numeric" value={draft.attempts} onChange={(event) => change({ attempts: event.target.value })} />
            )}
          </Field>
        </div>
        <div className="field-row">
          <Field label="Can be started from" hint="Optional. Your own time zone.">
            {(control) => <input {...control} type="datetime-local" value={draft.opens} onChange={(event) => change({ opens: event.target.value })} />}
          </Field>
          <Field label="Last moment to start" hint="Optional. Who starts in time gets the whole time." error={errors.closes}>
            {(control) => <input {...control} type="datetime-local" value={draft.closes} onChange={(event) => change({ closes: event.target.value })} />}
          </Field>
        </div>
        <Switch checked={draft.proctored} onChange={(proctored) => change({ proctored })} label="Proctored">
          Students are asked about camera, microphone and typing rhythm. They may say no to each.
        </Switch>
        <Switch checked={draft.shuffleQuestions} onChange={(shuffleQuestions) => change({ shuffleQuestions })} label="Mix the questions">
          Every student gets them in another order.
        </Switch>
        <Switch checked={draft.shuffleOptions} onChange={(shuffleOptions) => change({ shuffleOptions })} label="Mix the options">
          Leave this off when an option says "all of the above".
        </Switch>
      </section>

      <DrawEditor banks={banks} draws={draft.draws} errors={errors} onChange={(update) => setDraft((now) => ({ ...now, draws: update(now.draws) }))} />
      <QuestionList
        questions={draft.questions}
        errors={errors}
        onChange={(update) => setDraft((now) => ({ ...now, questions: update(now.questions) }))}
      />
      <Message tone="error">{problem}</Message>
      <Message tone="error">{error}</Message>
      <button type="submit" className="button button-primary" disabled={busy}>Save draft</button>
    </form>
  );
}
