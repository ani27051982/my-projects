// Author: Animesh Kumar Dubey
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { describeFailure } from "./Approval";

vi.mock("keycloak-js", () => ({ default: class {} }));

describe("approval failure messages", () => {
  const message = (failure: unknown) => describeFailure(failure).message;

  it("maps each refusal to a readable message", () => {
    expect(message(new ApiError("Approval service", 403, "MAKER_CHECKER_SEPARATION_REQUIRED"))).toBe("You created this case, so another approver has to decide it.");
    expect(message(new ApiError("Approval service", 403))).toBe("Your account is not allowed to decide cases. The approver role is required.");
    expect(message(new ApiError("Approval service", 409, "DECISION_ALREADY_RECORDED"))).toBe("A decision has already been recorded for this case.");
    expect(message(new ApiError("Approval service", 400, "INVALID_REQUEST"))).toBe("The decision was not accepted. Check the fields and retry.");
    expect(message(new ApiError("Approval service", 500))).toBe("Could not record the decision (Approval service returned 500). Please retry.");
    expect(message(new Error("network"))).toBe("Could not record the decision. Please retry.");
    expect(describeFailure(new ApiError("Approval service", 422, "POLICY_CHECK_FAILED")).violations).toEqual([]);
  });
});
