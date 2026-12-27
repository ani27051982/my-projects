// Author: Animesh Kumar Dubey
import { ApiError, describeError } from './http';
import type { CrewOpsApi } from './client';
import type {
  ApprovalResult, Briefing, NotamProposal, NotamReviewItem, RecoveryOption, RiskBoard, RiskItem, Scenario,
  ScenarioDetail,
} from './types';

const leg = (flight: string, origin: string, hhmm: string) => `CX${flight}-${origin}-20260115T${hhmm}`;

const risk = (n: number, crew: string, type: string, probability: number, cluster: string, legs: string[]): RiskItem => ({
  risk_id: `risk-${n}`, crew_id: crew, type, probability, pairing_id: `P-${crew.slice(-3)}`, leg_ids: legs, cluster_id: cluster,
});

/** A stormy afternoon at Chicago, made up for the demo. */
export function sampleBoard(): RiskBoard {
  return {
    run_id: 'run-20260115T1400',
    generated_at: '2026-01-15T14:00:00Z',
    threshold: 0.3,
    stale: false,
    items: [
      risk(1, 'C-1042', 'DUTY_BREACH', 0.71, 'ORD-1', [leg('1203', 'ORD', '1340'), leg('1388', 'LGA', '1655'), leg('1391', 'ORD', '1940')]),
      risk(2, 'C-1043', 'DUTY_BREACH', 0.64, 'ORD-1', [leg('1203', 'ORD', '1340'), leg('1388', 'LGA', '1655')]),
      risk(3, 'C-2210', 'MISSED_CONNECTION', 0.48, 'ORD-1', [leg('411', 'DEN', '1210'), leg('412', 'ORD', '1515'), leg('877', 'BOS', '1820')]),
      risk(4, 'C-3307', 'DUTY_BREACH', 0.37, 'ATL-2', [leg('220', 'ATL', '1450'), leg('221', 'MIA', '1735')]),
      risk(5, 'C-3308', 'MISSED_CONNECTION', 0.33, 'ATL-2', [leg('905', 'CLT', '1300'), leg('906', 'ATL', '1500')]),
      risk(6, 'C-4401', 'DUTY_BREACH', 0.31, 'DFW-3', [leg('630', 'DFW', '1600'), leg('631', 'PHX', '1900')]),
    ],
  };
}

const option = (scenario: string, rank: number, cost: number, robustness: number, explanation: string,
  changes: RecoveryOption['changes']): RecoveryOption => ({
  option_id: `${scenario}-opt-${rank}`, scenario_id: scenario, rank, cost, robustness,
  crews_changed: new Set(changes.flatMap((c) => [c.crew_id, c.other_crew_id]).filter(Boolean)).size, changes, explanation,
});

const swap = (crew: string, pairing: string, other: string, otherPairing: string) =>
  ({ type: 'SWAP' as const, crew_id: crew, pairing_id: pairing, other_crew_id: other, other_pairing_id: otherPairing, leg_id: null });
/** The reserve takes over the pairing of the crew who leaves it. */
const reserve = (reserveCrew: string, crew: string, pairing: string) =>
  ({ type: 'RESERVE' as const, crew_id: crew, pairing_id: pairing, other_crew_id: reserveCrew, other_pairing_id: null, leg_id: null });

/** The CrewOpsApi on sample data, for demo mode and tests. Changes last until the page reloads. */
export class DemoApi implements CrewOpsApi {
  board = sampleBoard();
  details = new Map<string, ScenarioDetail>();
  queue: NotamReviewItem[] = [
    {
      notam_id: 'A0412/26', station: 'KORD', status: 'OPEN', created_at: '2026-01-15T13:20:00Z',
      text: 'A0412/26 NOTAMN Q) KZAU/QMRLC/IV/NBO/A/000/999 A) KORD B) 2601151500 C) 2601152100 E) RWY 10L/28R CLSD SNOW REMOVAL',
      proposal: { airport: 'KORD', type: 'RWY_CLOSED', runway: '10L/28R', start: '2026-01-15T15:00:00Z', end: '2026-01-15T21:00:00Z', capacity_effect: 'REDUCED', capacity_reduction_pct: 25, confidence: 0.72 },
      reasons: ['confidence 0.72 is below 0.80'],
    },
    {
      notam_id: 'A0415/26', station: 'KATL', status: 'OPEN', created_at: '2026-01-15T13:41:00Z',
      text: 'A0415/26 NOTAMN A) KATL B) 2601151400 C) 2601151800EST E) ILS RWY 27L U/S',
      proposal: { airport: 'KATL', type: 'ILS_US', runway: '27L', start: '2026-01-15T14:00:00Z', end: '2026-01-15T18:00:00Z', capacity_effect: 'REDUCED', capacity_reduction_pct: 10, confidence: 0.86 },
      reasons: ['end time is estimated'],
    },
  ];
  briefingStore: Briefing[] = [];
  private next = 1;

