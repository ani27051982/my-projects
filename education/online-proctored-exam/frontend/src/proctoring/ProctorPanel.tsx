// Author: Animesh Kumar Dubey
import { useState } from 'react';
import type { OptionalSignal, ProctorSession, Signal } from '../api/types';
import { Message } from '../components/Message';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';
import { ConsentForm } from './ConsentForm';
import { OPTIONAL_SIGNALS, SIGNAL_NAMES } from './signals';
import type { Proctoring } from './useProctoring';

const STATUS_NAMES = { starting: 'Starting', on: 'On', unavailable: 'Not available' } as const;

/** Always visible during a proctored exam: what is measured right now, and the button that ends it. */
export function ProctorPanel({ proctoring }: { proctoring: Proctoring }) {
  const { session, withdrawing } = proctoring;
  return (
    <section className="card proctor-panel" aria-labelledby="proctor-title">
      <h2 id="proctor-title">What is measured now</h2>
      {session === undefined && <p className="muted">Checking your choices…</p>}
      {session === null && <LateChoice proctoring={proctoring} />}
      {session && <SignalList proctoring={proctoring} session={session} />}
      {session && !session.withdrawn && !withdrawing && <Controls proctoring={proctoring} session={session} />}
      {withdrawing && (
        <Message tone="good">Stopped on this device. The server is told as soon as it can be reached.</Message>
      )}
      <FullscreenButton />
    </section>
  );
}

function SignalList({ proctoring, session }: { proctoring: Proctoring; session: ProctorSession }) {
  const { readings } = proctoring;
  const describe = (signal: Signal) => {
    const reading = readings[signal];
    if (reading) return { status: STATUS_NAMES[reading.status], note: reading.note, on: reading.status === 'on' };
    const waiting = session.active_signals.includes(signal) && !proctoring.withdrawing;
    return waiting ? { status: 'Starting', note: '', on: false } : { status: 'Off', note: offReason(signal, session), on: false };
  };
  return (
    <ul className="signal-list">
      {(['browser', ...OPTIONAL_SIGNALS] as const).map((signal) => {
        const { status, note, on } = describe(signal);
        return (
          <li key={signal}>
            <span className="signal-name">{SIGNAL_NAMES[signal]}</span>
            <span className={on ? 'badge badge-on' : 'badge'}>{status}</span>
            {note && <small>{note}</small>}
          </li>
        );
      })}
    </ul>
  );
}

function offReason(signal: Signal, session: ProctorSession): string {
  if (session.withdrawn) return 'You stopped this.';
  if (signal === 'browser') return '';
  return session[signal as OptionalSignal] ? 'Switched off for you by your instructor.' : 'You said no to this.';
}

function Controls({ proctoring, session }: { proctoring: Proctoring; session: ProctorSession }) {
  const measuring = OPTIONAL_SIGNALS.some((signal) => session.active_signals.includes(signal));
  if (!measuring) return null;
  return (
    <div className="button-column">
      <button type="button" className="button" onClick={() => void proctoring.withdraw()}>
        Stop measuring me
      </button>
      <p className="hint">Ends camera, microphone and typing rhythm for the rest of this attempt. Your exam goes on.</p>
      {proctoring.readings.camera?.status === 'on' && (
        <button type="button" className="button button-small" onClick={proctoring.recalibrate}>
          I changed how I sit
        </button>
      )}
    </div>
  );
}

/** Reached when the choice made before the exam never arrived at the server. */
function LateChoice({ proctoring }: { proctoring: Proctoring }) {
  const api = useApi();
  const notice = useLoad(api.getNotice, 'notice');
  const { busy, error, run } = useAction();
  return (
    <details>
      <summary>Nothing is measured yet. Make your choice</summary>
      {notice.data && (
        <ConsentForm
          notice={notice.data}
          busy={busy}
          action="Go on"
          onChoose={(choices) => void run(() => proctoring.choose(notice.data?.version ?? '', choices))}
        />
      )}
      <Message tone="error">{error || notice.error}</Message>
    </details>
  );
}

function FullscreenButton() {
  const [refused, setRefused] = useState(false);
  if (!document.fullscreenEnabled || refused) return null;
  const open = () => document.documentElement.requestFullscreen().catch(() => setRefused(true));
  return (
    <div className="button-column">
      <button type="button" className="button button-small" onClick={() => void open()}>
        Use full screen (optional)
      </button>
    </div>
  );
}
