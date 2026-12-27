// Author: Animesh Kumar Dubey
import { useRef, useState } from 'react';
import type { CrewOpsApi } from '../api/client';
import type { ApprovalResult, Change, RecoveryOption, ScenarioDetail, ScenarioStatus } from '../api/types';
import { canDecide, type Identity } from '../auth/identity';
import { Message } from '../components/Message';
import { messageOf, useAsync } from '../components/useAsync';
import { percent } from '../map/network';

export interface RecoveryViewProps {
  api: CrewOpsApi;
  identity: Identity;
  /** Changes when the live feed reports a scenario, so the list and the open scenario reload. */
  liveTick: number;
  selected?: string;
  onSelect: (scenarioId: string) => void;
  newKey?: () => string;
}

const STATUS: Record<ScenarioStatus, string> = {
  REQUESTED: 'Solving',
  OPTIONS_READY: 'Plans ready',
  APPLYING: 'Applying',
  NO_LEGAL_PLAN: 'No legal plan',
  EXPIRED: 'No answer',
  APPLIED: 'Applied',
  REJECTED: 'Rejected',
};

/** States from which the solver can be asked once more. */
const CAN_RESOLVE: ScenarioStatus[] = ['OPTIONS_READY', 'NO_LEGAL_PLAN', 'EXPIRED', 'REJECTED'];
const CAN_REJECT: ScenarioStatus[] = ['OPTIONS_READY', 'NO_LEGAL_PLAN', 'EXPIRED'];

export function describeChange(change: Change): string {
  switch (change.type) {
    case 'SWAP':
      return `Swap ${change.crew_id ?? '?'} (${change.pairing_id ?? '?'}) with ${change.other_crew_id ?? '?'} (${change.other_pairing_id ?? '?'})`;
    case 'RESERVE':
      return `Call out reserve ${change.other_crew_id ?? '?'} for ${change.pairing_id ?? '?'} in place of ${change.crew_id ?? '?'}`;
    case 'DEADHEAD':
      return `Deadhead ${change.crew_id ?? '?'} on ${change.leg_id ?? '?'}`;
    case 'CANCEL':
      return `Cancel ${change.leg_id ?? change.pairing_id ?? '?'}`;
    default:
      return String((change as { type: unknown }).type);
  }
}

export function describeOutcome(result: ApprovalResult): { tone: 'ok' | 'warn' | 'error'; text: string } {
  const again = result.replayed ? ' (this approval was already recorded)' : '';
  if (result.outcome === 'APPLIED') {
    return { tone: 'ok', text: `Applied. The roster is now at version ${result.roster_version ?? '?'}${again}.` };
  }
  if (result.outcome === 'REJECTED_VERSION') {
    return { tone: 'warn', text: `The roster moved to version ${result.current_version ?? '?'} since these plans were made. Ask for new plans.` };
  }
  if (result.outcome === 'INVALID_PLAN') {
    return { tone: 'warn', text: `This plan no longer fits the roster${result.reason ? `: ${result.reason}` : ''}. Ask for new plans.` };
  }
  const rules = (result.violations ?? []).map((v) => `${v.crew_id}: ${v.code} ${v.detail}`).join('; ');
  return { tone: 'error', text: `The legality guard refused this plan${rules ? `: ${rules}` : ''}.` };
}

const randomKey = () => crypto.randomUUID();

