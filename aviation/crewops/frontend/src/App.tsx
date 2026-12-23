// Author: Animesh Kumar Dubey
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { PATHS } from './api/client';
import { DemoApi } from './api/demo';
import { HttpApi } from './api/http';
import type { LiveEvent } from './api/types';
import { PERSONAS, type Identity } from './auth/identity';
import { OidcClient } from './auth/oidc';
import { Message } from './components/Message';
import { messageOf } from './components/useAsync';
import { loadConfig, socketUrl, type AppConfig } from './config';
import { Console } from './Console';
import { connectLive, type LiveState } from './live/liveFeed';

type OidcConfig = Extract<AppConfig, { mode: 'oidc' }>;

export interface AppProps {
  load?: () => Promise<AppConfig>;
  makeOidc?: (config: OidcConfig) => OidcClient;
}

const defaultOidc = (config: OidcConfig) => new OidcClient({ authority: config.authority, clientId: config.clientId });

export default function App({ load = loadConfig, makeOidc = defaultOidc }: AppProps) {
  const [config, setConfig] = useState<AppConfig>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    load().then(setConfig, (failure: unknown) => setError(messageOf(failure)));
  }, [load]);

  if (error) return <Splash><Message tone="error">{error}</Message></Splash>;
  if (!config) return <Splash><Message>Loading…</Message></Splash>;
  return config.mode === 'demo' ? <DemoApp /> : <OidcApp config={config} makeOidc={makeOidc} />;
}

function Splash({ children }: { children: ReactNode }) {
  return (
    <div className="splash">
      <div className="brand big"><span className="logo" aria-hidden="true" />CrewOps</div>
      <p className="meta">Crew disruption console</p>
      {children}
    </div>
  );
}

function DemoApp() {
  const api = useMemo(() => new DemoApi(), []);
  const [identity, setIdentity] = useState<Identity>();
  if (!identity) {
    return (
      <Splash>
        <p>Demo mode runs on made-up sample data in this browser only. Choose who to be:</p>
        <ul className="personas">
          {PERSONAS.map((persona) => (
            <li key={persona.userId}>
              <button type="button" onClick={() => setIdentity(persona)}>{persona.name} <small>{persona.roles.join(', ')}</small></button>
            </li>
          ))}
        </ul>
      </Splash>
    );
  }
  return <Console api={api} identity={identity} onSignOut={() => setIdentity(undefined)} signOutLabel="Switch user" />;
}

function OidcApp({ config, makeOidc }: { config: OidcConfig; makeOidc: (config: OidcConfig) => OidcClient }) {
  const client = useMemo(() => makeOidc(config), [config, makeOidc]);
  const { liveUrl } = config;
  const [state, setState] = useState<'starting' | 'signed-out' | 'signed-in'>('starting');
  const [error, setError] = useState<string>();
  const api = useMemo(() => new HttpApi(client), [client]);
  const live = useMemo(() => (onEvent: (event: LiveEvent) => void, onState: (s: LiveState) => void) =>
    connectLive({ url: socketUrl(liveUrl), sseUrl: PATHS.stream, token: () => client.accessToken(), onEvent, onState }), [client, liveUrl]);

  useEffect(() => {
    client.listen((message) => { setError(message); setState('signed-out'); });
    client.start().then(
      (signedIn) => setState(signedIn ? 'signed-in' : 'signed-out'),
      (failure: unknown) => { setError(messageOf(failure)); setState('signed-out'); },
    );
  }, [client]);

  if (state === 'starting') return <Splash><Message>Checking your sign-in…</Message></Splash>;
  if (state === 'signed-out' || !client.identity) {
    return (
      <Splash>
        {error && <Message tone="error">{error}</Message>}
        <button type="button" onClick={() => void client.signIn().catch((failure: unknown) => setError(messageOf(failure)))}>Sign in</button>
      </Splash>
    );
  }
  return <Console api={api} identity={client.identity} live={live} onSignOut={() => void client.signOut()} />;
}
