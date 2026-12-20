// Author: Animesh Kumar Dubey
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const auth = vi.hoisted(() => ({
  tokenParsed: undefined as { realm_access?: { roles: unknown[] } } | undefined,
  updateToken: vi.fn(),
}));

vi.mock("keycloak-js", () => ({
  default: class {
    token = "token-7";
    get tokenParsed() {
      return auth.tokenParsed;
    }
    updateToken = auth.updateToken;
  },
}));

import { ApiError, apiFetch, createCase, loadEvents, realmRoles, recordDecision } from "./api";

describe("api helper", () => {
  beforeEach(() => auth.updateToken.mockReset().mockResolvedValue(true));
  afterEach(() => vi.unstubAllGlobals());

  it("reads only string realm roles and copes with a token without them", () => {
    auth.tokenParsed = { realm_access: { roles: ["APPROVER", 7, "OPS_ANALYST"] } };
    expect(realmRoles()).toEqual(["APPROVER", "OPS_ANALYST"]);
    auth.tokenParsed = {};
    expect(realmRoles()).toEqual([]);
    auth.tokenParsed = undefined;
    expect(realmRoles()).toEqual([]);
  });

  it("refreshes the token and keeps the caller's headers", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("fetch", fetchMock);
    await apiFetch("/x", { headers: { Accept: "application/json" } });
    expect(auth.updateToken).toHaveBeenCalledWith(30);
    expect(fetchMock.mock.calls[0][1].headers).toEqual({ Accept: "application/json", Authorization: "Bearer token-7" });
  });

  it("marks a replayed case and sends the idempotency key", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "Idempotent-Replayed": "true" }),
      json: async () => ({ id: "case-1" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const result = await createCase({ disruptionType: "warehouse_backlog", summary: "Backlog" }, "key-1");
    expect(result).toEqual({ item: { id: "case-1" }, replayed: true });
    const headers = fetchMock.mock.calls[0][1].headers;
    expect(headers).toMatchObject({ "Idempotency-Key": "key-1", "Content-Type": "application/json", Authorization: "Bearer token-7" });
  });

  it("keeps the error code and violations the service returns", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false,
      status: 422,
      json: async () => ({ code: "POLICY_CHECK_FAILED", violations: ["Cost too high"] }),
    }));
    const failure = await recordDecision("case/1", { decision: "REJECTED", reason: "No" }).catch((error) => error);
    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toMatchObject({ status: 422, code: "POLICY_CHECK_FAILED", violations: ["Cost too high"], message: "Approval service returned 422" });
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls[0][0]).toMatch(/\/api\/v1\/cases\/case%2F1\/approvals$/);
  });

  it("ignores a body without a code and reports the timeline status", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({ message: "boom" }) })
      .mockResolvedValueOnce({ ok: false, status: 404, json: async () => null })
      .mockResolvedValueOnce({ ok: true, json: async () => [] }));
    await expect(loadEvents("case-1")).rejects.toMatchObject({ status: 500, code: undefined, violations: [] });
    await expect(loadEvents("case-1")).rejects.toThrow("Timeline service returned 404");
    await expect(loadEvents("case-1")).resolves.toEqual([]);
  });

  it("reports a refused case creation with its status", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 403 }));
    await expect(createCase({ disruptionType: "supplier_delay", summary: "Late" }, "key-2")).rejects.toThrow("Case service returned 403");
  });
});
