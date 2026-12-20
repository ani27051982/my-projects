// Author: Animesh Kumar Dubey
import Keycloak from "keycloak-js";
import type { Analysis } from "./Investigation";

export const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8080";
export const keycloak = new Keycloak({
  url: import.meta.env.VITE_OIDC_URL || "http://localhost:8081",
  realm: import.meta.env.VITE_OIDC_REALM || "commerce",
  clientId: import.meta.env.VITE_OIDC_CLIENT_ID || "commerce-console",
});

export type CaseItem = { id: string; disruptionType: string; summary: string; status: string; createdAt: string };
export type DisruptionType = "supplier_delay" | "carrier_outage" | "warehouse_backlog" | "inventory_shortage";
export type NewCaseBody = { disruptionType: DisruptionType; summary: string };
export type CreatedCase = { item: CaseItem; replayed: boolean };
export type CaseEvent = {
  eventId: string;
  eventType: string;
  source: string;
  entityId: string;
  summary: string;
  occurredAt: string;
  receivedAt: string;
  /** Advisory ML triage from the agent service; null when the event was not assessed. */
  urgency?: "urgent" | "routine" | "informational" | null;
  triageCategory?: string | null;
  triageCategoryMatches?: boolean | null;
  anomalyScore?: number | null;
  anomalous?: boolean | null;
};
export type ActionType = "reroute_inventory" | "split_shipment" | "substitute_sku" | "hold_for_review";
export type DecisionBody = {
  decision: "APPROVED" | "REJECTED";
  reason: string;
  actionType?: ActionType;
  estimatedCost?: number;
};
export type Decision = {
  id: string;
  caseId: string;
  decision: "APPROVED" | "REJECTED";
  reason: string;
  checkerSubject: string;
  decidedAt: string;
  actionType?: string | null;
  estimatedCost?: number | null;
  policyVersion: string;
};

export const ANALYST_ROLES = ["OPS_ANALYST", "INCIDENT_COMMANDER"];
export const APPROVER_ROLE = "APPROVER";

/** An API refusal, keeping the status and the machine-readable code the services send back. */
export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly violations: string[];

  constructor(service: string, status: number, code?: string, violations: string[] = []) {
    super(`${service} returned ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.violations = violations;
  }
}

/** Realm roles from the signed-in user's token; empty when none are present. */
export function realmRoles(): string[] {
  const roles: unknown = keycloak.tokenParsed?.realm_access?.roles;
  return Array.isArray(roles) ? roles.filter((role): role is string => typeof role === "string") : [];
}

/** Calls the API with a token that is valid for at least 30 more seconds. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  await keycloak.updateToken(30);
  return fetch(`${API_URL}${path}`, {
    ...init,
    headers: { ...(init.headers as Record<string, string> | undefined), Authorization: `Bearer ${keycloak.token}` },
  });
}

async function failure(service: string, response: Response): Promise<ApiError> {
  let code: string | undefined;
  let violations: string[] = [];
  try {
    const body = await response.json();
    if (typeof body?.code === "string") code = body.code;
    if (Array.isArray(body?.violations)) violations = body.violations.map(String);
  } catch {
    // The body is missing or not JSON; the status alone describes the failure.
  }
  return new ApiError(service, response.status, code, violations);
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
const casePath = (caseId: string) => `/api/v1/cases/${encodeURIComponent(caseId)}`;

export async function listCases(): Promise<CaseItem[]> {
  const response = await apiFetch("/api/v1/cases");
  if (!response.ok) throw await failure("Case service", response);
  return response.json();
}

/** Creates a case; the same idempotency key returns the first case again instead of a second one. */
export async function createCase(body: NewCaseBody, idempotencyKey: string): Promise<CreatedCase> {
  const request = json(body);
  const response = await apiFetch("/api/v1/cases", {
    ...request,
    headers: { ...(request.headers as Record<string, string>), "Idempotency-Key": idempotencyKey },
  });
  if (!response.ok) throw await failure("Case service", response);
  return { item: await response.json(), replayed: response.headers.get("Idempotent-Replayed") === "true" };
}

export async function investigate(caseId: string, body: unknown): Promise<Analysis> {
  const response = await apiFetch(`${casePath(caseId)}/investigations`, json(body));
  if (!response.ok) throw await failure("Investigation service", response);
  return response.json();
}

export async function loadEvents(caseId: string): Promise<CaseEvent[]> {
  const response = await apiFetch(`${casePath(caseId)}/events`);
  if (!response.ok) throw await failure("Timeline service", response);
  return response.json();
}

export async function recordDecision(caseId: string, body: DecisionBody): Promise<Decision> {
  const response = await apiFetch(`${casePath(caseId)}/approvals`, json(body));
  if (!response.ok) throw await failure("Approval service", response);
  return response.json();
}
