// Author: Animesh Kumar Dubey
import { FormEvent, useState } from "react";

export type AgentMessage = {
  id: string;
  round: number;
  sender: string;
  recipient: string;
  kind: string;
  content: string;
  in_reply_to?: string | null;
  cited_chunk_ids: string[];
};

export type Simulation = {
  action_type: string;
  orders_at_risk: number;
  orders_protected: number;
  expected_delay_hours_before: number;
  expected_delay_hours_after: number;
  estimated_cost: number;
  assumptions: string[];
  synthetic: boolean;
};

type Recommendation = {
  action_type: string;
  rationale: string;
  expected_benefit: string;
  estimated_cost: string;
  simulation?: Simulation | null;
};

export type Analysis = {
  status: string;
  risk_band: string;
  model_calls: number;
  findings: { agent: string; status: string; summary: string }[];
  recommendations: Recommendation[];
  conversation: AgentMessage[];
};

type Props = {
  caseId: string;
  investigate: (caseId: string, body: unknown) => Promise<Analysis>;
};

const SOURCES = ["order", "inventory", "warehouse", "carrier", "supplier"];
const label = (name: string) => name.replaceAll("_", " ");
const number = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 2 });

/** What the what-if simulation expects this option to change. */
function SimulationSummary({ simulation }: { simulation: Simulation }) {
  return (
    <div className="simulation" role="group" aria-label="Simulation">
      <span>Protects {number(simulation.orders_protected)} of {number(simulation.orders_at_risk)} orders at risk</span>
      <span>Delay {number(simulation.expected_delay_hours_before)} h → {number(simulation.expected_delay_hours_after)} h</span>
      <span>Estimated cost {number(simulation.estimated_cost)}</span>
      {simulation.synthetic && <span className="tag">synthetic data</span>}
      {simulation.assumptions.length > 0 && <small>Assumes {simulation.assumptions.join("; ")}</small>}
    </div>
  );
}

/** Starts an investigation for one case and shows how the agents talked it through. */
export function Investigation({ caseId, investigate }: Props) {
  const [skus, setSkus] = useState("");
  const [region, setRegion] = useState("");
  const [source, setSource] = useState("supplier");
  const [entity, setEntity] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Analysis | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const affectedSkus = skus.split(",").map((sku) => sku.trim()).filter(Boolean);
      setResult(
        await investigate(caseId, {
          affectedSkus,
          region: region.trim(),
          signals: [
            {
              source,
              entity_id: entity.trim() || affectedSkus[0] || caseId,
              description: description.trim(),
              observed_at: new Date().toISOString(),
            },
          ],
        }),
      );
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Investigation failed. Please retry.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="investigation" aria-label="Investigation">
      <form onSubmit={submit}>
        <label>Affected SKUs<input value={skus} onChange={(e) => setSkus(e.target.value)} placeholder="SKU-1, SKU-2" required /></label>
        <label>Region<input value={region} onChange={(e) => setRegion(e.target.value)} placeholder="west" required /></label>
        <label>Signal source<select value={source} onChange={(e) => setSource(e.target.value)}>{SOURCES.map((item) => <option key={item}>{item}</option>)}</select></label>
        <label>Entity<input value={entity} onChange={(e) => setEntity(e.target.value)} placeholder="supplier-7" /></label>
        <label className="wide">What was observed<input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Shipment ETA moved by two days" required /></label>
        <button type="submit" disabled={busy}>{busy ? "Agents are working…" : "Run investigation"}</button>
      </form>
      {error && <p className="notice">{error}</p>}
      {result && (
        <div className="analysis">
          <p className="eyebrow">RESULT · RISK {result.risk_band.toUpperCase()} · {result.model_calls} AI CALLS</p>
          <h3>{result.status === "recommendations_ready" ? "Recovery options for human approval" : "Not enough evidence to recommend an action"}</h3>
          <ul className="options">
            {result.recommendations.map((option, index) => (
              <li key={index}><strong>{label(option.action_type)}</strong> {option.rationale} <small>Needs approval · {option.estimated_cost}</small>
                {option.simulation && <SimulationSummary simulation={option.simulation} />}
              </li>
            ))}
          </ul>
          <p className="eyebrow">AGENT CONVERSATION</p>
          <ol className="conversation">
            {result.conversation.map((message) => (
              <li key={message.id} className={`msg ${message.kind}`}>
                <span className="who">{label(message.sender)} → {label(message.recipient)}</span>
                <span className="kind">{message.kind}</span>
                <p>{message.content}</p>
                {message.cited_chunk_ids.length > 0 && <small>Cites {message.cited_chunk_ids.join(", ")}</small>}
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}
