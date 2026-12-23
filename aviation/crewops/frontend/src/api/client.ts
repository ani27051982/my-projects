// Author: Animesh Kumar Dubey
import type {
  ApprovalResult, Briefing, NotamProposal, NotamReviewItem, RiskBoard, RiskItem, Scenario, ScenarioDetail,
} from './types';

/** Everything the console asks of the gateway. The HTTP client and the demo data both implement it. */
export interface CrewOpsApi {
  riskBoard(): Promise<RiskBoard>;
  scenarios(): Promise<Scenario[]>;
  scenario(id: string): Promise<ScenarioDetail>;
  openScenario(clusterId: string, risks: RiskItem[]): Promise<Scenario>;
  approve(scenarioId: string, optionId: string, idempotencyKey: string): Promise<ApprovalResult>;
  reject(scenarioId: string, reason: string): Promise<Scenario>;
  resolve(scenarioId: string): Promise<Scenario>;
  notamQueue(): Promise<NotamReviewItem[]>;
  confirmNotam(notamId: string, reviewer: string): Promise<unknown>;
  correctNotam(notamId: string, reviewer: string, fields: NotamProposal): Promise<unknown>;
  briefings(shiftId: string): Promise<Briefing[]>;
  createBriefing(shiftId: string, audience: string): Promise<Briefing>;
}

/** Paths as the api-gateway routes them: /api/v1 to crew-ops-api, /notams and /briefings to the Python services. */
export const PATHS = {
  risks: '/api/v1/risks',
  scenarios: '/api/v1/scenarios',
  stream: '/api/v1/stream',
  notams: '/notams',
  briefings: '/briefings',
} as const;
