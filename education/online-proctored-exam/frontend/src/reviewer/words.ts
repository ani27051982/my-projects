// Author: Animesh Kumar Dubey
import type { AppealOutcome, CaseStatus, Outcome, ReviewCase, RiskSignal } from '../api/types';

export const STATUS_WORDS: Record<CaseStatus, string> = {
  open: 'Open', decided: 'Decided', appealed: 'Appealed', closed: 'Closed',
};

export const SOURCE_WORDS: Record<ReviewCase['source'], string> = {
  risk_model: 'Signals', manual: 'Opened by a person',
};

export const OUTCOME_WORDS: Record<Outcome, string> = {
  no_action: 'No action',
  needs_follow_up: 'Needs a follow-up',
  confirmed_violation: 'Rule broken',
};

export const APPEAL_WORDS: Record<AppealOutcome, string> = {
  upheld: 'Keep the first decision', overturned: 'Take the first decision back',
};

/** Rounding must not turn a high score into a certain one. */
export function scoreText(score: number | null): string {
  if (score === null) return 'None';
  return score < 1 && score >= 0.995 ? 'over 0.99' : score.toFixed(2);
}

export function scoreInWords({ score, threshold, requires_human_review }: RiskSignal): string {
  const compared = score >= threshold ? 'at or above' : 'below';
  const meaning = requires_human_review
    ? 'The signals are worth a look by a person.'
    : 'The signals alone would not have asked for a review.';
  return `The score is ${scoreText(score)} of 1, ${compared} the review line of ${scoreText(threshold)}. ${meaning}`;
}

/** The words policies use for what the model measures. The search compares words, so the model's own would miss. */
const POLICY_TERMS: Record<string, string> = {
  focus_loss_per_min: 'other windows and tabs',
  focus_away_share: 'other windows and tabs',
  fullscreen_exit_per_min: 'other windows and tabs',
  paste_per_min: 'pasting text',
  face_missing_share: 'missing face in poor light',
  multiple_faces_share: 'other people in the room',
  gaze_away_share: 'look away to think',
  voice_share: 'voices from next door',
  typing_rhythm_shift: 'typing rhythm',
};

/** A starting point for the policy search: the two things that raised the score most. */
export function policyQuery(risk: RiskSignal | null): string {
  const terms = risk?.reasons.slice(0, 2).map(({ feature, label }) => POLICY_TERMS[feature] ?? label) ?? [];
  return [...new Set(terms)].join(', ');
}
