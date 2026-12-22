// Author: Animesh Kumar Dubey
import { useId } from 'react';
import { Field } from '../components/Field';
import type { DraftErrors, QuestionDraft } from './examDraft';

const MOST_OPTIONS = 20;

interface Props {
  number: number;
  question: QuestionDraft;
  errors: DraftErrors;
  onChange: (changes: Partial<QuestionDraft>) => void;
  onRemove: () => void;
}

export function QuestionEditor({ number, question, errors, onChange, onRemove }: Props) {
  const titleId = useId();
  const isChoice = question.type === 'multiple_choice';
  return (
    <section className="card" aria-labelledby={titleId}>
      <div className="card-head">
        <h2 id={titleId}>Question {number}: {isChoice ? 'multiple choice' : 'short text'}</h2>
        <button type="button" className="button button-small" onClick={onRemove}>Remove question {number}</button>
      </div>
      <Field label="Question" error={errors[`${question.key}.prompt`]}>
        {(control) => (
          <textarea {...control} rows={2} maxLength={5_000} value={question.prompt} onChange={(event) => onChange({ prompt: event.target.value })} />
        )}
      </Field>
      {isChoice && <OptionsEditor question={question} error={errors[`${question.key}.options`]} onChange={onChange} />}
      <Field label="Points" error={errors[`${question.key}.points`]}>
        {(control) => (
          <input
            {...control}
            className="input-short"
            inputMode="numeric"
            value={question.points}
            onChange={(event) => onChange({ points: event.target.value })}
          />
        )}
      </Field>
    </section>
  );
}

function OptionsEditor({ question, error, onChange }: Pick<Props, 'question' | 'onChange'> & { error?: string }) {
  const id = useId();
  const { options, correct } = question;

  function remove(position: number) {
    const moved = correct !== null && correct > position ? correct - 1 : correct;
    onChange({ options: options.filter((_, index) => index !== position), correct: correct === position ? null : moved });
  }

  return (
    <fieldset className="option-editor" aria-describedby={error ? `${id}-error` : undefined}>
      <legend>Options. Mark the correct one.</legend>
      {options.map((option, index) => (
        <div key={index} className="option-row">
          <input
            type="radio"
            name={id}
            aria-label={`Option ${index + 1} is correct`}
            checked={correct === index}
            onChange={() => onChange({ correct: index })}
          />
          <input
            aria-label={`Option ${index + 1}`}
            placeholder={`Option ${index + 1}`}
            aria-invalid={error ? true : undefined}
            maxLength={500}
            value={option}
            onChange={(event) => onChange({ options: options.map((text, at) => (at === index ? event.target.value : text)) })}
          />
          {options.length > 2 && (
            <button type="button" className="button button-small" aria-label={`Remove option ${index + 1}`} onClick={() => remove(index)}>
              Remove
            </button>
          )}
        </div>
      ))}
      {error && <p id={`${id}-error`} className="field-error">{error}</p>}
      {options.length < MOST_OPTIONS && (
        <button type="button" className="button button-small" onClick={() => onChange({ options: [...options, ''] })}>Add option</button>
      )}
    </fieldset>
  );
}
