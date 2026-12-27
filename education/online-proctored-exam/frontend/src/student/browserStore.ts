// Author: Animesh Kumar Dubey

export interface Draft {
  /** The text the server has not confirmed, or null when only other versions are kept. */
  text: string | null;
  /** What the server can have when nothing was changed elsewhere. */
  expected: readonly string[];
  /** Versions the student has not chosen between yet. */
  others: readonly string[];
}
export type Drafts = Record<string, Draft>;

/** An earlier version of this page stored the text alone. It may only fill a question that has no answer. */
const asDraft = (stored: Draft | string): Draft =>
  (typeof stored === 'string' ? { text: stored, expected: [''], others: [] } : stored);

/** Storage can be full or switched off. The exam must go on without it. */
function read(key: string): Drafts {
  try {
    const stored = JSON.parse(sessionStorage.getItem(key) ?? '{}') as Record<string, Draft | string>;
    return Object.fromEntries(Object.entries(stored).map(([questionId, draft]) => [questionId, asDraft(draft)]));
  } catch {
    return {};
  }
}

function write(key: string, value: Drafts): void {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Nothing to do: the server copy is the one that counts.
  }
}

export interface DraftStore {
  read(): Drafts;
  write(drafts: Drafts): void;
}

/** Text the server has not confirmed yet. It lives in this tab only and is removed once saved. */
export function draftStore(attemptId: string): DraftStore {
  const key = `northstar.drafts.${attemptId}`;
  return {
    read: () => read(key),
    write: (drafts) => {
      if (Object.keys(drafts).length > 0) write(key, drafts);
      else sessionStorage.removeItem(key);
    },
  };
}
