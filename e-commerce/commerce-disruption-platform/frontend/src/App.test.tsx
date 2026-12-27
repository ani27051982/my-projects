// Author: Animesh Kumar Dubey
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { PAGE_SIZE } from "./api";
import { auth, backend, caseItem, refuse, signIn } from "./test-backend";

vi.mock("keycloak-js", async () => ({ default: (await import("./test-backend")).FakeKeycloak }));

const CASES = "GET /api/v1/cases";
const LOADED = "Live case data loaded for the authenticated tenant.";

describe("operations console", () => {
  beforeEach(() => {
    auth.init.mockReset().mockResolvedValue(true);
    signIn("OPS_ANALYST");
  });

  it("mounts into the page and signs in with the settings of the web server", async () => {
    backend({ [CASES]: [[caseItem]] });
    document.body.innerHTML = '<div id="root"></div>';
    await act(() => import("./main"));
    expect(await screen.findByText("Regional hub closed")).toBeInTheDocument();
    expect(auth.settings).toEqual({ url: "http://sso.unit", realm: "commerce", clientId: "commerce-console" });
    document.body.innerHTML = "";
  });

  it("asks for a sign-in before it shows anything", async () => {
    auth.init.mockResolvedValue(false);
    render(<App />);
    expect(screen.getByText("HUMAN APPROVAL REQUIRED")).toBeInTheDocument();
    expect(await screen.findByText("Sign in is required to view tenant-scoped cases.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh cases" })).toBeDisabled();
  });

  it("reports an unreachable identity provider", async () => {
    auth.init.mockRejectedValue(new Error("offline"));
    render(<App />);
    expect(await screen.findByText("Identity provider unavailable. Check OIDC configuration.")).toBeInTheDocument();
  });

  it("loads the tenant's cases with the bearer token", async () => {
    const network = backend({ [CASES]: [[caseItem, { ...caseItem, id: "case-2", status: "CLOSED" }]] });
    render(<App />);
    expect(await screen.findAllByText("Regional hub closed")).toHaveLength(2);
    expect(screen.getByText("OPEN CASES").closest("article")).toHaveTextContent("1");
    expect(screen.getByText(LOADED)).toBeInTheDocument();
    expect(network.calls[0].path).toBe("/api/v1/cases?limit=50");
    expect(network.calls[0].headers.Authorization).toBe("Bearer token-1");
    expect(auth.updateToken).toHaveBeenCalledWith(30);
  });

  it("loads older cases behind the last one it shows", async () => {
    const page = Array.from({ length: PAGE_SIZE }, (_, index) => ({ ...caseItem, id: `case-${index}`, createdAt: `2026-12-20T05:00:${String(59 - index).padStart(2, "0")}Z` }));
    const network = backend({ [CASES]: [page, [{ ...caseItem, id: "case-old", summary: "An old one" }]] });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Load older cases" }));
    expect(await screen.findByText("An old one")).toBeInTheDocument();
    expect(network.calls[1].path).toBe(`/api/v1/cases?limit=50&before=${encodeURIComponent(page.at(-1)!.createdAt)}`);
    expect(screen.queryByRole("button", { name: "Load older cases" })).not.toBeInTheDocument();
    expect(screen.getByText("OPEN CASES").closest("article")).toHaveTextContent("51");
  });

  it("explains a failure and loads again on demand", async () => {
    backend({ [CASES]: [refuse(403), "network down", []] });
    render(<App />);
    expect(await screen.findByText("Case service returned 403")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Refresh cases" }));
    expect(await screen.findByText("Could not load cases. Please retry.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Refresh cases" }));
    expect(await screen.findByText(LOADED)).toBeInTheDocument();
  });

  it("creates a case with an idempotency key and shows it in the list", async () => {
    const created = { ...caseItem, id: "case-2", summary: "Supplier ETA slipped" };
    const network = backend({ [CASES]: [[caseItem], [created, caseItem]], "POST /api/v1/cases": [created] });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "New case" }));
    await userEvent.type(screen.getByLabelText("Summary"), "Supplier ETA slipped");
    await userEvent.click(screen.getByRole("button", { name: "Create case" }));
    expect(await screen.findByText("Case case-2 created.")).toBeInTheDocument();
    expect(await screen.findByText("Supplier ETA slipped")).toBeInTheDocument();
    expect(network.of("POST /api/v1/cases")[0].headers["Idempotency-Key"]).toMatch(/^[0-9a-f-]{36}$/);
    await userEvent.click(screen.getByRole("button", { name: "Hide new case" }));
    expect(screen.queryByLabelText("New case")).not.toBeInTheDocument();
  });

  const buttons = () => screen.getAllByRole("button").map((button) => button.textContent);

  it.each([
    [["OPS_ANALYST"], ["New case", "Knowledge", "Refresh cases", "Investigate", "Decision", "Timeline"]],
    [["APPROVER"], ["Refresh cases", "Decision", "Timeline"]],
  ])("offers %s only what the role may do", async (roles, expected) => {
    signIn(...roles);
    backend({ [CASES]: [[caseItem]] });
    render(<App />);
    await screen.findByText("Regional hub closed");
    expect(buttons()).toEqual(expected);
  });

  it.each([
    [["KNOWLEDGE_EDITOR"], ["Knowledge", "Refresh cases"]],
    [[], ["Refresh cases"]],
  ])("tells %s that the API shows them no cases", async (roles, expected) => {
    signIn(...roles);
    const network = backend({ [CASES]: [refuse(403)] });
    render(<App />);
    expect(await screen.findByText(/Your account may not see cases/)).toBeInTheDocument();
    expect(buttons()).toEqual(expected);
    expect(screen.getByRole("button", { name: "Refresh cases" })).toBeDisabled();
    expect(network.of(CASES)).toHaveLength(0);
  });

  it("opens one panel of a case at a time", async () => {
    signIn("INCIDENT_COMMANDER", "APPROVER");
    backend({
      [CASES]: [[caseItem]],
      "GET /api/v1/cases/case-1": [{ ...caseItem, decision: null, outcome: null }],
      "GET /api/v1/cases/case-1/investigations": [[]],
      "GET /api/v1/cases/case-1/events": [[{ eventId: "e-1", eventType: "carrier_delay", source: "carrier", entityId: "carrier-9", summary: "Hub closed until Monday", occurredAt: "2026-12-20T04:00:00Z", receivedAt: "2026-12-20T04:00:05Z" }]],
      "GET /api/v1/knowledge/documents": [[]],
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Investigate" }));
    expect(screen.getByLabelText("Investigation")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Decision" }));
    expect(await screen.findByRole("form", { name: "Your decision" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Investigation")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Timeline" }));
    expect(await screen.findByText("Hub closed until Monday")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Hide timeline" }));
    expect(screen.queryByLabelText("Case timeline")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Knowledge" }));
    await waitFor(() => expect(screen.getByLabelText("Knowledge")).toHaveTextContent("No documents"));
    await userEvent.click(screen.getByRole("button", { name: "Hide knowledge" }));
    expect(screen.queryByLabelText("Knowledge")).not.toBeInTheDocument();
  });
});
