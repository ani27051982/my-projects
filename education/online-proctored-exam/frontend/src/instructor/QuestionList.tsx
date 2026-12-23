// Author: Animesh Kumar Dubey
import type { DraftErrors, QuestionDraft } from './examDraft';
import { newQuestion } from './examDraft';
import { QuestionEditor } from './QuestionEditor';

interface Props {
  questions: readonly QuestionDraft[];
  errors: DraftErrors;
  onChange: (update: (questions: readonly QuestionDraft[]) => QuestionDraft[]) => void;
}

/** The questions of an exam or a question bank, with buttons to add more. */
export function QuestionList({ questions, errors, onChange }: Props) {
  return (
    <>
      {questions.map((question, index) => (
        <QuestionEditor
          key={question.key}
          number={index + 1}
          question={question}
          errors={errors}
          onChange={(changes) => onChange((now) => now.map((one) => (one.key === question.key ? { ...one, ...changes } : one)))}
          onRemove={() => onChange((now) => now.filter(({ key }) => key !== question.key))}
        />
      ))}
      <div className="button-row">
        <button type="button" className="button" onClick={() => onChange((now) => [...now, newQuestion('multiple_choice')])}>
          Add multiple choice question
        </button>
        <button type="button" className="button" onClick={() => onChange((now) => [...now, newQuestion('short_text')])}>
          Add short text question
        </button>
      </div>
    </>
  );
}
