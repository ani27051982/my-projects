// Author: Animesh Kumar Dubey
import type { ReviewCaseDetail } from '../api/types';
import { LoadState } from '../components/Message';
import { dateTimeText } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { useSession } from '../session';
import { AppealPanel } from './AppealPanel';
import { DecisionForm } from './DecisionForm';
import { PolicySearch } from './PolicySearch';
import type { DecisionDraft } from './ReviewerWorkspace';
import { SignalSummary } from './SignalSummary';
import { Timeline } from './Timeline';
import { OUTCOME_WORDS, policyQuery, SOURCE_WORDS, STATUS_WORDS } from './words';

interface Props {
  caseId: string;
  draft: DecisionDraft;
  onDraft: (draft: DecisionDraft) => void;
}

export function CasePage({ caseId, draft, onDraft }: Props) {
  const { api, identity } = useSession();
  const page = useLoad(() => api.getCase(caseId), caseId);
  if (!page.data) return <LoadState loading={page.loading} error={page.error} onRetry={() => void page.reload()} />;
  const item = page.data;
  return (
    <>
      <header className="page-head">
        <p><a href="#/">Review queue</a></p>
        <h1>Attempt {item.attempt_id}</h1>
        <p className="facts">
          <span className="badge">{STATUS_WORDS[item.status]}</span>
          <span>{SOURCE_WORDS[item.source]}</span>
          <span>Opened {dateTimeText(item.created_at)}</span>
        </p>
      </header>
      <SignalSummary risk={item.risk} session={item.session} />
      <Timeline windows={item.timeline ?? []} />
      <PolicySearch initialQuery={policyQuery(item.risk)} />
      {item.outcome && <Decision item={item} />}
      {item.appeal && <AppealPanel item={item} viewerId={identity.userId} onDecided={page.reload} />}
      {item.status === 'open' && (
        <DecisionForm caseId={caseId} draft={draft} onDraft={onDraft} onDecided={page.reload} />
      )}
    </>
  );
}

function Decision({ item }: { item: ReviewCaseDetail }) {
  return (
    <section className="card" aria-labelledby="decided-title">
      <h2 id="decided-title">First decision: {item.outcome && OUTCOME_WORDS[item.outcome]}</h2>
      <p>{item.reason}</p>
      <p className="muted">By {item.reviewer_id}{item.decided_at && `, ${dateTimeText(item.decided_at)}`}</p>
    </section>
  );
}
