// Author: Animesh Kumar Dubey
import { FormEvent, useRef, useState } from "react";
import type { CaseItem, CreatedCase, DisruptionType, NewCaseBody } from "./api";

export const DISRUPTION_TYPES: { value: DisruptionType; label: string }[] = [
  { value: "supplier_delay", label: "Supplier delay" },
  { value: "carrier_outage", label: "Carrier outage" },
  { value: "warehouse_backlog", label: "Warehouse backlog" },
  { value: "inventory_shortage", label: "Inventory shortage" },
];

type Props = {
  create: (body: NewCaseBody, idempotencyKey: string) => Promise<CreatedCase>;
  onCreated: (item: CaseItem) => void | Promise<void>;
};

/** Opens a new disruption case. A retry of the same form content reuses its idempotency key. */
export function NewCase({ create, onCreated }: Props) {
  const [type, setType] = useState<DisruptionType>("supplier_delay");
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const pending = useRef<{ key: string; content: string } | null>(null);
  const inFlight = useRef(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (inFlight.current) return;
    inFlight.current = true;
    const body: NewCaseBody = { disruptionType: type, summary: summary.trim() };
    const content = JSON.stringify(body);
    if (pending.current?.content !== content) pending.current = { key: crypto.randomUUID(), content };
    setBusy(true);
    setError("");
    setConfirmation("");
    try {
      const { item, replayed } = await create(body, pending.current.key);
      pending.current = null;
      setSummary("");
      setConfirmation(replayed ? `Case ${item.id} was already created; no duplicate was made.` : `Case ${item.id} created.`);
      await onCreated(item);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not create the case. Please retry.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="form-panel" aria-label="New case">
      <form onSubmit={submit}>
        <label>Disruption type
          <select value={type} onChange={(e) => setType(e.target.value as DisruptionType)}>
            {DISRUPTION_TYPES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        <label className="wide">Summary
          <textarea value={summary} onChange={(e) => setSummary(e.target.value)} maxLength={4000} rows={3} placeholder="Supplier ETA moved by three days for SKU-1" required />
        </label>
        <button type="submit" disabled={busy}>{busy ? "Creating…" : "Create case"}</button>
      </form>
      {confirmation && <p className="confirmation" role="status">{confirmation}</p>}
      {error && <p className="notice" role="alert">{error}</p>}
    </section>
  );
}
