// Author: Animesh Kumar Dubey
import { useEffect, useState } from 'react';
import { errorText } from '../api/http';
import { Brand } from '../components/Brand';
import { Message } from '../components/Message';
import { Workspace } from '../Workspace';
import type { Identity } from './identity';
import { OidcClient, type OidcSettings } from './oidc';

export function OidcApp({ settings }: { settings: OidcSettings }) {
  const [client] = useState(() => new OidcClient(settings));
  const [checking, setChecking] = useState(true);
  // Set once per sign-in. Renewing a token must not restart an open exam room.
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [message, setMessage] = useState('');

  useEffect(() => {
    client.onEnded = (reason) => { setMessage(reason); setIdentity(null); };
    client.start()
      .then(() => setIdentity(client.identity), (error: unknown) => setMessage(errorText(error)))
      .finally(() => setChecking(false));
  }, [client]);

  if (identity) {
    const signOut = () => client.signOut().catch((error: unknown) => {
      setMessage(errorText(error));
      setIdentity(null);
    });
    return (
      <Workspace identity={identity} auth={client}>
        <span className="signed-in-as">{identity.name}</span>
        <button type="button" className="button button-small" onClick={() => void signOut()}>Sign out</button>
      </Workspace>
    );
  }

  const signIn = () => client.signIn().catch((error: unknown) => setMessage(errorText(error)));
  return (
    <main className="shell sign-in">
      <Brand />
      <section className="card">
        <h1>Sign in</h1>
        {checking
          ? <p role="status">Checking your sign-in…</p>
          : <>
              <p>Use your school or university account. If you were writing an exam, what you typed is kept in this tab.</p>
              <Message>{message}</Message>
              <button type="button" className="button button-primary" onClick={() => void signIn()}>Sign in</button>
            </>}
      </section>
    </main>
  );
}
