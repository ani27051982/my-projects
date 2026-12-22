// Author: Animesh Kumar Dubey
import { useMemo, useState } from 'react';
import { Workspace } from '../Workspace';
import { goTo } from '../lib/useHashRoute';
import { PERSONAS, personaAuth } from './identity';

const KEY = 'northstar.persona';
const DEFAULT = PERSONAS[0] as (typeof PERSONAS)[number];

const remembered = () => PERSONAS.find(({ userId }) => userId === sessionStorage.getItem(KEY)) ?? DEFAULT;

/** Development only: pick who you are. There is no sign-in and the API must run its `local` profile. */
export function LocalApp() {
  const [identity, setIdentity] = useState(remembered);
  const auth = useMemo(() => personaAuth(identity), [identity]);

  function become(userId: string) {
    sessionStorage.setItem(KEY, userId);
    goTo('');
    setIdentity(remembered());
  }

  return (
    <Workspace key={identity.userId} identity={identity} auth={auth}>
      <label className="persona">
        <span>Demo user</span>
        <select value={identity.userId} onChange={(event) => become(event.target.value)}>
          {PERSONAS.map(({ userId, name }) => <option key={userId} value={userId}>{name}</option>)}
        </select>
      </label>
    </Workspace>
  );
}
