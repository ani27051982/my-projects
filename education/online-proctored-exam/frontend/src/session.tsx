// Author: Animesh Kumar Dubey
import { createContext, useContext, useMemo, type ReactNode } from 'react';
import { createExamApi, type ExamApi } from './api/examApi';
import { createHttp, type AuthSource } from './api/http';
import type { Identity } from './auth/identity';

interface Session {
  identity: Identity;
  api: ExamApi;
}

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ identity, auth, children }: { identity: Identity; auth: AuthSource; children: ReactNode }) {
  const session = useMemo(() => ({ identity, api: createExamApi(createHttp(auth)) }), [identity, auth]);
  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error('useSession needs a SessionProvider');
  return session;
}

export const useApi = (): ExamApi => useSession().api;
