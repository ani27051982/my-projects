// Author: Animesh Kumar Dubey
import { useEffect, useState } from "react";
import { Investigation } from "./Investigation";
import { NewCase } from "./NewCase";
import { Approval } from "./Approval";
import { Timeline } from "./Timeline";
import {
  ANALYST_ROLES,
  APPROVER_ROLE,
  CaseItem,
  createCase,
  investigate,
  keycloak,
  listCases,
  loadEvents,
  realmRoles,
  recordDecision,
} from "./api";
import "./style.css";

type Panel = "investigate" | "decide" | "timeline";
const PANELS: { panel: Panel; open: string; close: string }[] = [
  { panel: "investigate", open: "Investigate", close: "Hide investigation" },
  { panel: "decide", open: "Decide", close: "Hide decision" },
  { panel: "timeline", open: "Timeline", close: "Hide timeline" },
];

export function App() {
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [notice, setNotice] = useState("Connect the local OIDC realm to load tenant cases.");
  const [ready, setReady] = useState(false);
  const [roles, setRoles] = useState<string[]>([]);
  const [open, setOpen] = useState<{ id: string; panel: Panel } | null>(null);
  const [creating, setCreating] = useState(false);
  const canAnalyse = roles.some((role) => ANALYST_ROLES.includes(role));
  const canDecide = roles.includes(APPROVER_ROLE);
  const allowed = (panel: Panel) => panel === "timeline" || (panel === "decide" ? canDecide : canAnalyse);

  async function refresh() {
    try {
      setCases(await listCases());
      setNotice("Live case data loaded for the authenticated tenant.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not load cases. Please retry.");
    }
  }

  function toggle(id: string, panel: Panel) {
    setOpen((current) => (current?.id === id && current.panel === panel ? null : { id, panel }));
  }

  useEffect(() => {
    keycloak.init({ onLoad: "login-required", pkceMethod: "S256", checkLoginIframe: false })
      .then(async (authenticated) => {
        setReady(authenticated);
        if (authenticated) {
          setRoles(realmRoles());
          await refresh();
        } else setNotice("Sign in is required to view tenant-scoped cases.");
      })
      .catch(() => setNotice("Identity provider unavailable. Check OIDC configuration."));
  }, []);

  function panelFor(item: CaseItem) {
    if (open?.id !== item.id) return null;
    if (open.panel === "investigate") return <Investigation caseId={item.id} investigate={investigate} />;
    if (open.panel === "decide") return <Approval caseId={item.id} decide={recordDecision} />;
    return <Timeline caseId={item.id} loadEvents={loadEvents} />;
  }

  return <main className="shell">
    <header><div className="brand"><span className="brand-mark">CS</span><span>Commerce Sentinel<small>Disruption intelligence</small></span></div><span className="live"><i /> HUMAN APPROVAL REQUIRED</span></header>
    <section className="hero"><p className="eyebrow">OPERATIONS COMMAND CENTER</p><h1>Decisions grounded in<br /><em>evidence, not guesswork.</em></h1><p>Correlate supplier, inventory, warehouse, and carrier signals. Review cited recovery options before any action moves forward.</p></section>
    <section className="stats"><article><label>OPEN CASES</label><strong>{cases.length}</strong><small>Authenticated tenant scope</small></article><article><label>AI ACTIONS</label><strong>0</strong><small>Unapproved execution</small></article><article><label>APPROVAL MODE</label><strong>Maker / checker</strong><small>Two distinct identities</small></article></section>
    <section className="panel">
      <div className="panel-head">
        <div><p className="eyebrow">LIVE WORK QUEUE</p><h2>Disruption cases</h2></div>
        <div className="actions">
          {canAnalyse && <button className="ghost" aria-expanded={creating} onClick={() => setCreating(!creating)}>{creating ? "Hide new case" : "New case"}</button>}
          <button onClick={refresh} disabled={!ready}>Refresh cases</button>
        </div>
      </div>
      <p className="notice">{notice}</p>
      {ready && !canAnalyse && !canDecide && <p className="notice">Read-only access: your account can view cases but not open, investigate or decide them.</p>}
      {creating && <NewCase create={createCase} onCreated={refresh} />}
      {cases.length ? <div className="case-list">{cases.map((item) => <div className="case-item" key={item.id}>
        <article className="case"><span className="case-dot" /><div><strong>{item.disruptionType.replaceAll("_", " ")}</strong><p>{item.summary}</p><small>{item.id} · {new Date(item.createdAt).toLocaleString()}</small></div><span className="status">{item.status}</span>
          {PANELS.filter(({ panel }) => allowed(panel)).map(({ panel, open: text, close }) => {
            const active = open?.id === item.id && open.panel === panel;
            return <button key={panel} className="ghost" aria-expanded={active} onClick={() => toggle(item.id, panel)}>{active ? close : text}</button>;
          })}
        </article>
        {panelFor(item)}
      </div>)}</div> : <div className="empty">No cases loaded. Sign in and connect the API to see tenant-scoped incidents.</div>}
    </section><footer>AI investigations are advisory. Every proposed recovery requires policy checks and an authorized human decision.</footer>
  </main>;
}
