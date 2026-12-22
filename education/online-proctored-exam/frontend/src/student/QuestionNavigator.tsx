// Author: Animesh Kumar Dubey
import type { Question } from '../api/types';
import { questionAnchor } from './QuestionField';

interface Props {
  questions: readonly Question[];
  answered: (questionId: string) => boolean;
}

export function QuestionNavigator({ questions, answered }: Props) {
  const done = questions.filter(({ id }) => answered(id)).length;
  function show(number: number) {
    const heading = document.getElementById(questionAnchor(number));
    heading?.focus({ preventScroll: true });
    heading?.scrollIntoView?.({ block: 'start' });
  }
  return (
    <nav className="card navigator" aria-labelledby="navigator-title">
      <h2 id="navigator-title">Questions</h2>
      <p className="muted">{done} of {questions.length} answered</p>
      <ol>
        {questions.map(({ id }, index) => (
          <li key={id}>
            <button
              type="button"
              className={answered(id) ? 'step step-done' : 'step'}
              aria-label={`Question ${index + 1}, ${answered(id) ? 'answered' : 'not answered'}`}
              onClick={() => show(index + 1)}
            >
              {index + 1}
            </button>
          </li>
        ))}
      </ol>
    </nav>
  );
}
