// Author: Animesh Kumar Dubey
// Shapes of the gateway's JSON answers. The services write snake_case, so these do too.

export type Role = 'controller' | 'scheduler' | 'viewer' | 'rules-owner' | 'ml-owner' | 'dispatcher' | 'crew';

/** DUTY_BREACH or MISSED_CONNECTION today; kept open so a new kind still shows. */
export type RiskType = string;

export interface RiskItem {
  risk_id: string;
  crew_id: string;
  type: RiskType;
  probability: number;
  pairing_id: string;
  leg_ids: string[];
  cluster_id: string;
}

export interface RiskBoard {
  run_id: string | null;
  generated_at: string | null;
  threshold: number | null;
  items: RiskItem[];
  stale: boolean;
}

export type ScenarioStatus = 'REQUESTED' | 'OPTIONS_READY' | 'APPLYING' | 'NO_LEGAL_PLAN' | 'EXPIRED' | 'APPLIED' | 'REJECTED';

export interface Scenario {
  scenario_id: string;
  cluster_id: string;
  risk_ids: string[];
  crew_ids: string[];
  status: ScenarioStatus;
  deadline: string;
  created_at: string;
  updated_at: string;
  roster_version: number;
}

export type ChangeType = 'SWAP' | 'RESERVE' | 'DEADHEAD' | 'CANCEL';

export interface Change {
  type: ChangeType;
  pairing_id: string | null;
  /** In a RESERVE change: the crew who leaves the pairing. */
  crew_id: string | null;
  /** In a RESERVE change: the reserve who takes it. */
  other_crew_id: string | null;
  other_pairing_id: string | null;
  leg_id: string | null;
}

export interface RecoveryOption {
  option_id: string;
  scenario_id: string;
  rank: number;
  cost: number;
  robustness: number;
  crews_changed: number;
  changes: Change[];
  explanation: string;
}

export interface ScenarioDetail {
  scenario: Scenario;
  options: RecoveryOption[];
}

export type DecisionOutcome = 'APPLIED' | 'REJECTED_VERSION' | 'REJECTED_GUARD' | 'INVALID_PLAN';

export interface RosterViolation {
  crew_id: string;
  code: string;
  detail: string;
}

export interface ApprovalResult {
  decision_id: string;
  scenario_id: string;
  option_id: string;
  outcome: DecisionOutcome;
  roster_version?: number;
  current_version?: number;
  violations?: RosterViolation[];
  /** With INVALID_PLAN: what no longer fits. */
  reason?: string;
  resolve_required: boolean;
  replayed: boolean;
}

export interface NotamProposal {
  notam_id?: string;
  airport?: string;
  type?: string;
  runway?: string | null;
  taxiway?: string | null;
  start?: string;
  end?: string;
  capacity_effect?: string;
  capacity_reduction_pct?: number;
  confidence?: number;
}

export interface NotamReviewItem {
  notam_id: string;
  station: string;
  text: string;
  proposal: NotamProposal | null;
  reasons: string[];
  status: 'OPEN' | 'RESOLVED';
  created_at?: string;
}

export interface Briefing {
  briefing_id: string;
  shift_id: string;
  audience: string;
  version: number;
  text: string;
  grounded: boolean;
  template_fallback: boolean;
  ungrounded: string[];
  created_at: string;
}

/** A message on the live feed. `scenario` carries a Scenario or a ScenarioDetail. */
export interface LiveEvent {
  type: string;
  data: unknown;
}
