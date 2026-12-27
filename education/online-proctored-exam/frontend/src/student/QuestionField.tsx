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
  /** Versions of the answer that were typed here while another one was saved somewhere else. */
  others?: readonly string[];
  onChange: (questionId: string, answer: string) => void;
  onUse: (questionId: string, text: string) => void;
  onDiscard: (questionId: string, text: string) => void;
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
      {props.others?.map((text) => <OtherVersion key={text} {...props} text={text} />)}
    </section>
  );
});

function OtherVersion({ question, text, disabled, onUse, onDiscard }: Props & { text: string }) {
  return (
    <div className="message message-warning stack">
      <p>
        This question was also answered on another computer or in another tab. Only the answer above counts. This other
        version is kept here until you choose:
      </p>
      <blockquote className="answer-text">{text || 'No answer'}</blockquote>
      <div className="button-row">
        <button type="button" className="button" disabled={disabled} onClick={() => onUse(question.id, text)}>
          Use this version
        </button>
        <button type="button" className="button" disabled={disabled} onClick={() => onDiscard(question.id, text)}>
          Drop this version
        </button>
      </div>
    </div>
  );
}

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
