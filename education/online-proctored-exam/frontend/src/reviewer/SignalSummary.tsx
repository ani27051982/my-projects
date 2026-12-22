// Author: Animesh Kumar Dubey
import type { ReviewCaseDetail, RiskSignal } from '../api/types';
import { OPTIONAL_SIGNALS, SIGNAL_NAMES } from '../proctoring/signals';
import { scoreInWords } from './words';

type Props = Pick<ReviewCaseDetail, 'risk' | 'session'>;

/** The score with its reasons and, right beside them, everything that makes those reasons less certain. */
export function SignalSummary({ risk, session }: Props) {
  return (
    <section className="card" aria-labelledby="signals-title">
      <h2 id="signals-title">Signals</h2>
      <p>{risk ? scoreInWords(risk) : 'There is no score for this attempt. Someone opened the case by hand.'}</p>
      <div className="two-columns">
        <div>
          <h3>What raised the score</h3>
          {risk && risk.reasons.length > 0 ? <Reasons risk={risk} /> : <p className="muted">Nothing.</p>}
        </div>
        <div>
          <h3>What to keep in mind</h3>
          <Cautions risk={risk} session={session} />
        </div>
      </div>
    </section>
  );
}

function Reasons({ risk }: { risk: RiskSignal }) {
  const largest = Math.max(...risk.reasons.map(({ contribution }) => contribution));
  return (
    <ol className="reasons">
      {risk.reasons.map(({ feature, label, contribution }) => (
        <li key={feature}>
          <span>{label}</span>
          <span className="reason-value">+{contribution.toFixed(2)}</span>
          <span className="bar" aria-hidden="true"><span style={{ width: `${(100 * contribution) / largest}%` }} /></span>
        </li>
      ))}
    </ol>
  );
}

function Cautions({ risk, session }: Props) {
  const active = session?.active_signals;
  const off = active ? OPTIONAL_SIGNALS.filter((signal) => !active.includes(signal)) : [];
  const minutes = risk && Math.round(risk.observed_seconds / 60);
  return (
    <ul className="cautions">
      {risk?.data_quality.map(({ code, message }) => <li key={code}>{message}</li>)}
      {off.length > 0 && (
        <li>
          Not measured: {off.map((signal) => SIGNAL_NAMES[signal]).join(', ')}. Declined, withdrawn or switched off by an
          accommodation. That is allowed and says nothing about the student.
        </li>
      )}
      {!session && <li>There is no record of what was measured.</li>}
      {minutes !== null && <li>The score covers {minutes} min of measurements.</li>}
      <li>Light, disability, noise and shared rooms all change these readings. A score is never proof.</li>
    </ul>
  );
}
