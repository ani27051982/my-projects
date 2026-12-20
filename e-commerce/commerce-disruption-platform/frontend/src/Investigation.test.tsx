// Author: Animesh Kumar Dubey
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Analysis, Investigation } from "./Investigation";

const analysis: Analysis = {
  status: "recommendations_ready",
  risk_band: "high",
  model_calls: 7,
  findings: [{ agent: "inventory", status: "supported", summary: "DC-2 has stock." }],
  recommendations: [
    {
      action_type: "reroute_inventory",
      rationale: "Move stock from DC-2.",
      expected_benefit: "Keeps delivery promises.",
      estimated_cost: "Transfer cost to confirm",
    },
  ],
  conversation: [
    { id: "q0-inventory-0", round: 0, sender: "inventory", recipient: "fulfillment", kind: "question", content: "Can DC-2 ship west?", cited_chunk_ids: [] },
    { id: "a1-fulfillment-0", round: 1, sender: "fulfillment", recipient: "inventory", kind: "answer", content: "Yes, in two days.", in_reply_to: "q0-inventory-0", cited_chunk_ids: ["chunk-1"] },
  ],
};

async function fillAndSubmit(entity = "") {
  await userEvent.type(screen.getByLabelText("Affected SKUs"), "SKU-1, ,SKU-2");
  await userEvent.type(screen.getByLabelText("Region"), "west");
  await userEvent.selectOptions(screen.getByLabelText("Signal source"), "carrier");
  if (entity) await userEvent.type(screen.getByLabelText("Entity"), entity);
  await userEvent.type(screen.getByLabelText("What was observed"), "Hub closed");
  await userEvent.click(screen.getByRole("button", { name: "Run investigation" }));
}

describe("investigation panel", () => {
  it("sends the signal and shows the agents' conversation and options", async () => {
    const investigate = vi.fn().mockResolvedValue(analysis);
    render(<Investigation caseId="case-1" investigate={investigate} />);
    await fillAndSubmit("carrier-9");
    expect(await screen.findByText("Recovery options for human approval")).toBeInTheDocument();
    expect(screen.getByText("RESULT · RISK HIGH · 7 AI CALLS")).toBeInTheDocument();
    expect(screen.getByText("inventory → fulfillment")).toBeInTheDocument();
    expect(screen.getByText("Yes, in two days.")).toBeInTheDocument();
    expect(screen.getByText("Cites chunk-1")).toBeInTheDocument();
    expect(screen.getByText(/Needs approval/)).toBeInTheDocument();
    const [caseId, body] = investigate.mock.calls[0];
    expect(caseId).toBe("case-1");
    expect(body.affectedSkus).toEqual(["SKU-1", "SKU-2"]);
    expect(body.signals[0]).toMatchObject({ source: "carrier", entity_id: "carrier-9", description: "Hub closed" });
  });

  it("falls back to the first SKU as the entity and reports thin evidence", async () => {
    const investigate = vi.fn().mockResolvedValue({ ...analysis, status: "insufficient_evidence", recommendations: [], conversation: [] });
    render(<Investigation caseId="case-1" investigate={investigate} />);
    await fillAndSubmit();
    expect(await screen.findByText("Not enough evidence to recommend an action")).toBeInTheDocument();
    expect(investigate.mock.calls[0][1].signals[0].entity_id).toBe("SKU-1");
  });

  it("shows the service error and a generic message for unknown failures", async () => {
    const investigate = vi.fn().mockRejectedValueOnce(new Error("Investigation service returned 503")).mockRejectedValueOnce("boom");
    render(<Investigation caseId="case-1" investigate={investigate} />);
    await fillAndSubmit();
    expect(await screen.findByText("Investigation service returned 503")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run investigation" }));
    expect(await screen.findByText("Investigation failed. Please retry.")).toBeInTheDocument();
  });
});
