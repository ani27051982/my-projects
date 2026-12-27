// Author: Animesh Kumar Dubey
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AnalysisView } from "./Analysis";
import { Investigation } from "./Investigation";
import { analysis, backend, events, investigation, refuse } from "./test-backend";

vi.mock("keycloak-js", async () => ({ default: (await import("./test-backend")).FakeKeycloak }));

const RUNS = "/api/v1/cases/case-1/investigations";
const step = (seq: number, text: string) =>
  `id:${seq}\nevent:step\ndata:${JSON.stringify({ seq, agent: "inventory_agent", kind: "finding", text, at: "2026-12-20T05:10:01Z" })}\n\n`;

async function fillAndSubmit(entity = "") {
  await userEvent.type(await screen.findByLabelText("Affected SKUs"), "SKU-1, ,SKU-2");
  await userEvent.type(screen.getByLabelText("Region"), "west");
  await userEvent.selectOptions(screen.getByLabelText("Signal source"), "carrier");
  if (entity) await userEvent.type(screen.getByLabelText("Entity"), entity);
  await userEvent.type(screen.getByLabelText("What was observed"), "Hub closed");
  await waitFor(() => expect(screen.getByRole("button", { name: /Run/ })).toBeEnabled());
  await userEvent.click(screen.getByRole("button", { name: /Run/ }));
}