export function RecoveryView({ api, identity, liveTick, selected, onSelect, newKey = randomKey }: RecoveryViewProps) {
  const list = useAsync(() => api.scenarios(), [api, liveTick]);
  const detail = useAsync<ScenarioDetail | undefined>(
    () => (selected ? api.scenario(selected) : Promise.resolve(undefined)), [api, selected, liveTick]);
  const [notice, setNotice] = useState<{ tone: 'ok' | 'warn' | 'error'; text: string }>();
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState('');
  // One key per scenario and option, so pressing Approve again after a lost answer cannot approve twice. Once an
  // answer came the key is spent: the same key would only get the same answer back.
  const keys = useRef(new Map<string, string>());
  const decide = canDecide(identity);
  const scenario = detail.data?.scenario;

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setNotice(undefined);
    try {
      await action();
    } catch (failure) {
      setNotice({ tone: 'error', text: messageOf(failure) });
    } finally {
      setBusy(false);
      list.reload();
      detail.reload();
    }
  };

  const approve = (option: RecoveryOption) => run(async () => {
    const id = `${option.scenario_id}/${option.option_id}`;
    const key = keys.current.get(id) ?? newKey();
    keys.current.set(id, key);
    const result = await api.approve(option.scenario_id, option.option_id, key);
    keys.current.delete(id);
    setNotice(describeOutcome(result));
  });

  const reject = (scenarioId: string) => run(async () => {
    await api.reject(scenarioId, reason.trim());
    setReason('');
    setNotice({ tone: 'ok', text: `Scenario ${scenarioId} rejected. No roster change was made.` });
  });

  const resolve = (scenarioId: string) => run(async () => {
    await api.resolve(scenarioId);
    setNotice({ tone: 'ok', text: 'New plans were requested against the current roster.' });
  });

  return (
    <section className="panel recovery" aria-labelledby="recovery-title">
      <header className="panel-head"><h2 id="recovery-title">Recovery</h2></header>
      <div className="split">
        <nav aria-label="Scenarios" className="scenario-list">
          {list.error && <Message tone="error">{list.error}</Message>}
          {list.data?.length === 0 && <Message>No scenarios yet. Ask for plans from the risk board.</Message>}
          <ul>
            {list.data?.map((item) => (
              <li key={item.scenario_id}>
                <button type="button" aria-current={item.scenario_id === selected ? 'true' : undefined}
                  className={item.scenario_id === selected ? 'chosen' : undefined} onClick={() => onSelect(item.scenario_id)}>
                  <strong>{item.cluster_id}</strong> <span className={`status s-${item.status}`}>{STATUS[item.status]}</span>
                  <small>{item.crew_ids.length} crews · {item.scenario_id}</small>
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <div className="scenario-detail">
          {notice && (
            <Message tone={notice.tone}>{notice.text}</Message>
          )}
          {!selected && <Message>Choose a scenario to compare its plans.</Message>}
          {detail.error && <Message tone="error">{detail.error}</Message>}
          {scenario && detail.data && (
            <>
              <h3>Scenario {scenario.scenario_id} <span className={`status s-${scenario.status}`}>{STATUS[scenario.status]}</span></h3>
              <p className="meta">
                Crews {scenario.crew_ids.join(', ')} · planned against roster version {scenario.roster_version}
              </p>
              {scenario.status === 'REQUESTED' && <Message>The solver is working; plans arrive within 60 seconds.</Message>}
              {scenario.status === 'NO_LEGAL_PLAN' && <Message tone="warn">The solver found no legal plan for this cluster.</Message>}
              {scenario.status === 'EXPIRED' && <Message tone="warn">The solver gave no answer in time, or could not plan. Ask for new plans, or wait for the next risk run.</Message>}
              {scenario.status === 'APPLYING' && <Message>A plan is being applied to the roster.</Message>}
              {decide && CAN_RESOLVE.includes(scenario.status) && (
                <p><button type="button" className="secondary" disabled={busy} onClick={() => void resolve(scenario.scenario_id)}>Ask for new plans</button></p>
              )}
              <div className="options">
                {detail.data.options.map((option) => (
                  <article key={option.option_id} className="option" aria-label={`Plan ${option.rank}`}>
                    <h4>Plan {option.rank}</h4>
                    <dl>
                      <dt>Cost</dt><dd>{option.cost.toLocaleString('en-US')}</dd>
                      <dt>Robustness</dt><dd>{percent(option.robustness)}</dd>
                      <dt>Crews changed</dt><dd>{option.crews_changed}</dd>
                    </dl>
                    <p>{option.explanation}</p>
                    <ul className="changes">{option.changes.map((change, index) => <li key={index}>{describeChange(change)}</li>)}</ul>
                    {option.changes.length === 0 && <p className="meta">This plan changes nothing, so there is nothing to approve.</p>}
                    {decide && scenario.status === 'OPTIONS_READY' && option.changes.length > 0 && (
                      <button type="button" disabled={busy} onClick={() => void approve(option)}>Approve plan {option.rank}</button>
                    )}
                  </article>
                ))}
              </div>
              {decide && CAN_REJECT.includes(scenario.status) && (
                <form className="reject" onSubmit={(event) => { event.preventDefault(); void reject(scenario.scenario_id); }}>
                  <label>
                    Reason for rejecting every plan
                    <input value={reason} onChange={(event) => setReason(event.target.value)} required minLength={3} />
                  </label>
                  <button type="submit" className="secondary" disabled={busy || reason.trim().length < 3}>Reject plans</button>
                </form>
              )}
              {!decide && <p className="meta">Only a controller or dispatcher can approve or reject plans.</p>}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
