// Author: Animesh Kumar Dubey
import { useState, type FormEvent } from 'react';
import type { Accommodation, OptionalSignal } from '../api/types';
import { Field } from '../components/Field';
import { LoadState, Message } from '../components/Message';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { OPTIONAL_SIGNALS, SIGNAL_NAMES } from '../proctoring/signals';
import { useApi } from '../session';

export function AccommodationsPage({ examId }: { examId: string }) {
  const api = useApi();
  const page = useLoad(async () => {
    const [exam, list] = await Promise.all([api.getExam(examId), api.listAccommodations(examId)]);
    return { exam, list };
  }, examId);

  if (!page.data) return <LoadState loading={page.loading} error={page.error} onRetry={() => void page.reload()} />;
  const { exam, list } = page.data;
  return (
    <>
      <header className="page-head">
        <p><a href="#/">All exams</a></p>
        <h1>Accommodations for {exam.title}</h1>
        <p className="lead">Record what the student gets. Don't write down why, and don't ask for it here.</p>
        <p>
          In an exam that is already running, extra time and a switched-off signal count at once. Time is never taken
          away again there, and a signal is measured again only when the student agrees to it once more.
        </p>
      </header>
      <AccommodationForm examId={examId} onSaved={page.reload} />
      <section className="card" aria-labelledby="list-title">
        <h2 id="list-title">In place now</h2>
        {list.length === 0 && <p className="muted">None yet.</p>}
        {list.length > 0 && <AccommodationTable list={list} />}
      </section>
    </>
  );
}

function AccommodationTable({ list }: { list: readonly Accommodation[] }) {
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Accommodations">
      <table>
        <thead><tr><th scope="col">Student</th><th scope="col">Extra time</th><th scope="col">Never measured</th></tr></thead>
        <tbody>
          {list.map(({ student_id, extra_time_percent, disabled_signals }) => (
            <tr key={student_id}>
              <th scope="row">{student_id}</th>
              <td>{extra_time_percent}%</td>
              <td>{disabled_signals.map((signal) => SIGNAL_NAMES[signal]).join(', ') || 'Nothing switched off'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AccommodationForm({ examId, onSaved }: { examId: string; onSaved: () => Promise<void> }) {
  const api = useApi();
  const [student, setStudent] = useState('');
  const [extraTime, setExtraTime] = useState('25');
  const [disabled, setDisabled] = useState<OptionalSignal[]>([]);
  const [problems, setProblems] = useState<{ student?: string; extraTime?: string }>({});
  const [saved, setSaved] = useState('');
  const { busy, error, run } = useAction();

  function save(event: FormEvent) {
    event.preventDefault();
    const studentId = student.trim();
    const wholePercent = /^\d+$/.test(extraTime.trim()) && Number(extraTime) <= 200;
    const found = {
      ...(studentId ? {} : { student: 'Enter the student ID.' }),
      ...(wholePercent ? {} : { extraTime: 'Use a whole number from 0 to 200.' }),
    };
    setProblems(found);
    setSaved('');
    if (Object.keys(found).length > 0) return;
    void run(async () => {
      await api.saveAccommodation(examId, {
        student_id: studentId, extra_time_percent: Number(extraTime), disabled_signals: disabled,
      });
      setSaved(`Saved for ${studentId}.`);
      await onSaved();
    });
  }

  const toggle = (signal: OptionalSignal, off: boolean) =>
    setDisabled((now) => (off ? [...now, signal] : now.filter((other) => other !== signal)));

  return (
    <form className="card stack" noValidate onSubmit={save}>
      <h2>Add or change</h2>
      <div className="field-row">
        <Field label="Student ID" error={problems.student}>
          {(control) => <input {...control} value={student} onChange={(event) => setStudent(event.target.value)} />}
        </Field>
        <Field label="Extra time in percent" error={problems.extraTime}>
          {(control) => <input {...control} inputMode="numeric" value={extraTime} onChange={(event) => setExtraTime(event.target.value)} />}
        </Field>
      </div>
      <fieldset className="choices">
        <legend>Never measure for this student</legend>
        {OPTIONAL_SIGNALS.map((signal) => (
          <label key={signal} className="choice">
            <input type="checkbox" checked={disabled.includes(signal)} onChange={(event) => toggle(signal, event.target.checked)} />
            <span>{SIGNAL_NAMES[signal]}</span>
          </label>
        ))}
      </fieldset>
      <Message tone="error">{error}</Message>
      <Message tone="good">{saved}</Message>
      <button type="submit" className="button button-primary" disabled={busy}>Save accommodation</button>
    </form>
  );
}
