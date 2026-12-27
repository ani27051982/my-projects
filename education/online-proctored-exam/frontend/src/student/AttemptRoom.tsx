// Author: Animesh Kumar Dubey
import { useRef, useState } from 'react';
import type { Attempt, Exam } from '../api/types';
import { Message } from '../components/Message';
import { clockText } from '../lib/format';
import { ProctorPanel } from '../proctoring/ProctorPanel';
import { useProctoring } from '../proctoring/useProctoring';
import { QuestionField } from './QuestionField';
import { QuestionNavigator } from './QuestionNavigator';
import { SaveStatus } from './SaveStatus';
import { SubmitDialog } from './SubmitDialog';
import { useAttempt } from './useAttempt';

interface Props {
  exam: Exam;
  initial: Attempt;
  onSubmitted: (attempt: Attempt, lostText: boolean) => void;
}

export function AttemptRoom({ exam, initial, onSubmitted }: Props) {
  const page = useRef<HTMLDivElement>(null);
  const questions = initial.questions ?? [];
  const [confirming, setConfirming] = useState(false);
  const closeWindow = useRef(() => {});
  const room = useAttempt({ initial, onSubmitted, onBeforeSubmit: () => closeWindow.current() });
  const timeOver = room.stage === 'time_over';
  const proctoring = useProctoring({
    attemptId: initial.attempt_id,
    enabled: exam.proctored && !timeOver,
    clock: room.clock,
    answers: page,
  });
  closeWindow.current = proctoring.closeWindow;

  const answered = (questionId: string) => Boolean(room.answers[questionId]?.trim());
  const locked = room.stage !== 'open';

  return (
    <>
      <div className="exam-bar">
        <h1>{exam.title}</h1>
        <SaveStatus state={room.saving} />
        <p className={room.seconds <= 60 ? 'timer timer-low' : 'timer'} role="timer" aria-live="off">
          <span className="visually-hidden">Time left </span>{clockText(room.seconds)}
        </p>
        <button type="button" className="button button-primary" disabled={locked} onClick={() => setConfirming(true)}>
          Submit exam
        </button>
      </div>
      <p className="visually-hidden" role="status">{room.announcement}</p>
      <Message>{timeOver && 'Time is over. Your answers are being submitted. Keep this page open.'}</Message>

      <div className="room">
        <aside className="room-side">
          <QuestionNavigator questions={questions} answered={answered} />
          {exam.proctored && <ProctorPanel proctoring={proctoring} />}
        </aside>
        <div ref={page} className="room-main">
          {questions.map((question, index) => (
            <QuestionField
              key={question.id}
              number={index + 1}
              question={question}
              value={room.answers[question.id] ?? ''}
              error={room.saving.rejected[question.id]}
              disabled={locked}
              others={room.saving.others[question.id]}
              onChange={room.answer}
              onUse={room.useVersion}
              onDiscard={room.discardVersion}
            />
          ))}
        </div>
      </div>

      {confirming && !timeOver && (
        <SubmitDialog
          unanswered={questions.flatMap(({ id, prompt }, index) =>
            (answered(id) ? [] : [{ number: index + 1, prompt }]))}
          onSubmit={room.submit}
          onClose={() => setConfirming(false)}
        />
      )}
    </>
  );
}
