// Author: Animesh Kumar Dubey
import { memo } from 'react';
import type { Question } from '../api/types';
import { plural } from '../lib/format';

export const questionAnchor = (number: number) => `question-${number}`;

interface Props {
  number: number;
  question: Question;
  value: string;
  error?: string;
  disabled: boolean;
  onChange: (questionId: string, answer: string) => void;
}

export const QuestionField = memo(function QuestionField(props: Props) {
  const { number, question, error } = props;
  const anchor = questionAnchor(number);
  return (
    <section className="card question" aria-labelledby={anchor}>
      <h2 id={anchor} tabIndex={-1}>
        <span className="question-number">Question {number}</span>
        <span className="question-points">{plural(question.points, 'point')}</span>
        <span className="question-prompt">{question.prompt}</span>
      </h2>
      {question.type === 'multiple_choice'
        ? <Options {...props} anchor={anchor} />
        : <ShortText {...props} anchor={anchor} />}
      {error && <p id={`${anchor}-error`} className="field-error">Not saved: {error}</p>}
    </section>
  );
});

type FieldProps = Props & { anchor: string };

function Options({ question, value, error, disabled, onChange, anchor }: FieldProps) {
  return (
    <div
      role="radiogroup"
      className="options"
      aria-labelledby={anchor}
      aria-describedby={error ? `${anchor}-error` : undefined}
    >
      {question.options.map((option) => (
        <label key={option} className="option">
          <input
            type="radio"
            name={anchor}
            value={option}
            checked={value === option}
            disabled={disabled}
            onChange={() => onChange(question.id, option)}
          />
          <span>{option}</span>
        </label>
      ))}
    </div>
  );
}

function ShortText({ question, value, error, disabled, onChange, anchor }: FieldProps) {
  return (
    <div className="field">
      <label htmlFor={`${anchor}-answer`}>Your answer</label>
      <textarea
        id={`${anchor}-answer`}
        rows={6}
        maxLength={10_000}
        value={value}
        readOnly={disabled}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${anchor}-error` : anchor}
        onChange={(event) => onChange(question.id, event.target.value)}
      />
    </div>
  );
}