describe("investigation panel", () => {
  it("starts a run in the background, shows each step, and then the stored result", async () => {
    let finish = () => {};
    const finished = new Promise<void>((resolve) => (finish = resolve));
    const network = backend({
      [`GET ${RUNS}`]: [[]],
      [`POST ${RUNS}`]: [investigation({ status: "QUEUED", result: null })],
      [`GET ${RUNS}/inv-1/stream`]: [
        events(": still working\n\n" + step(1, "An agent team took the case.") + "event: later\ndata: x\n\n", true),
        async () => {
          await finished;
          return events(step(2, "DC-2 has stock.") + "event:finished\ndata:DONE\n\n");
        },
      ],
      [`GET ${RUNS}/inv-1`]: [investigation()],
    });
    render(<Investigation caseId="case-1" canStart />);
    await userEvent.type(screen.getByLabelText("Units on hand"), "40");
    await fillAndSubmit("carrier-9");
    expect(await screen.findByText("An agent team took the case.")).toBeInTheDocument();
    expect(screen.getByText("AGENTS AT WORK")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run/ })).not.toBeInTheDocument();
    finish();

    expect(await screen.findByText("Recovery options for human approval", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run a new investigation" })).toBeEnabled();
    expect(network.of(`POST ${RUNS}`)[0].body).toMatchObject({
      affectedSkus: ["SKU-1", "SKU-2"],
      region: "west",
      signals: [{ source: "carrier", entity_id: "carrier-9", description: "Hub closed", attributes: { on_hand_units: 40 } }],
    });
    // After the lost connection it asked only for what it had not seen.
    expect(network.of(`GET ${RUNS}/inv-1/stream`).map((call) => call.headers["Last-Event-ID"])).toEqual(["0", "1"]);
  });

  it("shows the stored result of an earlier run without starting anything", async () => {
    const network = backend({ [`GET ${RUNS}`]: [[investigation({ result: null })]], [`GET ${RUNS}/inv-1`]: [investigation()] });
    render(<Investigation caseId="case-1" canStart={false} />);
    expect(await screen.findByText("RESULT · RISK HIGH · 7 AI CALLS")).toBeInTheDocument();
    expect(screen.queryByLabelText("Affected SKUs")).not.toBeInTheDocument();
    expect(network.calls).toHaveLength(2);
  });

  it("says when a decided case never had an investigation", async () => {
    backend({ [`GET ${RUNS}`]: [[]] });
    render(<Investigation caseId="case-1" canStart={false} />);
    expect(await screen.findByText("This case was decided without an investigation.")).toBeInTheDocument();
  });

  it("follows a run that is still going when the page opens, and waits for an agent team", async () => {
    const running = investigation({ status: "RUNNING", result: null });
    backend({ [`GET ${RUNS}`]: [[running]], [`GET ${RUNS}/inv-1`]: [running], [`GET ${RUNS}/inv-1/stream`]: [() => new Promise(() => {})] });
    render(<Investigation caseId="case-1" canStart />);
    expect(await screen.findByText("WAITING FOR AN AGENT TEAM")).toBeInTheDocument();
  });

  it.each([
    ["TOKEN_BUDGET_USED_UP", /used its AI budget/],
    ["MODEL_UNAVAILABLE", /Neither AI model answered/],
    ["INVALID_REQUEST", /could not read this request/],
    ["SOMETHING_NEW", "The investigation failed. Try again."],
    [null, "The investigation failed. Try again."],
  ])("explains a failed run: %s", async (errorCode, text) => {
    const failed = investigation({ status: "FAILED", errorCode, result: null });
    backend({ [`GET ${RUNS}`]: [[failed]], [`GET ${RUNS}/inv-1`]: [failed] });
    render(<Investigation caseId="case-1" canStart />);
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("uses the first SKU as the entity and explains why a run was refused", async () => {
    const network = backend({
      [`GET ${RUNS}`]: [[]],
      [`POST ${RUNS}`]: [
        refuse(409, { code: "INVESTIGATION_RUNNING" }),
        refuse(409, { code: "CASE_STATUS_CONFLICT" }),
        refuse(429),
        refuse(503),
        "boom",
      ],
    });
    render(<Investigation caseId="case-1" canStart />);
    await fillAndSubmit();
    expect(await screen.findByText("An investigation is already running for this case.")).toBeInTheDocument();
    expect(network.of(`POST ${RUNS}`)[0].body).toMatchObject({ signals: [{ entity_id: "SKU-1", attributes: {} }] });
    for (const text of [
      "This case is already decided.",
      "Too many requests. Wait a moment and try again.",
      "Investigation service returned 503",
      "Investigation failed. Please retry.",
    ]) {
      await userEvent.click(screen.getByRole("button", { name: "Run investigation" }));
      expect(await screen.findByText(text)).toBeInTheDocument();
    }
  });

  it("names the case itself when no SKU is given", async () => {
    const network = backend({ [`GET ${RUNS}`]: [[]], [`POST ${RUNS}`]: [refuse(400)] });
    render(<Investigation caseId="case-1" canStart />);
    await userEvent.type(screen.getByLabelText("Affected SKUs"), " , ");
    await userEvent.type(screen.getByLabelText("Region"), "west");
    await userEvent.type(screen.getByLabelText("What was observed"), "Hub closed");
    await userEvent.click(screen.getByRole("button", { name: "Run investigation" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Investigation service returned 400");
    expect(network.of(`POST ${RUNS}`)[0].body).toMatchObject({ signals: [{ entity_id: "case-1" }] });
  });

  it.each(["the list", "the stream", "the result", "nothing"])("stays quiet when it is closed while %s is loading", async (waitingFor) => {
    const open = investigation({ status: "RUNNING", result: null });
    let answer = (_: unknown) => {};
    const late = () => new Promise((resolve) => (answer = resolve));
    const network = backend({
      [`GET ${RUNS}`]: [waitingFor === "the list" ? late : [open]],
      [`GET ${RUNS}/inv-1`]: [open, waitingFor === "the result" ? late : investigation()],
      [`GET ${RUNS}/inv-1/stream`]: [waitingFor === "the stream" ? late : events("event:finished\ndata:DONE\n\n")],
    });
    const page = render(<Investigation caseId="case-1" canStart />);
    const expected = { "the list": 1, "the stream": 3, "the result": 4, nothing: 4 }[waitingFor]!;
    await waitFor(() => expect(network.calls).toHaveLength(expected));
    if (waitingFor === "nothing") await screen.findByText("Recovery options for human approval");
    page.unmount();
    answer(waitingFor === "the list" ? [open] : waitingFor === "the stream" ? new Error("aborted") : investigation());
    await new Promise((resolve) => setTimeout(resolve, 20));
    // Closing the list early still reads the newest run once; nothing is followed any more.
    expect(network.of(`GET ${RUNS}/inv-1/stream`).length).toBe(waitingFor === "the list" ? 0 : 1);
  });
});

describe("analysis view", () => {
  it("shows options with their simulation, the cited documents and the conversation", () => {
    render(<AnalysisView analysis={analysis} />);
    const simulation = screen.getByRole("group", { name: "Simulation" });
    expect(simulation).toHaveTextContent("Protects 96 of 120 orders at risk");
    expect(simulation).toHaveTextContent("Delay 72 h → 18.5 h");
    expect(simulation).toHaveTextContent("Estimated cost 4,800");
    expect(simulation).toHaveTextContent("synthetic data");
    expect(simulation).toHaveTextContent("Assumes DC-2 ships within a day; carrier capacity holds");
    expect(screen.getByText("1 documents cited")).toBeInTheDocument();
    expect(screen.getByText("Transfers ship within a day.")).toBeInTheDocument();
    expect(screen.getByText("inventory → fulfillment")).toBeInTheDocument();
    expect(screen.getByText("Cites Transfer policy, chunk-9")).toBeInTheDocument();
  });

  it("leaves out what is not there", () => {
    const option = analysis.recommendations[0];
    const bare = { ...option, simulation: { ...option.simulation!, assumptions: [], synthetic: false } };
    render(<AnalysisView analysis={{ ...analysis, status: "insufficient_evidence", evidence: [], conversation: [], recommendations: [bare] }} />);
    expect(screen.getByText("Not enough evidence to recommend an action")).toBeInTheDocument();
    expect(screen.queryByText(/documents cited/)).not.toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Simulation" })).not.toHaveTextContent(/synthetic|Assumes/);
  });
});
