// Author: Animesh Kumar Dubey
import { useEffect, useState } from "react";
import type { CaseEvent } from "./api";

type Props = {
  caseId: string;
  loadEvents: (caseId: string) => Promise<CaseEvent[]>;
};

/** Lists the events recorded against a case, oldest first as the service returns them. */
export function Timeline({ caseId, loadEvents }: Props) {
  const [events, setEvents] = useState<CaseEvent[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    loadEvents(caseId)
      .then((list) => active && setEvents(list))
      .catch((failure) => active && setError(failure instanceof Error ? failure.message : "Could not load the timeline. Please retry."));
    return () => {
      active = false;
    };
  }, [caseId, loadEvents]);

  return (
    <section className="form-panel timeline" aria-label="Case timeline">
      <p className="eyebrow">CASE TIMELINE</p>
      {error ? <p className="notice" role="alert">{error}</p>
        : !events ? <p className="notice">Loading timeline…</p>
        : events.length === 0 ? <p className="notice">No events yet</p>
        : (
          <ol className="events">
            {events.map((event) => (
              <li key={event.eventId}>
                <span className="source">{event.source}</span>
                <strong>{event.eventType.replaceAll("_", " ")}</strong>
                <p>{event.summary}</p>
                <Assessment event={event} />
                <small><time dateTime={event.occurredAt}>{new Date(event.occurredAt).toLocaleString()}</time> · {event.entityId}</small>
              </li>
            ))}
          </ol>
        )}
    </section>
  );
}

/** Advisory ML signals for one event: zero-shot urgency, a category that disagrees with the source, and anomalies. */
function Assessment({ event }: { event: CaseEvent }) {
  if (!event.urgency) return null;
  return (
    <span className="assessment" aria-label="ML triage">
      <span className={`tag urgency-${event.urgency}`}>{event.urgency}</span>
      {event.triageCategoryMatches === false && event.triageCategory ? (
        <span className="tag">reads like {event.triageCategory.replaceAll("_", " ")}</span>
      ) : null}
      {event.anomalous ? (
        <span className="tag unusual">unusual{typeof event.anomalyScore === "number" ? ` ${Math.round(event.anomalyScore * 100)}%` : ""}</span>
      ) : null}
    </span>
  );
}
