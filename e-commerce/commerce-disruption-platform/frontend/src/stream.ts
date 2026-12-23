// Author: Animesh Kumar Dubey
import { apiFetch, failure, InvestigationStatus } from "./api";

export type Step = { seq: number; agent: string; kind: string; text: string; at: string };

const TRIES = 8;
const WAIT_MS = 1000;

const pause = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      resolve();
    }, { once: true });
  });

/** One server-sent event: its fields by name. Lines that start with a colon keep the connection open. */
function fields(block: string): Record<string, string> {
  const found: Record<string, string> = {};
  for (const line of block.split("\n")) {
    const colon = line.indexOf(":");
    if (colon > 0) found[line.slice(0, colon)] = line.slice(colon + 1).replace(/^ /, "");
  }
  return found;
}

/**
 * Follows an investigation until it ends, and returns how it ended, or null when `signal` stopped it.
 *
 * The browser's EventSource cannot send an access token, so this reads the stream with fetch. After
 * a broken connection it goes on behind the last step it has seen.
 */
export async function followInvestigation(
  caseId: string,
  id: string,
  onStep: (step: Step) => void,
  signal: AbortSignal,
): Promise<InvestigationStatus | null> {
  const path = `/api/v1/cases/${encodeURIComponent(caseId)}/investigations/${encodeURIComponent(id)}/stream`;
  let last = "0";
  let failures = 0;
  while (!signal.aborted) {
    try {
      const response = await apiFetch(path, { headers: { "Last-Event-ID": last }, signal });
      if (!response.ok) throw await failure("Investigation service", response);
      const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
      let text = "";
      for (let part = await reader.read(); !part.done; part = await reader.read()) {
        text += part.value.replaceAll("\r", "");
        const blocks = text.split("\n\n");
        text = blocks.pop()!;
        for (const event of blocks.map(fields)) {
          if (event.event === "finished") return event.data as InvestigationStatus;
          if (event.event !== "step") continue;
          last = event.id;
          failures = 0;
          onStep(JSON.parse(event.data));
        }
      }
    } catch (error) {
      if (!signal.aborted && failures >= TRIES) throw error;
    }
    failures += 1;
    await pause(WAIT_MS, signal);
  }
  return null;
}
