// Author: Animesh Kumar Dubey
import { FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, KnowledgeDocument, listDocuments, uploadDocument } from "./api";

const CATEGORIES = [
  "inventory_policy", "supplier_playbook", "substitution_policy", "fulfillment_playbook", "carrier_policy",
  "warehouse_playbook", "customer_care_policy", "refund_policy", "service_playbook",
];
const STATUS: Record<KnowledgeDocument["status"], string> = {
  PENDING: "waiting to be indexed",
  INDEXED: "almost ready",
  ACTIVE: "in use",
  REPLACED: "replaced",
  FAILED: "failed",
};
const LOOK_AGAIN_MS = 2000;
const EMPTY = { sourceId: "", title: "", category: CATEGORIES[0], text: "" };

/** The policies and playbooks the agents may cite. A new version replaces the old one by itself. */
export function Knowledge({ canUpload }: { canUpload: boolean }) {
  const [documents, setDocuments] = useState<KnowledgeDocument[] | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const unfinished = documents?.some((item) => item.status === "PENDING" || item.status === "INDEXED");

  const refresh = useCallback(async () => {
    try {
      setDocuments(await listDocuments());
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not load the documents. Please retry.");
    }
  }, []);

  useEffect(() => void refresh(), [refresh]);
  // Look again after every answer while a version is still on its way into the index.
  useEffect(() => {
    if (!unfinished) return;
    const timer = setTimeout(refresh, LOOK_AGAIN_MS);
    return () => clearTimeout(timer);
  }, [documents, unfinished, refresh]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await uploadDocument({ ...form, title: form.title.trim(), text: form.text.trim() });
      setForm(EMPTY);
      await refresh();
    } catch (failure) {
      const conflict = failure instanceof ApiError && failure.code === "DOCUMENT_VERSION_CONFLICT";
      setError(conflict ? "Someone else uploaded this document at the same moment. Send it again if yours is newer."
        : failure instanceof Error ? failure.message : "Could not save the document. Please retry.");
    } finally {
      setBusy(false);
    }
  }

  const change = (name: keyof typeof EMPTY) => (event: { target: { value: string } }) => setForm({ ...form, [name]: event.target.value });
  return (
    <section className="form-panel" aria-label="Knowledge">
      {canUpload && (
        <form onSubmit={submit}>
          <label>Document name<input value={form.sourceId} onChange={change("sourceId")} pattern="[A-Za-z0-9._\-]{1,200}" title="Letters, digits, dots, dashes and underscores" placeholder="transfer-policy" required /></label>
          <label>Title<input value={form.title} onChange={change("title")} maxLength={200} placeholder="Transfer policy" required /></label>
          <label>Category<select value={form.category} onChange={change("category")}>{CATEGORIES.map((item) => <option key={item} value={item}>{item.replaceAll("_", " ")}</option>)}</select></label>
          <label className="wide">Text<textarea value={form.text} onChange={change("text")} maxLength={12000} rows={4} required /></label>
          <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save new version"}</button>
        </form>
      )}
      {error && <p className="notice" role="alert">{error}</p>}
      {documents && (documents.length === 0 ? <p className="notice">No documents have been uploaded yet.</p> : (
        <ul className="documents" aria-label="Documents">
          {documents.map((item) => (
            <li key={item.id}>
              <strong>{item.title}</strong> <small>{item.sourceId} · version {item.version} · {item.category.replaceAll("_", " ")}</small>
              <span className={`tag ${item.status.toLowerCase()}`}>{STATUS[item.status]}</span>
              {item.problem && <p>{item.problem}</p>}
            </li>
          ))}
        </ul>
      ))}
    </section>
  );
}
