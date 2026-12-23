// Author: Animesh Kumar Dubey
import { useState } from 'react';
import type { ConsentChoices } from '../api/types';
import { LoadState, Message } from '../components/Message';
import { dateTimeText, plural } from '../lib/format';
import { goTo } from '../lib/useHashRoute';
import { useAction } from '../lib/useAction';
import { useLoad } from '../lib/useLoad';
import { ConsentForm } from '../proctoring/ConsentForm';
import { useApi } from '../session';

/** Everything a student reads and decides before the timer starts. */
export function StartPage({ examId }: { examId: string }) {
  const api = useApi();
  // One key for this visit: pressing the button again after a lost answer returns the same attempt.
  const [startKey] = useState(() => crypto.randomUUID());
  const { busy, error, run } = useAction();
  const page = useLoad(async () => {
    const exam = (await api.listExams()).find(({ exam_id }) => exam_id === examId);
    if (!exam) throw new Error('This exam is not open for you.');
    return { exam, notice: exam.proctored ? await api.getNotice() : null };
  }, examId);

  const start = (consent?: { version: string; choices: ConsentChoices }) => run(async () => {
    const attempt = await api.startAttempt(examId, startKey);
    if (consent) {
      // The timer runs now. If this fails, the exam still opens and the panel there asks again.
      await api.giveConsent(attempt.attempt_id, consent.version, consent.choices).catch(() => undefined);
    }
    goTo('room', examId);
  });

  if (!page.data) return <LoadState loading={page.loading} error={page.error} onRetry={() => void page.reload()} />;
  const { exam, notice } = page.data;
  return (
    <>
      <header className="page-head">
        <p><a href="#/">All exams</a></p>
        <h1>{exam.title}</h1>
        <p className="lead">
          {plural(exam.question_count, 'question')}, {plural(exam.duration_minutes, 'minute')}. The timer starts when
          you press a start button and keeps running if you close this page.
          {exam.closes_at && ` You can start until ${dateTimeText(exam.closes_at)} and then have the whole time.`}
        </p>
      </header>
      <section className="card" aria-labelledby="ready-title">
        <h2 id="ready-title">{notice ? 'Before you start: measuring' : 'Ready?'}</h2>
        {notice
          ? <ConsentForm
              notice={notice}
              busy={busy}
              action="Start exam"
              onChoose={(choices) => void start({ version: notice.version, choices })}
            />
          : <>
              <p>This exam is not proctored. Nothing is measured.</p>
              <button type="button" className="button button-primary" disabled={busy} onClick={() => void start()}>
                Start exam
              </button>
            </>}
        <Message tone="error">{error}</Message>
      </section>
    </>
  );
}
