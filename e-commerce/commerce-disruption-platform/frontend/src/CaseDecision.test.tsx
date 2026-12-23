// Author: Animesh Kumar Dubey
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CaseDecision } from "./CaseDecision";
import { analysis, backend, caseItem, investigation, refuse } from "./test-backend";

vi.mock("keycloak-js", async () => ({ default: (await import("./test-backend")).FakeKeycloak }));

const CASE = "/api/v1/cases/case-1";
const RUNS = `${CASE}/investigations`;
const open = { ...caseItem, decision: null, outcome: null };
const decision = {
  id: "d-1",
  caseId: "case-1",
  decision: "APPROVED",
  reason: "Stock at DC-2 covers the gap",
  checkerSubject: "approver-1",
  decidedAt: "2026-12-20T06:00:00Z",
  actionType: "split_shipment",
  estimatedCost: 1250.5,
  policyVersion: "2026.12",
};
const decided = { ...open, status: "DECIDED", decision };
const outcome = { stockoutHours: 31.5, delayHours: 12, notes: "Transfer came early", recordedBy: "analyst-1", recordedAt: "2026-12-22T06:00:00Z" };
const noRuns = { [`GET ${RUNS}`]: [[]] };
const oneRun = { [`GET ${RUNS}`]: [[investigation({ id: "inv-2", status: "FAILED" }), investigation()]], [`GET ${RUNS}/inv-1`]: [investigation()] };

const show = (role: "approver" | "analyst", onStatus = vi.fn()) => {
  render(<CaseDecision caseId="case-1" canDecide={role === "approver"} canClose={role === "analyst"} onStatus={onStatus} />);
  return onStatus;
};

