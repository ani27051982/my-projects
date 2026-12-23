// Author: Animesh Kumar Dubey
import { FormEvent, useState } from "react";
import { ActionType, ApiError, DecisionBody, recordDecision } from "./api";

export const ACTION_TYPES: { value: ActionType; label: string }[] = [
  { value: "reroute_inventory", label: "Reroute inventory" },
  { value: "split_shipment", label: "Split shipment" },
  { value: "substitute_sku", label: "Substitute SKU" },
  { value: "hold_for_review", label: "Hold for review" },
];

type Props = {
  caseId: string;
  /** The investigation on screen. The service refuses the decision when there is a newer one. */
  investigationId?: string;
  /** What the simulation expects each option to cost, to start from. */
  costs?: Partial<Record<ActionType, number>>;
  /** Called when the case has changed: decided here, decided by someone else, or investigated again. */
  onChanged: () => void;
};

type Problem = { message: string; violations: string[] };

/** Turns an approval failure into words an approver can act on. */
export function describeFailure(failure: unknown): Problem {
  const plain = (message: string): Problem => ({ message, violations: [] });
  if (!(failure instanceof ApiError)) return plain("Could not record the decision. Please retry.");
  if (failure.status === 403 && failure.code === "MAKER_CHECKER_SEPARATION_REQUIRED") {
    return plain("You created this case, so another approver has to decide it.");
  }
  if (failure.status === 403) return plain("Your account is not allowed to decide cases. The approver role is required.");
  if (failure.code === "NEWER_INVESTIGATION_EXISTS") {
    return plain("A newer investigation has finished. Read its result, which is shown now, and decide again.");
  }
  if (failure.status === 409) return plain("A decision has already been recorded for this case.");
  if (failure.status === 422) return { message: "The decision does not meet policy:", violations: failure.violations };
  if (failure.status === 400) return plain("The decision was not accepted. Check the fields and retry.");
  return plain(`Could not record the decision (${failure.message}). Please retry.`);
}

/** Lets an approver record the human decision on a case, as the checker. */
export function Approval({ caseId, investigationId, costs = {}, onChanged }: Props) {
  const first = ACTION_TYPES.find((item) => costs[item.value] !== undefined)?.value ?? "reroute_inventory";
  const costOf = (action: ActionType) => String(costs[action] ?? "");
  const [decision, setDecision] = useState<DecisionBody["decision"]>("APPROVED");
  const [actionType, setActionType] = useState<ActionType>(first);
  const [cost, setCost] = useState(costOf(first));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [seen, setSeen] = useState(investigationId);
  const approving = decision === "APPROVED";
  if (seen !== investigationId) {
    // Newer evidence is on screen, so the action and its cost start from that.
    setSeen(investigationId);
    choose(first);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem(null);
    const body: DecisionBody = approving
      ? { decision, reason: reason.trim(), actionType, estimatedCost: Number(cost) }
      : { decision, reason: reason.trim() };
    if (investigationId) body.investigationId = investigationId;
    try {
      await recordDecision(caseId, body);
      onChanged();
    } catch (failure) {
      setProblem(describeFailure(failure));
      if (failure instanceof ApiError && failure.status === 409) onChanged();
    } finally {
      setBusy(false);
    }
  }

  function choose(action: ActionType) {
    setActionType(action);
    setCost(costOf(action));
  }

  return (
    <div className="form-panel">
      <form onSubmit={submit} aria-label="Your decision">
        <fieldset>
          <legend>Decision</legend>
          <label className="choice"><input type="radio" name={`decision-${caseId}`} value="APPROVED" checked={approving} onChange={() => setDecision("APPROVED")} /> Approve</label>
          <label className="choice"><input type="radio" name={`decision-${caseId}`} value="REJECTED" checked={!approving} onChange={() => setDecision("REJECTED")} /> Reject</label>
        </fieldset>
        {approving && (
          <>
            <label>Recovery action
              <select value={actionType} onChange={(e) => choose(e.target.value as ActionType)}>
                {ACTION_TYPES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
              </select>
            </label>
            <label>Estimated cost
              <input type="number" min={0} step="0.01" value={cost} onChange={(e) => setCost(e.target.value)} placeholder="1200" required />
            </label>
          </>
        )}
        <label className="wide">Reason
          <textarea value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} rows={2} placeholder="Stock at DC-2 covers the gap" required />
        </label>
        <button type="submit" disabled={busy}>{busy ? "Recording…" : "Record decision"}</button>
      </form>
      {problem && (
        <div className="notice" role="alert">
          <p>{problem.message}</p>
          {problem.violations.length > 0 && <ul className="violations">{problem.violations.map((item) => <li key={item}>{item}</li>)}</ul>}
        </div>
      )}
    </div>
  );
}
