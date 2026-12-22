// Author: Animesh Kumar Dubey
import { useState } from 'react';
import { goTo, useHashRoute } from '../lib/useHashRoute';
import { AttemptPage } from './AttemptPage';
import { ExamList } from './ExamList';
import { ResultPage } from './ResultPage';
import { StartPage } from './StartPage';

export function StudentWorkspace() {
  const [view, id] = useHashRoute();
  const [lostText, setLostText] = useState(false);
  if (view === 'start' && id) return <StartPage examId={id} />;
  if (view === 'room' && id) {
    return (
      <AttemptPage
        examId={id}
        onSubmitted={(attempt, lost) => { setLostText(lost); goTo('result', attempt.attempt_id); }}
      />
    );
  }
  if (view === 'result' && id) return <ResultPage attemptId={id} lostText={lostText} />;
  return <ExamList />;
}
