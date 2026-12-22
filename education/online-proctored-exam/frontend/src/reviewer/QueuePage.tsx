// Author: Animesh Kumar Dubey
import { useState, type FormEvent } from 'react';
import type { CaseStatus, ReviewCase } from '../api/types';
import { Field } from '../components/Field';
import { LoadState, Message } from '../components/Message';
import { dateTimeText } from '../lib/format';
import { goTo } from '../lib/useHashRoute';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { scoreText, SOURCE_WORDS, STATUS_WORDS } from './words';

const FILTERS = ['open', 'appealed', 'decided', 'closed', 'all'] as const;
type Filter = (typeof FILTERS)[number];

export function QueuePage() {
  const api = useApi();
  const [filter, setFilter] = useState<Filter>('open');
  const cases = useLoad(() => api.listCases(filter === 'all' ? undefined : (filter as CaseStatus)), filter);
  return (
    <>
      <header className="page-head">
        <h1>Review queue</h1>
        <p className="lead">Signals point to attempts that are worth a look. What they mean is your decision.</p>
      </header>
      <section className="card" aria-labelledby="cases-title">
        <div className="card-head">
          <h2 id="cases-title">Cases</h2>
          <Field label="Show">
            {(control) => (
              <select {...control} value={filter} onChange={(event) => setFilter(event.target.value as Filter)}>
                {FILTERS.map((value) => <option key={value} value={value}>{value === 'all' ? 'All' : STATUS_WORDS[value]}</option>)}
              </select>
            )}
          </Field>
          <button type="button" className="button" onClick={() => void cases.reload()}>Refresh</button>
        </div>
        <LoadState loading={cases.loading && !cases.data} error={cases.error} onRetry={() => void cases.reload()} />
        {cases.data?.length === 0 && <p className="empty">Nothing here. New cases appear when you refresh.</p>}
        {cases.data && cases.data.length > 0 && <CaseList cases={cases.data} />}
      </section>
      <OpenCase />
    </>
  );
}

function CaseList({ cases }: { cases: readonly ReviewCase[] }) {
  return (
    <ul className="case-list">
      {cases.map((item) => (
        <li key={item.case_id}>
          <a href={`#/case/${encodeURIComponent(item.case_id)}`}>Attempt {item.attempt_id}</a>
          <span className="badge">{STATUS_WORDS[item.status]}</span>
          <dl>
            <div><dt>Score</dt><dd>{scoreText(item.score)}</dd></div>
            <div><dt>From</dt><dd>{SOURCE_WORDS[item.source]}</dd></div>
            <div><dt>Opened</dt><dd>{dateTimeText(item.created_at)}</dd></div>
          </dl>
        </li>
      ))}
    </ul>
  );
}

function OpenCase() {
  const api = useApi();
  const [attemptId, setAttemptId] = useState('');
  const { busy, error, run } = useAction();
  function open(event: FormEvent) {
    event.preventDefault();
    void run(async () => goTo('case', (await api.openCase(attemptId.trim())).case_id));
  }
  return (
    <form className="card inline-form" onSubmit={open}>
      <h2>Open a case by hand</h2>
      <Field label="Attempt ID" hint="For example after an invigilator or a student reported something.">
        {(control) => <input {...control} value={attemptId} onChange={(event) => setAttemptId(event.target.value)} />}
      </Field>
      <button type="submit" className="button" disabled={busy || !attemptId.trim()}>Open case</button>
      <Message tone="error">{error}</Message>
    </form>
  );
}
