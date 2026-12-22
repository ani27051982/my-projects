// Author: Animesh Kumar Dubey
import { useState } from 'react';
import type { Outcome } from '../api/types';
import { useHashRoute } from '../lib/useHashRoute';
import { CasePage } from './CasePage';
import { QueuePage } from './QueuePage';

export interface DecisionDraft {
  outcome: Outcome | null;
  reason: string;
}

const NO_DRAFT: DecisionDraft = { outcome: null, reason: '' };

/** Keeps one unfinished decision per case, so words written for one student never end up in another's case. */
export function ReviewerWorkspace() {
  const [view, id] = useHashRoute();
  const [drafts, setDrafts] = useState<Record<string, DecisionDraft>>({});
  if (view !== 'case' || !id) return <QueuePage />;
  return (
    <CasePage
      key={id}
      caseId={id}
      draft={drafts[id] ?? NO_DRAFT}
      onDraft={(draft) => setDrafts((now) => ({ ...now, [id]: draft }))}
    />
  );
}
