// Author: Animesh Kumar Dubey
import { useState } from 'react';
import type { CrewOpsApi } from '../api/client';
import { canWriteBriefings, type Identity } from '../auth/identity';
import { Message } from '../components/Message';
import { messageOf, useAsync } from '../components/useAsync';

export interface BriefingsViewProps {
  api: CrewOpsApi;
  identity: Identity;
  /** Changes when the live feed reports a new briefing. */
  liveTick: number;
  defaultShift?: string;
}

export function BriefingsView({ api, identity, liveTick, defaultShift = 'ORD-2026-01-15-PM' }: BriefingsViewProps) {
  const [shift, setShift] = useState(defaultShift);
  const [query, setQuery] = useState(defaultShift);
  const [audience, setAudience] = useState('dispatcher');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'ok' | 'error'; text: string }>();
  const list = useAsync(() => api.briefings(query), [api, query, liveTick]);

  const generate = async () => {
    setBusy(true);
    setNotice(undefined);
    try {
      const made = await api.createBriefing(query, audience);
      setNotice({ tone: 'ok', text: `Version ${made.version} written${made.template_fallback ? ' from the template' : ''}.` });
      list.reload();
    } catch (failure) {
      setNotice({ tone: 'error', text: messageOf(failure) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel" aria-labelledby="brief-title">
      <header className="panel-head"><h2 id="brief-title">Briefings</h2></header>
      <form className="toolbar" onSubmit={(event) => { event.preventDefault(); setQuery(shift.trim()); }}>
        <label>Shift<input value={shift} onChange={(e) => setShift(e.target.value)} required /></label>
        <button type="submit" className="secondary">Show</button>
        {canWriteBriefings(identity) && (
          <>
            <label>For
              <select value={audience} onChange={(e) => setAudience(e.target.value)}>
                <option value="dispatcher">Dispatchers</option>
                <option value="crew">Crews</option>
              </select>
            </label>
            <button type="button" disabled={busy || !query} onClick={() => void generate()}>{busy ? 'Writing…' : 'Write a briefing'}</button>
          </>
        )}
      </form>
      <p className="meta">Every number and flight in a briefing is checked against its fact sheet. A draft that fails twice is replaced by a plain template.</p>
      {notice && <Message tone={notice.tone}>{notice.text}</Message>}
      {list.error && <Message tone="error">{list.error}</Message>}
      {list.data?.length === 0 && <Message>No briefing for {query} yet.</Message>}
      {list.data?.map((briefing) => (
        <article key={`${briefing.briefing_id}-${briefing.version}`} className="briefing">
          <h3>
            {briefing.audience === 'crew' ? 'Crew message' : 'Shift briefing'} v{briefing.version}{' '}
            <span className={`status ${briefing.grounded ? 's-APPLIED' : 's-NO_LEGAL_PLAN'}`}>{briefing.grounded ? 'Grounded' : 'Not grounded'}</span>
            {briefing.template_fallback && <span className="status s-REQUESTED">Template</span>}
          </h3>
          <p>{briefing.text}</p>
          {briefing.ungrounded.length > 0 && <p className="reasons">Rejected drafts mentioned: {briefing.ungrounded.join(', ')}</p>}
        </article>
      ))}
    </section>
  );
}
