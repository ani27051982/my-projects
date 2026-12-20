// Author: Animesh Kumar Dubey
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const auth = vi.hoisted(() => ({
  token: "token-1",
  tokenParsed: undefined as { realm_access?: { roles: unknown[] } } | undefined,
  init: vi.fn(),
  updateToken: vi.fn(),
}));

vi.mock("keycloak-js", () => ({
  default: class {
    get token() {
      return auth.token;
    }
    get tokenParsed() {
      return auth.tokenParsed;
    }
    init = auth.init;
    updateToken = auth.updateToken;
  },
}));

import { App } from "./App";

const sampleCase = {
  id: "case-1",
  disruptionType: "carrier_outage",
  summary: "Regional hub closed",
  status: "OPEN",
  createdAt: "2026-12-20T05:00:00Z",
};

describe("operations console", () => {
  beforeEach(() => {
    auth.init.mockReset().mockResolvedValue(true);
    auth.updateToken.mockReset().mockResolvedValue(true);
    auth.tokenParsed = { realm_access: { roles: ["OPS_ANALYST"] } };
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.innerHTML = '<div id="root"></div>';
  });

  it("renders safety boundary and sign-in state", async () => {
    auth.init.mockResolvedValue(false);
    render(<App />);
    expect(screen.getByText("HUMAN APPROVAL REQUIRED")).toBeInTheDocument();
    expect(await screen.findByText("Sign in is required to view tenant-scoped cases.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh cases" })).toBeDisabled();
  });

  it("loads tenant cases with the bearer token after sign-in", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => [sampleCase] });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    expect(await screen.findByText("Regional hub closed")).toBeInTheDocument();
    expect(screen.getByText("carrier outage")).toBeInTheDocument();
    expect(screen.getByText("Live case data loaded for the authenticated tenant.")).toBeInTheDocument();
    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/api\/v1\/cases$/);
    expect(options.headers.Authorization).toBe("Bearer token-1");
    expect(auth.updateToken).toHaveBeenCalledWith(30);
  });

  it("shows the API status when the case service refuses the request", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 403 }));
    render(<App />);
    expect(await screen.findByText("Case service returned 403")).toBeInTheDocument();
  });

  it("shows a generic message for non-Error failures and refreshes on demand", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce("network down")
      .mockResolvedValueOnce({ ok: true, json: async () => [] });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    expect(await screen.findByText("Could not load cases. Please retry.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Refresh cases" }));
    await waitFor(() =>
      expect(screen.getByText("Live case data loaded for the authenticated tenant.")).toBeInTheDocument(),
    );
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("opens an investigation for a case and posts it with the bearer token", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => [sampleCase] })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ status: "insufficient_evidence", risk_band: "unknown", model_calls: 5, findings: [], recommendations: [], conversation: [] }),
      })
      .mockResolvedValueOnce({ ok: false, status: 403 });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Investigate" }));
    await userEvent.type(screen.getByLabelText("Affected SKUs"), "SKU-1");
    await userEvent.type(screen.getByLabelText("Region"), "west");
    await userEvent.type(screen.getByLabelText("What was observed"), "Hub closed");
    await userEvent.click(screen.getByRole("button", { name: "Run investigation" }));
    expect(await screen.findByText("Not enough evidence to recommend an action")).toBeInTheDocument();
    const [url, options] = fetchMock.mock.calls[1];
    expect(url).toMatch(/\/api\/v1\/cases\/case-1\/investigations$/);
    expect(options.method).toBe("POST");
    expect(options.headers.Authorization).toBe("Bearer token-1");
    await userEvent.click(screen.getByRole("button", { name: "Run investigation" }));
    expect(await screen.findByText("Investigation service returned 403")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Hide investigation" }));
    expect(screen.queryByLabelText("Investigation")).not.toBeInTheDocument();
  });

  it("shows a read-only list to a user with none of the console roles", async () => {
    auth.tokenParsed = undefined;
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => [sampleCase] }));
    render(<App />);
    expect(await screen.findByText("Regional hub closed")).toBeInTheDocument();
    expect(screen.getByText(/Read-only access/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New case" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Investigate" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Decide" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Timeline" })).toBeInTheDocument();
  });

  it("lets an analyst create a case with an idempotency key and refreshes the list", async () => {
    const created = { ...sampleCase, id: "case-2", summary: "Supplier ETA slipped" };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => [sampleCase] })
      .mockResolvedValueOnce({ ok: true, status: 201, headers: new Headers(), json: async () => created })
      .mockResolvedValueOnce({ ok: true, json: async () => [sampleCase, created] });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    await screen.findByText("Regional hub closed");
    expect(screen.queryByText(/Read-only access/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New case" }));
    await userEvent.selectOptions(screen.getByLabelText("Disruption type"), "Supplier delay");
    await userEvent.type(screen.getByLabelText("Summary"), "Supplier ETA slipped");
    await userEvent.click(screen.getByRole("button", { name: "Create case" }));
    expect(await screen.findByText("Case case-2 created.")).toBeInTheDocument();
    expect(await screen.findByText("Supplier ETA slipped")).toBeInTheDocument();
    const [url, options] = fetchMock.mock.calls[1];
    expect(url).toMatch(/\/api\/v1\/cases$/);
    expect(options.method).toBe("POST");
    expect(options.headers.Authorization).toBe("Bearer token-1");
    expect(options.headers["Idempotency-Key"]).toMatch(/^[0-9a-f-]{36}$/);
    expect(JSON.parse(options.body)).toEqual({ disruptionType: "supplier_delay", summary: "Supplier ETA slipped" });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    await userEvent.click(screen.getByRole("button", { name: "Hide new case" }));
    expect(screen.queryByLabelText("New case")).not.toBeInTheDocument();
  });

  it("lets an approver record a decision and shows the policy version", async () => {
    auth.tokenParsed = { realm_access: { roles: ["APPROVER"] } };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => [sampleCase] })
      .mockResolvedValueOnce({
        ok: true,
        status: 201,
        json: async () => ({
          id: "d-1", caseId: "case-1", decision: "REJECTED", reason: "Not needed", checkerSubject: "approver-1",
          decidedAt: "2026-12-20T06:00:00Z", actionType: null, estimatedCost: null, policyVersion: "2026.12",
        }),
      });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    expect(screen.queryByRole("button", { name: "New case" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Decide" }));
    expect(screen.queryByRole("button", { name: "Investigate" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Reject"));
    await userEvent.type(screen.getByLabelText("Reason"), "Not needed");
    await userEvent.click(screen.getByRole("button", { name: "Record decision" }));
    expect(await screen.findByText("DECISION RECORDED · POLICY 2026.12")).toBeInTheDocument();
    const [url, options] = fetchMock.mock.calls[1];
    expect(url).toMatch(/\/api\/v1\/cases\/case-1\/approvals$/);
    expect(options.headers.Authorization).toBe("Bearer token-1");
    expect(JSON.parse(options.body)).toEqual({ decision: "REJECTED", reason: "Not needed" });
    await userEvent.click(screen.getByRole("button", { name: "Hide decision" }));
    expect(screen.queryByLabelText("Case decision")).not.toBeInTheDocument();
  });

  it("opens one case panel at a time and loads the case timeline", async () => {
    auth.tokenParsed = { realm_access: { roles: ["INCIDENT_COMMANDER", "APPROVER"] } };
    const event = {
      eventId: "e-1", eventType: "carrier_delay", source: "carrier", entityId: "carrier-9",
      summary: "Hub closed until Monday", occurredAt: "2026-12-20T04:00:00Z", receivedAt: "2026-12-20T04:00:05Z",
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => [sampleCase] })
      .mockResolvedValueOnce({ ok: true, json: async () => [event] });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Investigate" }));
    expect(screen.getByLabelText("Investigation")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Timeline" }));
    expect(screen.queryByLabelText("Investigation")).not.toBeInTheDocument();
    expect(await screen.findByText("Hub closed until Monday")).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][0]).toMatch(/\/api\/v1\/cases\/case-1\/events$/);
    expect(screen.getByRole("button", { name: "Investigate" })).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(screen.getByRole("button", { name: "Hide timeline" }));
    expect(screen.queryByLabelText("Case timeline")).not.toBeInTheDocument();
  });

  it("reports an unreachable identity provider", async () => {
    auth.init.mockRejectedValue(new Error("offline"));
    render(<App />);
    expect(await screen.findByText("Identity provider unavailable. Check OIDC configuration.")).toBeInTheDocument();
  });
});
