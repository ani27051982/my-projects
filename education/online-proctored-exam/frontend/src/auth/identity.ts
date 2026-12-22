// Author: Animesh Kumar Dubey
import type { AuthSource } from '../api/http';
import type { Role } from '../api/types';

export interface Identity {
  tenantId: string;
  userId: string;
  role: Role;
  name: string;
}

const ROLES: readonly string[] = ['student', 'instructor', 'reviewer', 'admin'] satisfies Role[];
export const isRole = (value: unknown): value is Role => typeof value === 'string' && ROLES.includes(value);

const persona = (userId: string, role: Role, name: string): Identity =>
  ({ tenantId: 'demo-tenant', userId, role, name });

/** Stand-ins for a sign-in on your own computer. The API accepts them only in its `local` profile. */
export const PERSONAS: readonly Identity[] = [
  persona('student-1', 'student', 'Student 1'),
  persona('student-2', 'student', 'Student 2'),
  persona('instructor-1', 'instructor', 'Instructor 1'),
  persona('reviewer-1', 'reviewer', 'Reviewer 1'),
  persona('reviewer-2', 'reviewer', 'Reviewer 2'),
];

export function personaAuth(identity: Identity): AuthSource {
  const headers = {
    'X-Tenant-ID': identity.tenantId, 'X-User-ID': identity.userId, 'X-User-Role': identity.role,
  };
  return { headers: async () => headers, onRejected: () => undefined };
}
