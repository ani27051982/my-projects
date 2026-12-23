// Author: Animesh Kumar Dubey
import { vi } from "vitest";
import type { Analysis } from "./Analysis";
import type { InvestigationRun } from "./api";

/** The signed-in user; a test sets the roles. */
export const auth = {
  token: "token-1",
  tokenParsed: undefined as { realm_access?: { roles: unknown[] } } | undefined,
  settings: undefined as unknown,
  init: vi.fn(async () => true),
  updateToken: vi.fn(async () => true),
};

export class FakeKeycloak {
  constructor(settings: unknown) {
    auth.settings = settings;
  }
  get token() {
    return auth.token;
  }
  get tokenParsed() {
    return auth.tokenParsed;
  }
  init = auth.init;
  updateToken = auth.updateToken;
}

export const signIn = (...roles: string[]) => {
  auth.tokenParsed = { realm_access: { roles } };
};

type Call = { method: string; path: string; headers: Record<string, string>; body: unknown };
type Answer = unknown | ((call: Call) => unknown);

export const refuse = (status: number, body?: unknown) =>
  new Response(body === undefined ? "gone" : JSON.stringify(body), { status });

/** A stream of server-sent events; `broken` ends it the way a lost connection does. */
export const events = (text: string, broken = false) => {
  const parts = [new TextEncoder().encode(text)];
  const stream = new ReadableStream(
    {
      pull(controller) {
        const part = parts.pop();
        if (part) controller.enqueue(part);
        else if (broken) controller.error(new TypeError("network error"));
        else controller.close();
      },
    },
    { highWaterMark: 0 },
  );
  return new Response(stream);
};

/**
 * Replaces the network. Routes read "GET /api/v1/cases". A list of answers is used up one by one,
 * and its last one stays. Every call is recorded.
 */
export function backend(routes: Record<string, Answer[]>) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const call = {
      method: init.method ?? "GET",
      path: url,
      headers: init.headers as Record<string, string>,
      body: init.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(call);
    const answers = routes[`${call.method} ${url.split("?")[0]}`];
    if (!answers) return refuse(404, { code: "NO_SUCH_ROUTE_IN_TEST" });
    const next = answers.length > 1 ? answers.shift() : answers[0];
    const answer = typeof next === "function" ? await next(call) : next;
    if (answer instanceof Error || typeof answer === "string") throw answer;
    return answer instanceof Response ? answer : new Response(JSON.stringify(answer), { status: 200 });
  });
  return { calls, of: (route: string) => calls.filter((call) => `${call.method} ${call.path.split("?")[0]}` === route) };
}

export const caseItem = {
  id: "case-1",
  disruptionType: "carrier_outage",
  summary: "Regional hub closed",
  status: "OPEN",
  createdAt: "2026-12-20T05:00:00Z",
};

export const analysis: Analysis = {
  status: "recommendations_ready",
  risk_band: "high",
  model_calls: 7,
  findings: [{ agent: "inventory", status: "supported", summary: "DC-2 has stock." }],
  evidence: [{ chunk_id: "chunk-1", source_id: "transfer-policy", title: "Transfer policy", excerpt: "Transfers ship within a day." }],
  recommendations: [
    {
      action_type: "split_shipment",
      rationale: "Ship from two sites.",
      expected_benefit: "Keeps delivery promises.",
      estimated_cost: "Transfer cost to confirm",
      simulation: {
        action_type: "split_shipment",
        orders_at_risk: 120,
        orders_protected: 96,
        expected_delay_hours_before: 72,
        expected_delay_hours_after: 18.5,
        estimated_cost: 4800,
        assumptions: ["DC-2 ships within a day", "carrier capacity holds"],
        synthetic: true,
      },
    },
    {
      action_type: "hold_for_review",
      rationale: "Wait for the supplier.",
      expected_benefit: "Costs nothing.",
      estimated_cost: "None",
      simulation: null,
    },
  ],
  conversation: [
    { id: "q0", round: 0, sender: "inventory", recipient: "fulfillment", kind: "question", content: "Can DC-2 ship west?", cited_chunk_ids: [] },
    { id: "a1", round: 1, sender: "fulfillment", recipient: "inventory", kind: "answer", content: "Yes, in two days.", in_reply_to: "q0", cited_chunk_ids: ["chunk-1", "chunk-9"] },
  ],
};

export const investigation = (changes: Partial<InvestigationRun> = {}): InvestigationRun => ({
  id: "inv-1",
  caseId: "case-1",
  status: "DONE",
  errorCode: null,
  modelCalls: 7,
  createdAt: "2026-12-20T05:10:00Z",
  finishedAt: "2026-12-20T05:11:00Z",
  result: analysis,
  ...changes,
});
