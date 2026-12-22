// Author: Animesh Kumar Dubey
import type { Exam, NewExam, Question, QuestionType } from '../api/types';

/** The form's own shape: numbers stay text while they are typed, and the correct option is a position. */
export interface QuestionDraft {
  key: string;
  type: QuestionType;
  prompt: string;
  points: string;
  options: string[];
  correct: number | null;
}

export interface ExamDraft {
  title: string;
  description: string;
  duration: string;
  attempts: string;
  proctored: boolean;
  questions: QuestionDraft[];
}

/** Messages by field name, for example `title` or `<question key>.prompt`. */
export type DraftErrors = Record<string, string>;

export const newQuestion = (type: QuestionType): QuestionDraft =>
  ({ key: crypto.randomUUID(), type, prompt: '', points: '1', options: ['', ''], correct: null });

export const emptyDraft = (): ExamDraft => ({
  title: '', description: '', duration: '30', attempts: '1', proctored: true, questions: [newQuestion('multiple_choice')],
});

export const draftFrom = (exam: Exam): ExamDraft => ({
  title: `${exam.title} (copy)`,
  description: exam.description ?? '',
  duration: String(exam.duration_minutes),
  attempts: String(exam.max_attempts),
  proctored: exam.proctored,
  questions: exam.questions.map((question) => {
    const correct = question.options.indexOf(question.correct_option ?? '');
    return {
      key: crypto.randomUUID(),
      type: question.type,
      prompt: question.prompt,
      points: String(question.points),
      options: question.options.length ? [...question.options] : ['', ''],
      correct: correct >= 0 ? correct : null,
    };
  }),
});

const isWhole = (text: string, from: number, to: number) => /^\d+$/.test(text.trim()) && +text >= from && +text <= to;

export function checkDraft(draft: ExamDraft): DraftErrors {
  const errors: DraftErrors = {};
  if (!draft.title.trim()) errors.title = 'Give the exam a title.';
  if (!isWhole(draft.duration, 1, 600)) errors.duration = 'Use a whole number from 1 to 600.';
  if (!isWhole(draft.attempts, 1, 10)) errors.attempts = 'Use a whole number from 1 to 10.';
  if (draft.questions.length === 0) errors.questions = 'Add at least one question.';
  for (const question of draft.questions) {
    if (!question.prompt.trim()) errors[`${question.key}.prompt`] = 'Write the question.';
    if (!isWhole(question.points, 1, 1000)) errors[`${question.key}.points`] = 'Use a whole number from 1.';
    const problem = question.type === 'multiple_choice' && optionProblem(question);
    if (problem) errors[`${question.key}.options`] = problem;
  }
  return errors;
}

function optionProblem({ options, correct }: QuestionDraft): string | null {
  const texts = options.map((option) => option.trim());
  if (texts.length < 2 || texts.some((text) => !text)) return 'Fill in at least two options and leave none empty.';
  if (new Set(texts).size < texts.length) return 'Two options are the same.';
  return correct === null ? 'Choose the correct option.' : null;
}

export const toNewExam = (draft: ExamDraft): NewExam => ({
  title: draft.title.trim(),
  description: draft.description.trim(),
  duration_minutes: Number(draft.duration),
  max_attempts: Number(draft.attempts),
  proctored: draft.proctored,
  questions: draft.questions.map(toQuestion),
});

function toQuestion({ type, prompt, points, options, correct }: QuestionDraft, index: number): Question {
  const base = { id: `q-${index + 1}`, prompt: prompt.trim(), type, points: Number(points) };
  if (type === 'short_text') return { ...base, options: [] };
  const texts = options.map((option) => option.trim());
  return { ...base, options: texts, correct_option: texts[correct ?? 0] };
}
