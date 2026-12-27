// Author: Animesh Kumar Dubey
import { lazy, Suspense, useEffect, useState } from 'react';
import type { CrewOpsApi } from './api/client';
import type { LiveEvent } from './api/types';
import type { Identity } from './auth/identity';
import { useAsync } from './components/useAsync';
import type { LiveConnection, LiveState } from './live/liveFeed';
import { BriefingsView } from './views/BriefingsView';
import { NotamView } from './views/NotamView';
import { RecoveryView } from './views/RecoveryView';
import { RiskBoardView } from './views/RiskBoardView';

const NetworkMap = lazy(() => import('./map/NetworkMap'));

export type Tab = 'network' | 'risks' | 'recovery' | 'notams' | 'briefings';

const TABS: { id: Tab; label: string }[] = [
  { id: 'network', label: 'Network' },
  { id: 'risks', label: 'Risk board' },
  { id: 'recovery', label: 'Recovery' },
  { id: 'notams', label: 'NOTAM review' },
  { id: 'briefings', label: 'Briefings' },
];

const LIVE_LABEL: Record<LiveState, string> = {
  connecting: 'Connecting',
  live: 'Live',
  reconnecting: 'Reconnecting',
  offline: 'Offline',
};

export interface ConsoleProps {
  api: CrewOpsApi;
  identity: Identity;
  /** Starts the live feed; absent in demo mode. */
  live?: (onEvent: (event: LiveEvent) => void, onState: (state: LiveState) => void) => LiveConnection;
  onSignOut: () => void;
  signOutLabel?: string;
}

const tabFromHash = (): Tab => {
  const found = TABS.find((tab) => `#${tab.id}` === window.location.hash);
  return found?.id ?? 'network';
};

export function Console({ api, identity, live, onSignOut, signOutLabel = 'Sign out' }: ConsoleProps) {
  const [tab, setTab] = useState<Tab>(tabFromHash);
  const [liveState, setLiveState] = useState<LiveState>('offline');
  const [ticks, setTicks] = useState({ risk: 0, scenario: 0, briefing: 0 });
  const [scenario, setScenario] = useState<string>();
  const board = useAsync(() => api.riskBoard(), [api, ticks.risk]);

  useEffect(() => {
    if (!live) return undefined;
    const reloadAll = () => setTicks((current) => ({ risk: current.risk + 1, scenario: current.scenario + 1, briefing: current.briefing + 1 }));
    let last: LiveState = 'offline';
    const connection = live((event) => {
      if (event.type === 'refresh') return reloadAll();
      const kind = event.type.startsWith('risk') ? 'risk' : event.type.startsWith('briefing') ? 'briefing'
        : event.type.startsWith('scenario') || event.type.startsWith('roster') || event.type.startsWith('recovery') ? 'scenario' : undefined;
      if (kind) setTicks((current) => ({ ...current, [kind]: current[kind] + 1 }));
    }, (state) => {
      // The feed has no replay: whatever happened while it was away only shows after a reload.
      if (state === 'live' && last !== 'live') reloadAll();
      last = state;
      setLiveState(state);
    });
    return () => connection.close();
  }, [live]);

  const choose = (next: Tab) => {
    setTab(next);
    window.history.replaceState(null, '', `#${next}`);
  };

  return (
    <div className="app">
      <header className="top">
        <div className="brand"><span className="logo" aria-hidden="true" />CrewOps</div>
        <nav aria-label="Views" className="tabs" role="tablist">
          {TABS.map((item) => (
            <button key={item.id} type="button" role="tab" aria-selected={tab === item.id} onClick={() => choose(item.id)}>
              {item.label}
              {item.id === 'risks' && board.data && <span className="count">{board.data.items.length}</span>}
            </button>
          ))}
        </nav>
        <div className="who">
          <span className={`live l-${live ? liveState : 'demo'}`} role="status">{live ? LIVE_LABEL[liveState] : 'Demo data'}</span>
          <span>{identity.name} <small>{identity.roles.join(', ')}</small></span>
          <button type="button" className="secondary" onClick={onSignOut}>{signOutLabel}</button>
        </div>
      </header>
      <main>
        {tab === 'network' && (
          <Suspense fallback={<p className="message info">Loading the map…</p>}>
            <NetworkMap board={board.data} />
          </Suspense>
        )}
        {tab === 'risks' && (
          <RiskBoardView api={api} identity={identity} board={board.data} error={board.error}
            onOpened={(id) => { setScenario(id); choose('recovery'); }} />
        )}
        {tab === 'recovery' && (
          <RecoveryView api={api} identity={identity} liveTick={ticks.scenario} selected={scenario} onSelect={setScenario} />
        )}
        {tab === 'notams' && <NotamView api={api} identity={identity} />}
        {tab === 'briefings' && <BriefingsView api={api} identity={identity} liveTick={ticks.briefing} />}
      </main>
    </div>
  );
}
