// Author: Animesh Kumar Dubey
import Keycloak from "keycloak-js";
import type { Analysis } from "./Analysis";

declare global {
  interface Window {
    /** Written by /config.js, which the web server fills in at its start. */
    CONSOLE_SETTINGS: { oidcUrl: string; realm: string; clientId: string };
  }
}

const { oidcUrl, realm, clientId } = window.CONSOLE_SETTINGS;
export const keycloak = new Keycloak({ url: oidcUrl, realm, clientId });

export type CaseStatus = "OPEN" | "DECIDED" | "CLOSED";
export type CaseItem = { id: string; disruptionType: string; summary: string; status: CaseStatus; createdAt: string };
export type Outcome = { stockoutHours: number | null; delayHours: number; notes: string | null; recordedBy: string; recordedAt: string };
export type OutcomeBody = { stockoutHours?: number; delayHours: number; notes?: string };
export type CaseDetail = CaseItem & { decision: Decision | null; outcome: Outcome | null };
export type InvestigationStatus = "QUEUED" | "RUNNING" | "DONE" | "INSUFFICIENT" | "FAILED";
export type InvestigationRun = {
  id: string;
  caseId: string;
  status: InvestigationStatus;
  errorCode: string | null;
  modelCalls: number;
  createdAt: string;
  finishedAt: string | null;
  result: Analysis | null;
};
export type InvestigationInput = {
  affectedSkus: string[];
  region: string;
  signals: { source: string; entity_id: string; description: string; observed_at: string; attributes?: Record<string, number> }[];
};
export type KnowledgeDocument = {
  id: string;
  sourceId: string;
  version: number;
  title: string;
  category: string;
  status: "PENDING" | "INDEXED" | "ACTIVE" | "REPLACED" | "FAILED";
  problem: string | null;
  uploadedAt: string;
};
export type UploadBody = { sourceId: string; title: string; category: string; text: string };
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
  /** The investigation whose evidence the approver had on screen. */
  investigationId?: string;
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
  policyVersion: string | null;
};

export const ANALYST_ROLES = ["OPS_ANALYST", "INCIDENT_COMMANDER"];
export const APPROVER_ROLE = "APPROVER";
/** Who the API shows cases to. */
export const READER_ROLES = [...ANALYST_ROLES, APPROVER_ROLE];
export const EDITOR_ROLES = ["KNOWLEDGE_EDITOR", "INCIDENT_COMMANDER"];
export const PAGE_SIZE = 50;

/** An API refusal, keeping the status and the machine-readable code the services send back. */
export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly violations: string[];

  constructor(service: string, status: number, code?: string, violations: string[] = []) {
    super(status === 429 ? "Too many requests. Wait a moment and try again." : `${service} returned ${status}`);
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

/** Calls the API, which has the address of the console, with a token that is valid for 30 seconds. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  await keycloak.updateToken(30);
  return fetch(path, {
    ...init,
    headers: { ...(init.headers as Record<string, string> | undefined), Authorization: `Bearer ${keycloak.token}` },
  });
}

export async function failure(service: string, response: Response): Promise<ApiError> {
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

/** One page, newest first; `before` is the createdAt of the last case of the page before. */
export async function listCases(before?: string): Promise<CaseItem[]> {
  const response = await apiFetch(`/api/v1/cases?limit=${PAGE_SIZE}${before ? `&before=${encodeURIComponent(before)}` : ""}`);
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

export async function loadCase(caseId: string): Promise<CaseDetail> {
  const response = await apiFetch(casePath(caseId));
  if (!response.ok) throw await failure("Case service", response);
  return response.json();
}

export async function closeCase(caseId: string, body: OutcomeBody): Promise<Outcome> {
  const response = await apiFetch(`${casePath(caseId)}/outcome`, json(body));
  if (!response.ok) throw await failure("Case service", response);
  return response.json();
}

/** Queues an investigation. The agents work on it in the background. */
export async function startInvestigation(caseId: string, body: InvestigationInput): Promise<InvestigationRun> {
  const response = await apiFetch(`${casePath(caseId)}/investigations`, json(body));
  if (!response.ok) throw await failure("Investigation service", response);
  return response.json();
}

/** The newest investigation of a case with its stored result, or null when there is none. */
export async function latestInvestigation(caseId: string, finishedOnly = false): Promise<InvestigationRun | null> {
  const list = await apiFetch(`${casePath(caseId)}/investigations`);
  if (!list.ok) throw await failure("Investigation service", list);
  const runs: InvestigationRun[] = await list.json();
  const newest = finishedOnly ? runs.find((run) => run.status === "DONE" || run.status === "INSUFFICIENT") : runs[0];
  return newest ? loadInvestigation(caseId, newest.id) : null;
}

export async function loadInvestigation(caseId: string, id: string): Promise<InvestigationRun> {
  const response = await apiFetch(`${casePath(caseId)}/investigations/${encodeURIComponent(id)}`);
  if (!response.ok) throw await failure("Investigation service", response);
  return response.json();
}

export async function listDocuments(): Promise<KnowledgeDocument[]> {
  const response = await apiFetch("/api/v1/knowledge/documents");
  if (!response.ok) throw await failure("Knowledge service", response);
  return response.json();
}

/** Saves a new version. It is in use once its status is ACTIVE. */
export async function uploadDocument(body: UploadBody): Promise<KnowledgeDocument> {
  const response = await apiFetch("/api/v1/knowledge/documents", json(body));
  if (!response.ok) throw await failure("Knowledge service", response);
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
