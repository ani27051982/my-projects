// Author: Animesh Kumar Dubey

/** Storage can be full or switched off. The exam must go on without it. */
function read(key: string): Record<string, string> {
  try {
    return (JSON.parse(sessionStorage.getItem(key) ?? 'null') as Record<string, string> | null) ?? {};
  } catch {
    return {};
  }
}

function write(key: string, value: Record<string, string>): void {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Nothing to do: the server copy is the one that counts.
  }
}

export interface DraftStore {
  read(): Record<string, string>;
  write(drafts: Record<string, string>): void;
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