describe("deciding a case", () => {
  it("puts the evidence in front of the approver, starts from the simulated cost, and records the decision", async () => {
    const network = backend({ ...oneRun, [`GET ${CASE}`]: [open, decided], [`POST ${CASE}/approvals`]: [decision] });
    const onStatus = show("approver");
    expect(await screen.findByText("Recovery options for human approval")).toBeInTheDocument();
    expect(screen.getByLabelText("Recovery action")).toHaveValue("split_shipment");
    expect(screen.getByLabelText("Estimated cost")).toHaveValue(4800);
    await userEvent.selectOptions(screen.getByLabelText("Recovery action"), "Substitute SKU");
    expect(screen.getByLabelText("Estimated cost")).toHaveValue(null);
    await userEvent.selectOptions(screen.getByLabelText("Recovery action"), "Split shipment");
    await userEvent.clear(screen.getByLabelText("Estimated cost"));
    await userEvent.type(screen.getByLabelText("Estimated cost"), "1250.5");
    await userEvent.type(screen.getByLabelText("Reason"), " Stock at DC-2 covers the gap ");
    await userEvent.click(screen.getByRole("button", { name: "Record decision" }));

    expect(await screen.findByText("DECISION RECORDED · POLICY 2026.12")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/Approved by approver-1.*Split shipment · estimated cost 1,250.5/);
    expect(network.of(`POST ${CASE}/approvals`)[0].body).toEqual({
      decision: "APPROVED",
      reason: "Stock at DC-2 covers the gap",
      actionType: "split_shipment",
      estimatedCost: 1250.5,
      investigationId: "inv-1",
    });
    expect(screen.queryByRole("button", { name: "Record decision" })).not.toBeInTheDocument();
    expect(onStatus).toHaveBeenCalledTimes(1);
  });

  it("rejects without an action or a cost", async () => {
    const rejected = { ...decision, decision: "REJECTED", reason: "No action needed", actionType: null, estimatedCost: null, policyVersion: null };
    const network = backend({ ...noRuns, [`GET ${CASE}`]: [open, { ...decided, decision: rejected }], [`POST ${CASE}/approvals`]: [rejected] });
    show("approver");
    await userEvent.click(await screen.findByLabelText("Reject"));
    expect(screen.queryByLabelText("Recovery action")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Approve"));
    expect(screen.getByLabelText("Recovery action")).toHaveValue("reroute_inventory");
    await userEvent.click(screen.getByLabelText("Reject"));
    await userEvent.type(screen.getByLabelText("Reason"), "No action needed");
    await userEvent.click(screen.getByRole("button", { name: "Record decision" }));
    expect(await screen.findByText("DECISION RECORDED")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Rejected by approver-1");
    expect(screen.queryByText(/estimated cost/)).not.toBeInTheDocument();
    expect(network.of(`POST ${CASE}/approvals`)[0].body).toEqual({ decision: "REJECTED", reason: "No action needed" });
  });

  it("shows the newer result when one finished meanwhile, and keeps the explanation on screen", async () => {
    const [split, hold] = analysis.recommendations;
    const cheaper = { ...split, simulation: { ...split.simulation!, estimated_cost: 900 } };
    const newer = investigation({ id: "inv-3", result: { ...analysis, risk_band: "low", recommendations: [cheaper, hold] } });
    backend({
      [`GET ${CASE}`]: [open],
      [`GET ${RUNS}`]: [[investigation()], [newer]],
      [`GET ${RUNS}/inv-1`]: [investigation()],
      [`GET ${RUNS}/inv-3`]: [newer],
      [`POST ${CASE}/approvals`]: [refuse(409, { code: "NEWER_INVESTIGATION_EXISTS" })],
    });
    show("approver");
    await userEvent.type(await screen.findByLabelText("Reason"), "Fine");
    await userEvent.click(screen.getByRole("button", { name: "Record decision" }));
    expect(await screen.findByText(/RISK LOW/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("A newer investigation has finished.");
    expect(screen.getByLabelText("Reason")).toHaveValue("Fine");
    expect(screen.getByLabelText("Estimated cost")).toHaveValue(900);
  });

  it("lists policy violations and leaves the form open", async () => {
    backend({ ...noRuns, [`GET ${CASE}`]: [open], [`POST ${CASE}/approvals`]: [refuse(422, { code: "POLICY_CHECK_FAILED", violations: ["Cost exceeds the limit"] })] });
    show("approver");
    await userEvent.type(await screen.findByLabelText("Estimated cost"), "9000");
    await userEvent.type(screen.getByLabelText("Reason"), "Urgent");
    await userEvent.click(screen.getByRole("button", { name: "Record decision" }));
    expect(await screen.findByText("Cost exceeds the limit")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Record decision" })).toBeEnabled();
  });

  it("shows an unknown recorded action as words and a missing cost as zero", async () => {
    backend({ ...noRuns, [`GET ${CASE}`]: [{ ...decided, decision: { ...decision, actionType: "expedite_freight", estimatedCost: null } }] });
    show("approver");
    expect(await screen.findByText(/expedite freight · estimated cost 0/)).toBeInTheDocument();
    expect(screen.getByText("No investigation has finished for this case.")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Outcome" })).not.toBeInTheDocument();
  });
});

describe("closing a case", () => {
  it("records when the stock ran out and how late orders were", async () => {
    const closed = { ...decided, status: "CLOSED", outcome };
    const network = backend({ ...oneRun, [`GET ${CASE}`]: [decided, closed], [`POST ${CASE}/outcome`]: [outcome] });
    const onStatus = show("analyst");
    const form = within(await screen.findByRole("form", { name: "Outcome" }));
    await userEvent.click(form.getByLabelText("The stock ran out"));
    await userEvent.type(form.getByLabelText("After how many hours"), "31.5");
    await userEvent.type(form.getByLabelText("Orders late by (hours)"), "12");
    await userEvent.type(form.getByLabelText("Notes"), "Transfer came early ");
    await userEvent.click(form.getByRole("button", { name: "Close case" }));
    expect(await screen.findByText("The stock ran out after 31.5 hours. Orders were 12 hours late.")).toBeInTheDocument();
    expect(screen.getByText("Transfer came early")).toBeInTheDocument();
    expect(network.of(`POST ${CASE}/outcome`)[0].body).toEqual({ stockoutHours: 31.5, delayHours: 12, notes: "Transfer came early" });
    expect(onStatus).toHaveBeenCalled();
  });

  it("leaves out what did not happen, and reports a refusal", async () => {
    const quiet = { ...decided, status: "CLOSED", outcome: { ...outcome, stockoutHours: null, delayHours: 0, notes: null } };
    const network = backend({ ...noRuns, [`GET ${CASE}`]: [decided, quiet], [`POST ${CASE}/outcome`]: [refuse(409), "boom", outcome] });
    show("analyst");
    await userEvent.type(await screen.findByLabelText("Orders late by (hours)"), "0");
    for (const text of ["Case service returned 409", "Could not close the case. Please retry."]) {
      await userEvent.click(screen.getByRole("button", { name: "Close case" }));
      expect(await screen.findByText(text)).toBeInTheDocument();
    }
    await userEvent.click(screen.getByRole("button", { name: "Close case" }));
    expect(await screen.findByText("The stock did not run out. Orders were 0 hours late.")).toBeInTheDocument();
    expect(network.of(`POST ${CASE}/outcome`)[0].body).toEqual({ delayHours: 0 });
  });
});

describe("loading a case", () => {
  it.each([[refuse(404), "Case service returned 404"], ["boom", "Could not load the case. Please retry."]])("reports a failure", async (answer, text) => {
    backend({ ...noRuns, [`GET ${CASE}`]: [answer] });
    show("approver");
    expect(screen.getByText("Loading the case…")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
  });

  it.each([open, new Error("late")])("ignores an answer that comes after the panel was closed", async (answer) => {
    let send = (_: unknown) => {};
    const network = backend({ ...noRuns, [`GET ${CASE}`]: [() => new Promise((resolve) => (send = resolve))] });
    const page = render(<CaseDecision caseId="case-1" canDecide canClose onStatus={vi.fn()} />);
    await waitFor(() => expect(network.calls).toHaveLength(2));
    page.unmount();
    send(answer);
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(document.body).not.toHaveTextContent("Decision");
  });
});
