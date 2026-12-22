// Author: Animesh Kumar Dubey
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Field } from '../components/Field';
import { LoadState, Message } from '../components/Message';
import { goTo } from '../lib/useHashRoute';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { checkDraft, draftFrom, emptyDraft, newQuestion, toNewExam, type ExamDraft, type QuestionDraft } from './examDraft';
import { QuestionEditor } from './QuestionEditor';

/** A new exam, empty or filled in from an existing one. */
export function ExamEditorPage({ copyOf }: { copyOf?: string }) {
  const api = useApi();
  const start = useLoad(async () => (copyOf ? draftFrom(await api.getExam(copyOf)) : emptyDraft()), copyOf ?? '');
  return (
    <>
      <header className="page-head">
        <p><a href="#/">All exams</a></p>
        <h1>New exam</h1>
        <p className="lead">A saved draft can't be edited later, only copied, so check it before you save.</p>
      </header>
      <LoadState loading={start.loading} error={start.error} onRetry={() => void start.reload()} />
      {start.data && <ExamForm start={start.data} />}
    </>
  );
}

function ExamForm({ start }: { start: ExamDraft }) {
  const api = useApi();
  const form = useRef<HTMLFormElement>(null);
  const [draft, setDraft] = useState(start);
  // Counts presses of the save button. Before the first one nothing is marked, after it every fix shows at once.
  const [tries, setTries] = useState(0);
  const { busy, error, run } = useAction();
  const change = (changes: Partial<ExamDraft>) => setDraft((now) => ({ ...now, ...changes }));
  const errors = tries > 0 ? checkDraft(draft) : {};

  useEffect(() => {
    if (tries > 0) form.current?.querySelector<HTMLElement>('[aria-invalid]')?.focus();
  }, [tries]);

  function save(event: FormEvent) {
    event.preventDefault();
    setTries((now) => now + 1);
    if (Object.keys(checkDraft(draft)).length > 0) return;
    void run(async () => {
      await api.createExam(toNewExam(draft));
      goTo('');
    });
  }

  const changeQuestion = (key: string, changes: Partial<QuestionDraft>) => setDraft((now) => ({
    ...now,
    questions: now.questions.map((question) => (question.key === key ? { ...question, ...changes } : question)),
  }));
  const problems = Object.keys(errors).length;

  return (
    <form ref={form} className="stack" noValidate onSubmit={save}>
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
        <label className="choice">
          <input type="checkbox" role="switch" checked={draft.proctored} onChange={(event) => change({ proctored: event.target.checked })} />
          <span>
            <strong>Proctored</strong>
            <small>Students are asked about camera, microphone and typing rhythm. They may say no to each.</small>
          </span>
        </label>
      </section>

      {draft.questions.map((question, index) => (
        <QuestionEditor
          key={question.key}
          number={index + 1}
          question={question}
          errors={errors}
          onChange={(changes) => changeQuestion(question.key, changes)}
          onRemove={() => change({ questions: draft.questions.filter(({ key }) => key !== question.key) })}
        />
      ))}

      <div className="button-row">
        <button type="button" className="button" onClick={() => change({ questions: [...draft.questions, newQuestion('multiple_choice')] })}>
          Add multiple choice question
        </button>
        <button type="button" className="button" onClick={() => change({ questions: [...draft.questions, newQuestion('short_text')] })}>
          Add short text question
        </button>
      </div>
      <Message tone="error">{errors.questions ?? (problems > 0 && 'Some fields need your attention. They are marked above.')}</Message>
      <Message tone="error">{error}</Message>
      <button type="submit" className="button button-primary" disabled={busy}>Save draft</button>
    </form>
  );
}
