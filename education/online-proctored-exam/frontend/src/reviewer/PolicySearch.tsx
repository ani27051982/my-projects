// Author: Animesh Kumar Dubey
import { useState, type FormEvent } from 'react';
import type { PolicyPassage } from '../api/types';
import { Field } from '../components/Field';
import { Message } from '../components/Message';
import { useAction } from '../lib/useAction';
import { useApi } from '../session';

export function PolicySearch({ initialQuery }: { initialQuery: string }) {
  const api = useApi();
  const [query, setQuery] = useState(initialQuery);
  const [passages, setPassages] = useState<PolicyPassage[] | null>(null);
  const { busy, error, run } = useAction();
  function search(event: FormEvent) {
    event.preventDefault();
    void run(async () => setPassages((await api.searchPolicies(query.trim())).passages));
  }
  return (
    <section className="card" aria-labelledby="policy-title">
      <h2 id="policy-title">What the rules say</h2>
      <form className="inline-form" onSubmit={search}>
        <Field label="Search the policies">
          {(control) => <input {...control} type="search" maxLength={500} value={query} onChange={(event) => setQuery(event.target.value)} />}
        </Field>
        <button type="submit" className="button" disabled={busy || !query.trim()}>Search</button>
      </form>
      <Message tone="error">{error}</Message>
      {passages?.length === 0 && <p role="status">No policy text matches. Try other words.</p>}
      {passages && passages.length > 0 && (
        <ol className="passages">
          {passages.map(({ document_id, title, section, excerpt }, index) => (
            <li key={`${document_id}-${section}-${index}`}>
              <blockquote>{excerpt}</blockquote>
              <cite>{title}, {section} <code>{document_id}</code></cite>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
