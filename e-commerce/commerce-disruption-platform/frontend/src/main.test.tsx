// Author: Animesh Kumar Dubey
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const auth = vi.hoisted(() => ({
  token: "token-1",
  init: vi.fn(),
  updateToken: vi.fn(),
}));

vi.mock("keycloak-js", () => ({
  default: class {
    get token() {
      return auth.token;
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
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByLabelText("Investigation")).not.toBeInTheDocument();
  });

  it("reports an unreachable identity provider", async () => {
    auth.init.mockRejectedValue(new Error("offline"));
    render(<App />);
    expect(await screen.findByText("Identity provider unavailable. Check OIDC configuration.")).toBeInTheDocument();
  });
});
