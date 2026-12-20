// Author: Animesh Kumar Dubey
import { useEffect, useState } from "react";
import Keycloak from "keycloak-js";
import { Analysis, Investigation } from "./Investigation";
import "./style.css";

type CaseItem = { id: string; disruptionType: string; summary: string; status: string; createdAt: string };
const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8080";
const keycloak = new Keycloak({
  url: import.meta.env.VITE_OIDC_URL || "http://localhost:8081",
  realm: import.meta.env.VITE_OIDC_REALM || "commerce",
  clientId: import.meta.env.VITE_OIDC_CLIENT_ID || "commerce-console",
});

export function App() {
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [notice, setNotice] = useState("Connect the local OIDC realm to load tenant cases.");
  const [ready, setReady] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);

  async function refresh() {
    try {
      await keycloak.updateToken(30);
      const response = await fetch(`${API_URL}/api/v1/cases`, {
        headers: { Authorization: `Bearer ${keycloak.token}` },
      });
      if (!response.ok) throw new Error(`Case service returned ${response.status}`);
      setCases(await response.json());
      setNotice("Live case data loaded for the authenticated tenant.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not load cases. Please retry.");
    }
  }

  async function investigate(caseId: string, body: unknown): Promise<Analysis> {
    await keycloak.updateToken(30);
    const response = await fetch(`${API_URL}/api/v1/cases/${encodeURIComponent(caseId)}/investigations`, {
      method: "POST",
      headers: { Authorization: `Bearer ${keycloak.token}`, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`Investigation service returned ${response.status}`);
    return response.json();
  }

  useEffect(() => {
    keycloak.init({ onLoad: "login-required", pkceMethod: "S256", checkLoginIframe: false })
      .then(async (authenticated) => {
        setReady(authenticated);
        if (authenticated) await refresh();
        else setNotice("Sign in is required to view tenant-scoped cases.");
      })
      .catch(() => setNotice("Identity provider unavailable. Check OIDC configuration."));
  }, []);

  return <main className="shell">
    <header><div className="brand"><span className="brand-mark">CS</span><span>Commerce Sentinel<small>Disruption intelligence</small></span></div><span className="live"><i /> HUMAN APPROVAL REQUIRED</span></header>
    <section className="hero"><p className="eyebrow">OPERATIONS COMMAND CENTER</p><h1>Decisions grounded in<br /><em>evidence, not guesswork.</em></h1><p>Correlate supplier, inventory, warehouse, and carrier signals. Review cited recovery options before any action moves forward.</p></section>
    <section className="stats"><article><label>OPEN CASES</label><strong>{cases.length}</strong><small>Authenticated tenant scope</small></article><article><label>AI ACTIONS</label><strong>0</strong><small>Unapproved execution</small></article><article><label>APPROVAL MODE</label><strong>Maker / checker</strong><small>Two distinct identities</small></article></section>
    <section className="panel"><div className="panel-head"><div><p className="eyebrow">LIVE WORK QUEUE</p><h2>Disruption cases</h2></div><button onClick={refresh} disabled={!ready}>Refresh cases</button></div><p className="notice">{notice}</p>
      {cases.length ? <div className="case-list">{cases.map((item) => <article className="case" key={item.id}><span className="case-dot" /><div><strong>{item.disruptionType.replaceAll("_", " ")}</strong><p>{item.summary}</p><small>{item.id} · {new Date(item.createdAt).toLocaleString()}</small></div><span className="status">{item.status}</span><button className="ghost" onClick={() => setSelected(selected === item.id ? null : item.id)}>{selected === item.id ? "Close" : "Investigate"}</button></article>)}</div> : <div className="empty">No cases loaded. Sign in and connect the API to see tenant-scoped incidents.</div>}
    {selected && <Investigation key={selected} caseId={selected} investigate={investigate} />}
    </section><footer>AI investigations are advisory. Every proposed recovery requires policy checks and an authorized human decision.</footer>
  </main>;
}
