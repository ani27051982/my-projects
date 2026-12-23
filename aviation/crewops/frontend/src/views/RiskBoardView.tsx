// Author: Animesh Kumar Dubey
import { useMemo, useState } from 'react';
import type { CrewOpsApi } from '../api/client';
import type { RiskBoard, RiskItem } from '../api/types';
import { canOpenScenario, type Identity } from '../auth/identity';
import { Message } from '../components/Message';
import { messageOf } from '../components/useAsync';
import { percent, riskColour } from '../map/network';

export interface RiskBoardViewProps {
  api: CrewOpsApi;
  identity: Identity;
  board: RiskBoard | undefined;
  error?: string;
  onOpened: (scenarioId: string) => void;
}

const typeLabel = (type: string) => (type === 'DUTY_BREACH' ? 'Duty breach' : type === 'MISSED_CONNECTION' ? 'Missed connection' : type);

export function RiskBoardView({ api, identity, board, error, onOpened }: RiskBoardViewProps) {
  const [filter, setFilter] = useState('ALL');
  const [busy, setBusy] = useState<string>();
  const [notice, setNotice] = useState<{ tone: 'ok' | 'error'; text: string }>();
  const clusters = useMemo(() => {
    const groups = new Map<string, RiskItem[]>();
    for (const item of board?.items ?? []) {
      if (filter !== 'ALL' && item.type !== filter) continue;
      groups.set(item.cluster_id, [...(groups.get(item.cluster_id) ?? []), item]);
    }
    return [...groups.entries()]
      .map(([id, items]) => ({ id, items: items.sort((a, b) => b.probability - a.probability) }))
      .sort((a, b) => (b.items[0]?.probability ?? 0) - (a.items[0]?.probability ?? 0));
  }, [board, filter]);

  const open = async (clusterId: string, items: RiskItem[]) => {
    setBusy(clusterId);
    setNotice(undefined);
    try {
      const scenario = await api.openScenario(clusterId, items);
      setNotice({ tone: 'ok', text: `Scenario ${scenario.scenario_id} asked the solver for plans.` });
      onOpened(scenario.scenario_id);
    } catch (failure) {
      setNotice({ tone: 'error', text: messageOf(failure) });
    } finally {
      setBusy(undefined);
    }
  };

  return (
    <section className="panel" aria-labelledby="risk-title">
      <header className="panel-head">
        <h2 id="risk-title">Risk board</h2>
        <label className="inline">
          Show
          <select value={filter} onChange={(event) => setFilter(event.target.value)}>
            <option value="ALL">All risks</option>
            <option value="DUTY_BREACH">Duty breach</option>
            <option value="MISSED_CONNECTION">Missed connection</option>
          </select>
        </label>
      </header>
      {board && (
        <p className="meta">
          Run {board.run_id ?? 'none yet'}
          {board.generated_at && <> at {new Date(board.generated_at).toUTCString().slice(17, 22)} UTC</>}
          {board.threshold !== null && <>, threshold {percent(board.threshold)}</>}
        </p>
      )}
      {board?.stale && <Message tone="warn">This board is stale: the last risk run did not finish in time.</Message>}
      {error && <Message tone="error">{error}</Message>}
      {notice && <Message tone={notice.tone}>{notice.text}</Message>}
      {!board && !error && <Message>Loading the risk board…</Message>}
      {board && clusters.length === 0 && <Message>No crew is above the threshold.</Message>}
      {clusters.map((cluster) => (
        <article key={cluster.id} className="cluster">
          <header>
            <h3>Cluster {cluster.id}</h3>
            {canOpenScenario(identity) && (
              <button type="button" disabled={busy === cluster.id} onClick={() => void open(cluster.id, cluster.items)}>
                {busy === cluster.id ? 'Asking the solver…' : 'Ask for recovery plans'}
              </button>
            )}
          </header>
          <table>
            <thead><tr><th>Crew</th><th>Risk</th><th>Chance</th><th>Pairing</th><th>Legs</th></tr></thead>
            <tbody>
              {cluster.items.map((item) => (
                <tr key={item.risk_id}>
                  <td>{item.crew_id}</td>
                  <td>{typeLabel(item.type)}</td>
                  <td>
                    <span className="bar" style={{ width: `${Math.round(item.probability * 100)}%`, background: `rgb(${riskColour(item.probability).join(',')})` }} />
                    {percent(item.probability)}
                  </td>
                  <td>{item.pairing_id}</td>
                  <td className="legs">{item.leg_ids.join(' → ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </article>
      ))}
    </section>
  );
}
