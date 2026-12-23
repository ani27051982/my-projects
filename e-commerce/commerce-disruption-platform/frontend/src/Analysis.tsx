// Author: Animesh Kumar Dubey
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

type Evidence = { chunk_id: string; source_id: string; title: string; excerpt: string };

export type Analysis = {
  status: string;
  risk_band: string;
  model_calls: number;
  findings: { agent: string; status: string; summary: string }[];
  evidence: Evidence[];
  recommendations: Recommendation[];
  conversation: AgentMessage[];
};

export const label = (name: string) => name.replaceAll("_", " ");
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

/** A finished investigation: options, the documents behind them, and how the agents got there. */
export function AnalysisView({ analysis }: { analysis: Analysis }) {
  const titles = new Map(analysis.evidence.map((item) => [item.chunk_id, item.title]));
  return (
    <div className="analysis">
      <p className="eyebrow">RESULT · RISK {analysis.risk_band.toUpperCase()} · {analysis.model_calls} AI CALLS</p>
      <h3>{analysis.status === "recommendations_ready" ? "Recovery options for human approval" : "Not enough evidence to recommend an action"}</h3>
      <ul className="options">
        {analysis.recommendations.map((option, index) => (
          <li key={index}><strong>{label(option.action_type)}</strong> {option.rationale} <small>Needs approval · {option.estimated_cost}</small>
            {option.simulation && <SimulationSummary simulation={option.simulation} />}
          </li>
        ))}
      </ul>
      {analysis.evidence.length > 0 && (
        <details className="evidence">
          <summary>{analysis.evidence.length} documents cited</summary>
          <ul>{analysis.evidence.map((item) => <li key={item.chunk_id}><strong>{item.title}</strong><p>{item.excerpt}</p></li>)}</ul>
        </details>
      )}
      <p className="eyebrow">AGENT CONVERSATION</p>
      <ol className="conversation">
        {analysis.conversation.map((message) => (
          <li key={message.id} className={`msg ${message.kind}`}>
            <span className="who">{label(message.sender)} → {label(message.recipient)}</span>
            <span className="kind">{message.kind}</span>
            <p>{message.content}</p>
            {message.cited_chunk_ids.length > 0 && <small>Cites {message.cited_chunk_ids.map((id) => titles.get(id) ?? id).join(", ")}</small>}
          </li>
        ))}
      </ol>
    </div>
  );
}