  constructor() {
    const id = 'scn-ORD-1';
    this.details.set(id, {
      scenario: {
        scenario_id: id, cluster_id: 'ORD-1', risk_ids: ['risk-1', 'risk-2', 'risk-3'], crew_ids: ['C-1042', 'C-1043', 'C-2210'],
        status: 'OPTIONS_READY', deadline: '2026-01-15T14:02:00Z', created_at: '2026-01-15T14:01:00Z',
        updated_at: '2026-01-15T14:01:40Z', roster_version: 418,
      },
      options: [
        option(id, 1, 3200, 0.91, 'Swap C-1042 with reserve-qualified C-1180, who is rested and based at ORD.', [swap('C-1042', 'P-042', 'C-1180', 'P-180')]),
        option(id, 2, 4100, 0.86, 'Call out reserve C-9001 for C-1043 and swap C-2210 onto a later BOS pairing.', [reserve('C-9001', 'C-1043', 'P-043'), swap('C-2210', 'P-210', 'C-2215', 'P-215')]),
        option(id, 3, 5800, 0.8, 'Call out two reserves; costs more, changes the fewest pairings.', [reserve('C-9001', 'C-1042', 'P-042'), reserve('C-9002', 'C-1043', 'P-043')]),
      ],
    });
  }

  riskBoard(): Promise<RiskBoard> {
    return Promise.resolve(structuredClone(this.board));
  }

  scenarios(): Promise<Scenario[]> {
    return Promise.resolve([...this.details.values()].map((detail) => structuredClone(detail.scenario)));
  }

  scenario(id: string): Promise<ScenarioDetail> {
    const detail = this.details.get(id);
    return detail ? Promise.resolve(structuredClone(detail)) : Promise.reject(this.notFound());
  }

  openScenario(clusterId: string, risks: RiskItem[]): Promise<Scenario> {
    const id = `scn-${clusterId}-${this.next++}`;
    const now = new Date().toISOString();
    const scenario: Scenario = {
      scenario_id: id, cluster_id: clusterId, risk_ids: risks.map((r) => r.risk_id), crew_ids: risks.map((r) => r.crew_id),
      status: 'REQUESTED', deadline: now, created_at: now, updated_at: now, roster_version: 418,
    };
    this.details.set(id, { scenario, options: [] });
    return Promise.resolve(structuredClone(scenario));
  }

  approve(scenarioId: string, optionId: string, idempotencyKey: string): Promise<ApprovalResult> {
    const detail = this.details.get(scenarioId);
    if (!detail) return Promise.reject(this.notFound());
    if (detail.scenario.status !== 'OPTIONS_READY') {
      return Promise.reject(new ApiError(409, 'HTTP_409', `scenario ${scenarioId} is ${detail.scenario.status}`));
    }
    detail.scenario.status = 'APPLIED';
    return Promise.resolve({
      decision_id: `dec-${idempotencyKey.slice(0, 8)}`, scenario_id: scenarioId, option_id: optionId, outcome: 'APPLIED',
      roster_version: detail.scenario.roster_version + 1, resolve_required: false, replayed: false,
    });
  }

  reject(scenarioId: string): Promise<Scenario> {
    return this.setStatus(scenarioId, 'REJECTED');
  }

  resolve(scenarioId: string): Promise<Scenario> {
    return this.setStatus(scenarioId, 'REQUESTED');
  }

  notamQueue(): Promise<NotamReviewItem[]> {
    return Promise.resolve(structuredClone(this.queue.filter((item) => item.status === 'OPEN')));
  }

  confirmNotam(notamId: string): Promise<unknown> {
    return this.close(notamId);
  }

  correctNotam(notamId: string, fields: NotamProposal): Promise<unknown> {
    const item = this.queue.find((entry) => entry.notam_id === notamId);
    if (item) item.proposal = { ...item.proposal, ...fields };
    return this.close(notamId);
  }

  briefings(shiftId: string): Promise<Briefing[]> {
    return Promise.resolve(structuredClone(this.briefingStore.filter((b) => b.shift_id === shiftId).sort((a, b) => b.version - a.version)));
  }

  createBriefing(shiftId: string, audience: string): Promise<Briefing> {
    const version = this.briefingStore.filter((b) => b.shift_id === shiftId && b.audience === audience).length + 1;
    const top = this.board.items[0];
    const briefing: Briefing = {
      briefing_id: `${shiftId}:${audience}`, shift_id: shiftId, audience, version, grounded: true,
      template_fallback: false, ungrounded: [], created_at: new Date().toISOString(),
      text: `Shift ${shiftId}. ${this.board.items.length} crews are above the ${Math.round((this.board.threshold ?? 0.3) * 100)}% threshold. `
        + (top ? `Highest: crew ${top.crew_id} at ${Math.round(top.probability * 100)}% (${top.type}). ` : '')
        + 'Runway 10L/28R at KORD is closed 15:00 to 21:00 UTC.',
    };
    this.briefingStore.push(briefing);
    return Promise.resolve(structuredClone(briefing));
  }

  private setStatus(scenarioId: string, status: Scenario['status']): Promise<Scenario> {
    const detail = this.details.get(scenarioId);
    if (!detail) return Promise.reject(this.notFound());
    detail.scenario.status = status;
    return Promise.resolve(structuredClone(detail.scenario));
  }

  private close(notamId: string): Promise<unknown> {
    const item = this.queue.find((entry) => entry.notam_id === notamId);
    if (!item) return Promise.reject(this.notFound());
    item.status = 'RESOLVED';
    return Promise.resolve({ notam_id: notamId, status: 'RESOLVED' });
  }

  private notFound(): ApiError {
    return new ApiError(404, 'HTTP_404', describeError(404, undefined));
  }
}
