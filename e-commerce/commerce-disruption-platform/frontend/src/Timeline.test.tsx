// Author: Animesh Kumar Dubey
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Timeline } from "./Timeline";

const event = {
  eventId: "e-1",
  eventType: "shipment_delayed",
  source: "carrier",
  entityId: "carrier-9",
  summary: "Hub closed until Monday",
  occurredAt: "2026-12-20T04:00:00Z",
  receivedAt: "2026-12-20T04:00:05Z",
};

describe("case timeline", () => {
  it("lists source, event type, summary and time for each event", async () => {
    const loadEvents = vi.fn().mockResolvedValue([event]);
    render(<Timeline caseId="case-1" loadEvents={loadEvents} />);
    expect(screen.getByText("Loading timeline…")).toBeInTheDocument();
    expect(await screen.findByText("Hub closed until Monday")).toBeInTheDocument();
    expect(screen.getByText("carrier")).toBeInTheDocument();
    expect(screen.getByText("shipment delayed")).toBeInTheDocument();
    expect(screen.getByText(new Date(event.occurredAt).toLocaleString())).toHaveAttribute("datetime", event.occurredAt);
    expect(loadEvents).toHaveBeenCalledWith("case-1");
  });

  it("says when there are no events yet", async () => {
    render(<Timeline caseId="case-1" loadEvents={vi.fn().mockResolvedValue([])} />);
    expect(await screen.findByText("No events yet")).toBeInTheDocument();
  });

  it("shows the service error and a generic message for unknown failures", async () => {
    render(<Timeline caseId="case-1" loadEvents={vi.fn().mockRejectedValue(new Error("Timeline service returned 500"))} />);
    expect(await screen.findByText("Timeline service returned 500")).toBeInTheDocument();
    render(<Timeline caseId="case-2" loadEvents={vi.fn().mockRejectedValue("offline")} />);
    expect(await screen.findByText("Could not load the timeline. Please retry.")).toBeInTheDocument();
  });

  it("ignores a response that arrives after the panel closed", async () => {
    let finish: (value: unknown) => void = () => {};
    const loadEvents = vi.fn().mockReturnValue(new Promise((resolve) => (finish = resolve)));
    const { unmount } = render(<Timeline caseId="case-1" loadEvents={loadEvents} />);
    unmount();
    finish([event]);
    await Promise.resolve();
    expect(screen.queryByText("Hub closed until Monday")).not.toBeInTheDocument();
  });
});
