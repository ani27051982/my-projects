// Author: Animesh Kumar Dubey
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { Approval, describeFailure } from "./Approval";

vi.mock("keycloak-js", () => ({ default: class {} }));

const recorded = {
  id: "d-1",
  caseId: "case-1",
  decision: "APPROVED" as const,
  reason: "Stock at DC-2 covers the gap",
  checkerSubject: "approver-1",
  decidedAt: "2026-12-20T06:00:00Z",
  actionType: "split_shipment",
  estimatedCost: 1250.5,
  policyVersion: "2026.12",
};

async function approve() {
  await userEvent.selectOptions(screen.getByLabelText("Recovery action"), "Split shipment");
  await userEvent.type(screen.getByLabelText("Estimated cost"), "1250.5");
  await userEvent.type(screen.getByLabelText("Reason"), " Stock at DC-2 covers the gap ");
  await userEvent.click(screen.getByRole("button", { name: "Record decision" }));
}

describe("approval panel", () => {
  it("approves with an action and cost, then shows the recorded decision and policy version", async () => {
    const decide = vi.fn().mockResolvedValue(recorded);
    render(<Approval caseId="case-1" decide={decide} />);
    expect(screen.getByLabelText("Approve")).toBeChecked();
    await approve();
    expect(await screen.findByText("DECISION RECORDED · POLICY 2026.12")).toBeInTheDocument();
    expect(screen.getByText("Approved")).toBeInTheDocument();
    expect(screen.getByText(/Split shipment · estimated cost 1,250.5/)).toBeInTheDocument();
    expect(screen.getByText(/approver-1/)).toBeInTheDocument();
    expect(decide).toHaveBeenCalledWith("case-1", {
      decision: "APPROVED",
      reason: "Stock at DC-2 covers the gap",
      actionType: "split_shipment",
      estimatedCost: 1250.5,
    });
    expect(screen.queryByRole("button", { name: "Record decision" })).not.toBeInTheDocument();
  });

  it("hides the action and cost when rejecting, and shows them again when approving", async () => {
    const decide = vi.fn().mockResolvedValue({ ...recorded, decision: "REJECTED", actionType: null, estimatedCost: null });
    render(<Approval caseId="case-1" decide={decide} />);
    await userEvent.click(screen.getByLabelText("Reject"));
    expect(screen.queryByLabelText("Recovery action")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Estimated cost")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Approve"));
    expect(screen.getByLabelText("Estimated cost")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Reject"));
    await userEvent.type(screen.getByLabelText("Reason"), "No action needed");
    await userEvent.click(screen.getByRole("button", { name: "Record decision" }));
    expect(await screen.findByText("Rejected")).toBeInTheDocument();
    expect(screen.queryByText(/estimated cost/)).not.toBeInTheDocument();
    expect(decide.mock.calls[0][1]).toEqual({ decision: "REJECTED", reason: "No action needed" });
  });

  it("shows an unknown recorded action as readable words and a missing cost as zero", async () => {
    const decide = vi.fn().mockResolvedValue({ ...recorded, actionType: "expedite_freight", estimatedCost: undefined });
    render(<Approval caseId="case-1" decide={decide} />);
    await approve();
    expect(await screen.findByText(/expedite freight · estimated cost 0/)).toBeInTheDocument();
  });

  it("lists each policy violation", async () => {
    const decide = vi.fn().mockRejectedValue(
      new ApiError("Approval service", 422, "POLICY_CHECK_FAILED", ["Cost exceeds the 1000 limit", "Reason is too short"]),
    );
    render(<Approval caseId="case-1" decide={decide} />);
    await approve();
    expect(await screen.findByText("The decision does not meet policy:")).toBeInTheDocument();
    expect(screen.getByText("Cost exceeds the 1000 limit")).toBeInTheDocument();
    expect(screen.getByText("Reason is too short")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Record decision" })).toBeEnabled();
  });

  it("explains maker-checker separation in the form", async () => {
    const decide = vi.fn().mockRejectedValue(new ApiError("Approval service", 403, "MAKER_CHECKER_SEPARATION_REQUIRED"));
    render(<Approval caseId="case-1" decide={decide} />);
    await approve();
    expect(await screen.findByText("You created this case, so another approver has to decide it.")).toBeInTheDocument();
  });
});

describe("approval failure messages", () => {
  const message = (failure: unknown) => describeFailure(failure).message;

  it("maps each refusal to a readable message", () => {
    expect(message(new ApiError("Approval service", 403))).toBe("Your account is not allowed to decide cases. The approver role is required.");
    expect(message(new ApiError("Approval service", 409, "DECISION_ALREADY_RECORDED"))).toBe("A decision has already been recorded for this case.");
    expect(message(new ApiError("Approval service", 400, "INVALID_REQUEST"))).toBe("The decision was not accepted. Check the fields and retry.");
    expect(message(new ApiError("Approval service", 500))).toBe("Could not record the decision (Approval service returned 500). Please retry.");
    expect(message(new Error("network"))).toBe("Could not record the decision. Please retry.");
    expect(describeFailure(new ApiError("Approval service", 422, "POLICY_CHECK_FAILED")).violations).toEqual([]);
  });
});
