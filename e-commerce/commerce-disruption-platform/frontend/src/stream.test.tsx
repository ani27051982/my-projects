// Author: Animesh Kumar Dubey
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { followInvestigation } from "./stream";
import { backend, events, refuse } from "./test-backend";

vi.mock("keycloak-js", async () => ({ default: (await import("./test-backend")).FakeKeycloak }));

const STREAM = "GET /api/v1/cases/case-1/investigations/inv-1/stream";
const follow = (signal = new AbortController().signal) => followInvestigation("case-1", "inv-1", vi.fn(), signal);

describe("following an investigation", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("gives up after nine failures in a row and says why", async () => {
    const network = backend({ [STREAM]: [() => refuse(503)] });
    const outcome = expect(follow()).rejects.toThrow("Investigation service returned 503");
    await vi.runAllTimersAsync();
    await outcome;
    expect(network.calls).toHaveLength(9);
  });

  it("opens the stream again when the server ends it before the investigation does", async () => {
    backend({ [STREAM]: [events(""), events("event:finished\r\ndata:FAILED\r\n\r\n")] });
    const outcome = follow();
    await vi.runAllTimersAsync();
    expect(await outcome).toBe("FAILED");
  });

  it("stops at once when nobody watches any more, also while it waits", async () => {
    const watching = new AbortController();
    const network = backend({ [STREAM]: [() => refuse(503)] });
    const outcome = follow(watching.signal);
    await vi.advanceTimersByTimeAsync(10);
    watching.abort();
    expect(await outcome).toBeNull();
    expect(network.calls).toHaveLength(1);
  });
});
