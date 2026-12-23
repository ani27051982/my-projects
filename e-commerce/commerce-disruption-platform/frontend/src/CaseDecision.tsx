// Author: Animesh Kumar Dubey
import { FormEvent, useCallback, useEffect, useState } from "react";
import { AnalysisView } from "./Analysis";
import { ACTION_TYPES, Approval } from "./Approval";
import { ActionType, CaseDetail, closeCase, Decision, InvestigationRun, latestInvestigation, loadCase, Outcome } from "./api";

type Props = { caseId: string; canDecide: boolean; canClose: boolean; /** The list shows the status. */ onStatus: () => void };

const actionLabel = (value: string) => ACTION_TYPES.find((item) => item.value === value)?.label ?? value.replaceAll("_", " ");
const amount = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 2 });

/** The human side of a case: the evidence, the decision of the checker, and how it turned out. */
export function CaseDecision({ caseId, canDecide, canClose, onStatus }: Props) {
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  const [run, setRun] = useState<InvestigationRun | null>(null);
  const [error, setError] = useState("");
  const [round, setRound] = useState(0);

  useEffect(() => {
    let active = true;
    Promise.all([loadCase(caseId), latestInvestigation(caseId, true)])
      .then(([item, newest]) => {
        if (!active) return;
        setDetail(item);
        setRun(newest);
      })
      .catch((failure) => active && setError(failure instanceof Error ? failure.message : "Could not load the case. Please retry."));
    return () => {
      active = false;
    };
  }, [caseId, round]);

  const changed = useCallback(() => {
    setRound((value) => value + 1);
    onStatus();
  }, [onStatus]);

  const analysis = run?.result;
  const costs = Object.fromEntries(
    (analysis?.recommendations ?? []).flatMap((option) => (option.simulation ? [[option.action_type as ActionType, option.simulation.estimated_cost]] : [])),
  );
  return (
    <section className="form-panel" aria-label="Case decision">
      {error && <p className="notice" role="alert">{error}</p>}
      {!detail && !error && <p className="notice">Loading the case…</p>}
      {detail?.decision && <DecisionRecord decision={detail.decision} />}
      {detail?.outcome && <OutcomeRecord outcome={detail.outcome} />}
      {detail?.status === "DECIDED" && canClose && <OutcomeForm caseId={caseId} onClosed={changed} />}
      {detail && (analysis ? <AnalysisView analysis={analysis} /> : <p className="notice">No investigation has finished for this case.</p>)}
      {detail?.status === "OPEN" && canDecide && <Approval caseId={caseId} investigationId={run?.id} costs={costs} onChanged={changed} />}
    </section>
  );
}

function DecisionRecord({ decision }: { decision: Decision }) {
  return (
    <div className="decision-result" role="status">
      <p className="eyebrow">DECISION RECORDED{decision.policyVersion ? ` · POLICY ${decision.policyVersion}` : ""}</p>
      <strong>{decision.decision === "APPROVED" ? "Approved" : "Rejected"}</strong> by {decision.checkerSubject} · {new Date(decision.decidedAt).toLocaleString()}
      {decision.actionType && <p>{actionLabel(decision.actionType)} · estimated cost {amount(decision.estimatedCost ?? 0)}</p>}
      <p>{decision.reason}</p>
    </div>
  );
}

function OutcomeRecord({ outcome }: { outcome: Outcome }) {
  return (
    <div className="decision-result outcome">
      <p className="eyebrow">WHAT HAPPENED</p>
      <p>{outcome.stockoutHours === null ? "The stock did not run out." : `The stock ran out after ${amount(outcome.stockoutHours)} hours.`} Orders were {amount(outcome.delayHours)} hours late.</p>
      {outcome.notes && <p>{outcome.notes}</p>}
    </div>
  );
}

/** Closes a decided case. The forecast and risk models learn from these figures. */
function OutcomeForm({ caseId, onClosed }: { caseId: string; onClosed: () => void }) {
  const [ranOut, setRanOut] = useState(false);
  const [stockout, setStockout] = useState("");
  const [delay, setDelay] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await closeCase(caseId, {
        ...(ranOut && { stockoutHours: Number(stockout) }),
        delayHours: Number(delay),
        ...(notes.trim() && { notes: notes.trim() }),
      });
      onClosed();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not close the case. Please retry.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label="Outcome" className="outcome-form">
      <label className="choice"><input type="checkbox" checked={ranOut} onChange={(e) => setRanOut(e.target.checked)} /> The stock ran out</label>
      {ranOut && <label>After how many hours<input type="number" min={0} max={8760} step="any" value={stockout} onChange={(e) => setStockout(e.target.value)} required /></label>}
      <label>Orders late by (hours)<input type="number" min={0} max={8760} step="any" value={delay} onChange={(e) => setDelay(e.target.value)} placeholder="0" required /></label>
      <label className="wide">Notes<input value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={1000} placeholder="Transfer arrived a day early" /></label>
      <button type="submit" disabled={busy}>{busy ? "Closing…" : "Close case"}</button>
      {error && <p className="notice wide" role="alert">{error}</p>}
    </form>
  );
}
