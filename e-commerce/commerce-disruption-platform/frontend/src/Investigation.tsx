// Author: Animesh Kumar Dubey
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { AnalysisView, label } from "./Analysis";
import { ApiError, InvestigationRun, latestInvestigation, loadInvestigation, startInvestigation } from "./api";
import { followInvestigation, Step } from "./stream";

type Props = { caseId: string; /** False once the case is decided: then there is nothing left to investigate. */ canStart: boolean };

const SOURCES = ["order", "inventory", "warehouse", "carrier", "supplier"];
/** Figures the agents' models can use. Left out when empty, never guessed. */
const FIGURES = [
  { name: "on_hand_units", label: "Units on hand" },
  { name: "daily_demand_units", label: "Units sold a day" },
  { name: "supplier_delay_hours", label: "Supplier delay (hours)" },
  { name: "carrier_delay_hours", label: "Carrier delay (hours)" },
  { name: "warehouse_backlog_orders", label: "Orders waiting in the warehouse" },
];
const WHY_FAILED: Record<string, string> = {
  MODEL_UNAVAILABLE: "Neither AI model answered. Try again in a few minutes.",
  TOKEN_BUDGET_USED_UP: "Your company has used its AI budget for this hour. Try again in the next hour.",
  STEP_TIMED_OUT: "One step of the agents took too long. Try again.",
  INVALID_REQUEST: "The agents could not read this request. Check the figures and try again.",
  TIMED_OUT: "The agents did not finish within ten minutes. Try again.",
};

export function describeProblem(failure: unknown): string {
  if (failure instanceof ApiError && failure.code === "INVESTIGATION_RUNNING") return "An investigation is already running for this case.";
  if (failure instanceof ApiError && failure.code === "CASE_STATUS_CONFLICT") return "This case is already decided.";
  return failure instanceof Error ? failure.message : "Investigation failed. Please retry.";
}

/** Starts an investigation for one case, shows the agents at work, and keeps the stored result. */
export function Investigation({ caseId, canStart }: Props) {
  const [skus, setSkus] = useState("");
  const [region, setRegion] = useState("");
  const [source, setSource] = useState("supplier");
  const [entity, setEntity] = useState("");
  const [description, setDescription] = useState("");
  const [figures, setFigures] = useState<Record<string, string>>({});
  const [run, setRun] = useState<InvestigationRun | null>(null);
  const [steps, setSteps] = useState<Step[]>([]);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const closed = useRef(new AbortController());

  /** Shows a finished run at once, and follows an open one to its end. */
  const show = useCallback(async (current: InvestigationRun, signal: AbortSignal) => {
    setRun(current);
    setSteps([]);
    if (current.status !== "QUEUED" && current.status !== "RUNNING") return;
    const add = (step: Step) => setSteps((seen) => [...seen, step]);
    if (await followInvestigation(caseId, current.id, add, signal)) {
      const finished = await loadInvestigation(caseId, current.id);
      if (!signal.aborted) setRun(finished);
    }
  }, [caseId]);

  const work = useCallback(async (task: (signal: AbortSignal) => Promise<void>) => {
    const { signal } = closed.current;
    setBusy(true);
    setError("");
    try {
      await task(signal);
    } catch (failure) {
      if (!signal.aborted) setError(describeProblem(failure));
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    closed.current = controller;
    void work(async (signal) => {
      const newest = await latestInvestigation(caseId);
      if (newest && !signal.aborted) await show(newest, signal);
    });
    return () => controller.abort();
  }, [caseId, show, work]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const affectedSkus = skus.split(",").map((sku) => sku.trim()).filter(Boolean);
    const known = Object.entries(figures).filter(([, value]) => value !== "").map(([name, value]) => [name, Number(value)] as const);
    void work(async (signal) => {
      const started = await startInvestigation(caseId, {
        affectedSkus,
        region: region.trim(),
        signals: [
          {
            source,
            entity_id: entity.trim() || affectedSkus[0] || caseId,
            description: description.trim(),
            observed_at: new Date().toISOString(),
            attributes: Object.fromEntries(known),
          },
        ],
      });
      await show(started, signal);
    });
  }

  const open = run?.status === "QUEUED" || run?.status === "RUNNING";
  return (
    <section className="investigation" aria-label="Investigation">
      {canStart && !open && (
        <form onSubmit={submit}>
          <label>Affected SKUs<input value={skus} onChange={(e) => setSkus(e.target.value)} placeholder="SKU-1, SKU-2" required /></label>
          <label>Region<input value={region} onChange={(e) => setRegion(e.target.value)} placeholder="west" required /></label>
          <label>Signal source<select value={source} onChange={(e) => setSource(e.target.value)}>{SOURCES.map((item) => <option key={item}>{item}</option>)}</select></label>
          <label>Entity<input value={entity} onChange={(e) => setEntity(e.target.value)} placeholder="supplier-7" /></label>
          <label className="wide">What was observed<input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Shipment ETA moved by two days" required /></label>
          <details className="wide">
            <summary>Figures you know (optional)</summary>
            <div className="figures">
              {FIGURES.map(({ name, label: text }) => (
                <label key={name}>{text}<input type="number" min={0} value={figures[name] ?? ""} onChange={(e) => setFigures({ ...figures, [name]: e.target.value })} /></label>
              ))}
            </div>
          </details>
          <button type="submit" disabled={busy}>{run ? "Run a new investigation" : "Run investigation"}</button>
        </form>
      )}
      {error && <p className="notice" role="alert">{error}</p>}
      {open && (
        <div className="progress" role="status">
          <p className="eyebrow">{steps.length ? "AGENTS AT WORK" : "WAITING FOR AN AGENT TEAM"}</p>
          <p className="notice">You can close this page. The work goes on, and the result is stored with the case.</p>
          <ol className="conversation">{steps.map((step) => <li key={step.seq} className={`msg ${step.kind}`}><span className="who">{label(step.agent)}</span><span className="kind">{step.kind}</span><p>{step.text}</p></li>)}</ol>
        </div>
      )}
      {run?.status === "FAILED" && <p className="notice" role="alert">{WHY_FAILED[run.errorCode ?? ""] ?? "The investigation failed. Try again."}</p>}
      {run?.result && <AnalysisView analysis={run.result} />}
      {!busy && !run && !canStart && <p className="notice">This case was decided without an investigation.</p>}
    </section>
  );
}
