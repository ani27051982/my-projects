// Author: Animesh Kumar Dubey
import type { AuthSource } from '../api/http';
import type { Role } from '../api/types';

export interface Identity {
  userId: string;
  name: string;
  roles: Role[];
}

const ROLES: readonly string[] = [
  'controller', 'scheduler', 'viewer', 'rules-owner', 'ml-owner', 'dispatcher', 'crew',
] satisfies Role[];

export const isRole = (value: unknown): value is Role => typeof value === 'string' && ROLES.includes(value);

/** Keycloak puts realm roles, composites expanded, in realm_access.roles. */
export function rolesFrom(claims: Record<string, unknown>): Role[] {
  const realm = claims.realm_access as { roles?: unknown } | undefined;
  const raw = Array.isArray(realm?.roles) ? realm.roles : [];
  return raw.filter(isRole);
}

/** Approving or rejecting a plan needs the controller role in crew-ops-api; a dispatcher holds it as a composite. */
export const canDecide = (identity: Identity): boolean => identity.roles.includes('controller');
export const canOpenScenario = (identity: Identity): boolean =>
  identity.roles.some((role) => role === 'controller' || role === 'scheduler');
export const canReviewNotams = (identity: Identity): boolean =>
  identity.roles.some((role) => role === 'controller' || role === 'scheduler' || role === 'dispatcher');
/** briefing-service takes a request from the same roles as notam-service; others only read. */
export const canWriteBriefings = canReviewNotams;

/** Stand-ins for a sign-in in demo mode, where the console runs on its own sample data. */
export const PERSONAS: readonly Identity[] = [
  { userId: 'dispatcher-1', name: 'Dispatcher 1', roles: ['dispatcher', 'controller'] },
  { userId: 'scheduler-1', name: 'Scheduler 1', roles: ['scheduler'] },
  { userId: 'viewer-1', name: 'Viewer 1', roles: ['viewer'] },
];

export const noAuth: AuthSource = { headers: () => Promise.resolve({}), onRejected: () => undefined };
