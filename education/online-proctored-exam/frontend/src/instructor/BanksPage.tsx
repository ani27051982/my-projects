// Author: Animesh Kumar Dubey
import { useState } from 'react';
import type { QuestionBankSummary } from '../api/types';
import { Dialog } from '../components/Dialog';
import { LoadState, Message } from '../components/Message';
import { dateTimeText, plural } from '../lib/format';
import { goTo } from '../lib/useHashRoute';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { useApi } from '../session';

export function BanksPage() {
  const api = useApi();
  const banks = useLoad(api.listBanks, 'banks');
  return (
    <>
      <header className="page-head page-head-row">
        <div>
          <p><a href="#/">All exams</a></p>
          <h1>Question banks</h1>
          <p className="lead">Questions for many exams. An exam can give every student a different selection.</p>
        </div>
        <button type="button" className="button button-primary" onClick={() => goTo('bank')}>New question bank</button>
      </header>
      <LoadState loading={banks.loading && !banks.data} error={banks.error} onRetry={() => void banks.reload()} />
      {banks.data?.length === 0 && <p className="card empty">There are no question banks yet.</p>}
      <ul className="card-list">
        {banks.data?.map((bank) => <BankRow key={bank.bank_id} bank={bank} onDeleted={banks.reload} />)}
      </ul>
    </>
  );
}

function BankRow({ bank, onDeleted }: { bank: QuestionBankSummary; onDeleted: () => Promise<void> }) {
  const api = useApi();
  const [asking, setAsking] = useState(false);
  const { busy, error, run } = useAction();
  const remove = () => run(async () => {
    await api.deleteBank(bank.bank_id);
    await onDeleted();
  });
  return (
    <li className="card exam-card">
      <div>
        <h2>{bank.name}</h2>
        {bank.description && <p>{bank.description}</p>}
        <p className="facts">
          <span>{plural(bank.question_count, 'question')}</span>
          <span>{bank.points === null ? 'Different points, so exams can\'t draw from it' : `${plural(bank.points, 'point')} each`}</span>
          <span>Changed {dateTimeText(bank.updated_at)}</span>
        </p>
      </div>
      <div className="button-row">
        <button type="button" className="button" onClick={() => goTo('bank', bank.bank_id)}>Edit</button>
        <button type="button" className="button" onClick={() => setAsking(true)}>Delete</button>
      </div>
      {asking && (
        <Dialog title={`Delete ${bank.name}?`} onClose={() => setAsking(false)}>
          <p>Published exams keep their own copies. A draft that draws from this bank can't be published any more.</p>
          <Message tone="error">{error}</Message>
          <div className="button-row">
            <button type="button" className="button button-primary" disabled={busy} onClick={() => void remove()}>Delete question bank</button>
            <button type="button" className="button" onClick={() => setAsking(false)}>Keep it</button>
          </div>
        </Dialog>
      )}
    </li>
  );
}
