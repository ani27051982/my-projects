// Author: Animesh Kumar Dubey
import { PATHS, type CrewOpsApi } from './client';
import type {
  ApprovalResult, Briefing, NotamProposal, NotamReviewItem, RiskBoard, RiskItem, Scenario, ScenarioDetail,
} from './types';

/** Where request headers come from: a signed-in user's token, or nothing in demo mode. */
export interface AuthSource {
  headers(renew?: boolean): Promise<Record<string, string>>;
  onRejected(): void;
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly body?: unknown) {
    super(message);
    this.name = 'ApiError';
  }
}

export class NetworkError extends Error {
  constructor() {
    super('The CrewOps gateway cannot be reached. Check your connection and try again.');
    this.name = 'NetworkError';
  }
}

const enc = encodeURIComponent;

/** Reads the gateway's fallback, a problem+json or a FastAPI error body into one sentence. */
export function describeError(status: number, body: unknown): string {
  if (body && typeof body === 'object') {
    const record = body as Record<string, unknown>;
    if (record.status === 'DEGRADED') {
      return record.reason === 'TIMEOUT'
        ? `${String(record.route)} took too long to answer. The work may still finish, so look again before you repeat it.`
        : `${String(record.message)} (${String(record.route)}, ${String(record.reason)})`;
    }
    const detail = record.detail ?? record.title ?? record.message ?? record.error;
    if (typeof detail === 'string' && detail) return detail;
    if (detail && typeof detail === 'object' && typeof (detail as Record<string, unknown>).error === 'string') {
      return (detail as Record<string, string>).error as string;
    }
  }
  if (status === 403) return 'Your role does not allow this.';
  if (status === 404) return 'Not found.';
  return noReason(status);
}

const isDecision = (body: unknown) => typeof (body as Partial<ApprovalResult> | undefined)?.outcome === 'string';

const noReason = (status: number) => `The gateway answered ${status}.`;

export class HttpApi implements CrewOpsApi {
  constructor(private readonly auth: AuthSource, private readonly base = '') {}

  riskBoard(): Promise<RiskBoard> {
    return this.request<RiskBoard>('GET', PATHS.risks);
  }

  scenarios(): Promise<Scenario[]> {
    return this.request<Scenario[]>('GET', `${PATHS.scenarios}?limit=100`);
  }

  scenario(id: string): Promise<ScenarioDetail> {
    return this.request<ScenarioDetail>('GET', `${PATHS.scenarios}/${enc(id)}`);
  }

  openScenario(clusterId: string, risks: RiskItem[]): Promise<Scenario> {
    return this.request<Scenario>('POST', PATHS.scenarios, {
      cluster_id: clusterId,
      crew_ids: [...new Set(risks.map((risk) => risk.crew_id))],
      risk_ids: risks.map((risk) => risk.risk_id),
    });
  }

  /** 409 and 422 with a decision in the body are answers, not errors. */
  approve(scenarioId: string, optionId: string, idempotencyKey: string): Promise<ApprovalResult> {
    return this.request<ApprovalResult>('POST', `${PATHS.scenarios}/${enc(scenarioId)}/approve`,
      { option_id: optionId }, { 'Idempotency-Key': idempotencyKey }, isDecision);
  }

  reject(scenarioId: string, reason: string): Promise<Scenario> {
    return this.request<Scenario>('POST', `${PATHS.scenarios}/${enc(scenarioId)}/reject`, { reason });
  }

  resolve(scenarioId: string): Promise<Scenario> {
    return this.request<Scenario>('POST', `${PATHS.scenarios}/${enc(scenarioId)}/resolve`);
  }

  notamQueue(): Promise<NotamReviewItem[]> {
    return this.request<NotamReviewItem[]>('GET', `${PATHS.notams}/review?status=OPEN&limit=100`);
  }

  /** The id goes in the body: it has a slash (A0412/26), and the gateway refuses an encoded one in a path. */
  confirmNotam(notamId: string): Promise<unknown> {
    return this.request('POST', `${PATHS.notams}/review/confirm`, { notam_id: notamId });
  }

  correctNotam(notamId: string, fields: NotamProposal): Promise<unknown> {
    return this.request('POST', `${PATHS.notams}/review/correct`, { notam_id: notamId, fields });
  }

  briefings(shiftId: string): Promise<Briefing[]> {
    return this.request<Briefing[]>('GET', `${PATHS.briefings}?shift_id=${enc(shiftId)}`);
  }

  createBriefing(shiftId: string, audience: string): Promise<Briefing> {
    return this.request<Briefing>('POST', PATHS.briefings, { shift_id: shiftId, audience });
  }

  private async request<T>(method: string, path: string, body?: unknown, extra: Record<string, string> = {},
    isAnswer: (body: unknown) => boolean = () => false, renew = false): Promise<T> {
    const headers: Record<string, string> = { Accept: 'application/json', ...extra, ...(await this.auth.headers(renew)) };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let response: Response;
    try {
      response = await fetch(`${this.base}${path}`, {
        method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new NetworkError();
    }
    if (response.status === 401 && !renew) return this.request<T>(method, path, body, extra, isAnswer, true);
    if (response.status === 401) {
      this.auth.onRejected();
      throw new ApiError(401, 'SIGNED_OUT', 'Your sign-in has ended.');
    }
    const parsed: unknown = await response.json().catch(() => undefined);
    if (response.ok || isAnswer(parsed)) return parsed as T;
    const message = describeError(response.status, parsed);
    // Without a reason in the body it was not the gateway or a service that answered, but a proxy in front of them.
    if (response.status >= 502 && response.status <= 504 && message === noReason(response.status)) throw new NetworkError();
    throw new ApiError(response.status, `HTTP_${response.status}`, message, parsed);
  }
}
