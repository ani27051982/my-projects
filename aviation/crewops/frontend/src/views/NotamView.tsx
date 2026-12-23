// Author: Animesh Kumar Dubey
import { useState, type SyntheticEvent } from 'react';
import type { CrewOpsApi } from '../api/client';
import type { NotamProposal, NotamReviewItem } from '../api/types';
import { canReviewNotams, type Identity } from '../auth/identity';
import { Message } from '../components/Message';
import { messageOf, useAsync } from '../components/useAsync';

export interface NotamViewProps {
  api: CrewOpsApi;
  identity: Identity;
}

const EFFECTS = ['NONE', 'REDUCED', 'CLOSED'];

function Proposal({ proposal }: { proposal: NotamProposal | null }) {
  if (!proposal) return <p className="meta">The model gave no reading.</p>;
  return (
    <dl className="proposal">
      <dt>Airport</dt><dd>{proposal.airport ?? '—'}</dd>
      <dt>Type</dt><dd>{proposal.type ?? '—'}</dd>
      <dt>Runway</dt><dd>{proposal.runway ?? '—'}</dd>
      <dt>From</dt><dd>{proposal.start ?? '—'}</dd>
      <dt>To</dt><dd>{proposal.end ?? '—'}</dd>
      <dt>Effect</dt><dd>{proposal.capacity_effect ?? '—'} {proposal.capacity_reduction_pct !== undefined && `(${proposal.capacity_reduction_pct}%)`}</dd>
      <dt>Confidence</dt><dd>{proposal.confidence !== undefined ? proposal.confidence.toFixed(2) : '—'}</dd>
    </dl>
  );
}

function CorrectForm({ item, onSubmit, onCancel, busy }: {
  item: NotamReviewItem; onSubmit: (fields: NotamProposal) => void; onCancel: () => void; busy: boolean;
}) {
  const start = item.proposal ?? {};
  const [runway, setRunway] = useState(start.runway ?? '');
  const [from, setFrom] = useState(start.start ?? '');
  const [to, setTo] = useState(start.end ?? '');
  const [effect, setEffect] = useState(start.capacity_effect ?? 'REDUCED');
  const [reduction, setReduction] = useState(String(start.capacity_reduction_pct ?? 0));
  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    onSubmit({
      runway: runway.trim() || null, start: from.trim(), end: to.trim(), capacity_effect: effect,
      capacity_reduction_pct: Math.max(0, Math.min(100, Number(reduction) || 0)),
    });
  };
  return (
    <form className="correct" onSubmit={submit} aria-label={`Correct ${item.notam_id}`}>
      <label>Runway<input value={runway} onChange={(e) => setRunway(e.target.value)} /></label>
      <label>From (UTC)<input value={from} onChange={(e) => setFrom(e.target.value)} required /></label>
      <label>To (UTC)<input value={to} onChange={(e) => setTo(e.target.value)} required /></label>
      <label>Effect
        <select value={effect} onChange={(e) => setEffect(e.target.value)}>
          {EFFECTS.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label>Capacity reduction %<input type="number" min={0} max={100} value={reduction} onChange={(e) => setReduction(e.target.value)} /></label>
      <div className="actions">
        <button type="submit" disabled={busy}>Save correction</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

export function NotamView({ api, identity }: NotamViewProps) {
  const queue = useAsync(() => api.notamQueue(), [api]);
  const [editing, setEditing] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'ok' | 'error'; text: string }>();
  const reviewer = canReviewNotams(identity);

  const act = async (text: string, action: () => Promise<unknown>) => {
    setBusy(true);
    setNotice(undefined);
    try {
      await action();
      setEditing(undefined);
      setNotice({ tone: 'ok', text });
    } catch (failure) {
      setNotice({ tone: 'error', text: messageOf(failure) });
    } finally {
      setBusy(false);
      queue.reload();
    }
  };

  return (
    <section className="panel" aria-labelledby="notam-title">
      <header className="panel-head">
        <h2 id="notam-title">NOTAM review</h2>
        <button type="button" className="secondary" onClick={queue.reload}>Refresh</button>
      </header>
      <p className="meta">NOTAMs the model was unsure about. Nothing here reaches the delay model until a person confirms or corrects it.</p>
      {notice && <Message tone={notice.tone}>{notice.text}</Message>}
      {queue.error && <Message tone="error">{queue.error}</Message>}
      {queue.data?.length === 0 && <Message>The review queue is empty.</Message>}
      {queue.data?.map((item) => (
        <article key={item.notam_id} className="notam">
          <h3>{item.notam_id} <small>{item.station}</small></h3>
          <pre>{item.text}</pre>
          <Proposal proposal={item.proposal} />
          {item.reasons.length > 0 && <p className="reasons">Why it is here: {item.reasons.join('; ')}</p>}
          {reviewer && editing !== item.notam_id && (
            <div className="actions">
              <button type="button" disabled={busy || !item.proposal}
                onClick={() => void act(`${item.notam_id} confirmed.`, () => api.confirmNotam(item.notam_id, identity.userId))}>
                Confirm reading
              </button>
              <button type="button" className="secondary" onClick={() => setEditing(item.notam_id)}>Correct</button>
            </div>
          )}
          {reviewer && editing === item.notam_id && (
            <CorrectForm item={item} busy={busy} onCancel={() => setEditing(undefined)}
              onSubmit={(fields) => void act(`${item.notam_id} corrected.`, () => api.correctNotam(item.notam_id, identity.userId, fields))} />
          )}
        </article>
      ))}
    </section>
  );
}
