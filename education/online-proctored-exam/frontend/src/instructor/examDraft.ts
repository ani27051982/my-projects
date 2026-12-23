// Author: Animesh Kumar Dubey
import type {
  Exam, NewExam, NewQuestionBank, Question, QuestionBank, QuestionBankSummary, QuestionType,
} from '../api/types';
import { fromLocalInput } from '../lib/format';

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
  opens: string;
  closes: string;
  shuffleQuestions: boolean;
  shuffleOptions: boolean;
  questions: QuestionDraft[];
  draws: DrawDraft[];
}

/** So many questions from a bank for every student. */
export interface DrawDraft {
  key: string;
  bankId: string;
  count: string;
}

export interface BankDraft {
  name: string;
  description: string;
  questions: QuestionDraft[];
}

/** Messages by field name, for example `title` or `<question key>.prompt`. */
export type DraftErrors = Record<string, string>;

export const newQuestion = (type: QuestionType): QuestionDraft =>
  ({ key: crypto.randomUUID(), type, prompt: '', points: '1', options: ['', ''], correct: null });

export const emptyDraft = (): ExamDraft => ({
  title: '', description: '', duration: '30', attempts: '1', proctored: true, opens: '', closes: '',
  shuffleQuestions: false, shuffleOptions: false, questions: [newQuestion('multiple_choice')], draws: [],
});

export const newDraw = (): DrawDraft => ({ key: crypto.randomUUID(), bankId: '', count: '5' });

export const emptyBank = (): BankDraft => ({ name: '', description: '', questions: [newQuestion('multiple_choice')] });

export const bankDraftFrom = (bank: QuestionBank): BankDraft => ({
  name: bank.name, description: bank.description ?? '', questions: bank.questions.map(questionDraftFrom),
});

export const draftFrom = (exam: Exam): ExamDraft => ({
  title: `${exam.title} (copy)`,
  description: exam.description ?? '',
  duration: String(exam.duration_minutes),
  attempts: String(exam.max_attempts),
  proctored: exam.proctored,
  // The dates of the last exam are never right for the next one.
  opens: '',
  closes: '',
  shuffleQuestions: exam.shuffle_questions,
  shuffleOptions: exam.shuffle_options,
  questions: exam.questions.filter(({ bank_id }) => !bank_id).map(questionDraftFrom),
  draws: exam.draws.map(({ bank_id, count }) => ({ key: crypto.randomUUID(), bankId: bank_id, count: String(count) })),
});

function questionDraftFrom(question: Question): QuestionDraft {
  const correct = question.options.indexOf(question.correct_option ?? '');
  return {
    key: crypto.randomUUID(),
    type: question.type,
    prompt: question.prompt,
    points: String(question.points),
    options: question.options.length ? [...question.options] : ['', ''],
    correct: correct >= 0 ? correct : null,
  };
}

const isWhole = (text: string, from: number, to: number) => /^\d+$/.test(text.trim()) && +text >= from && +text <= to;

/** The banks are needed to know how many questions there are to draw from. */
export function checkDraft(draft: ExamDraft, banks: readonly QuestionBankSummary[]): DraftErrors {
  const errors: DraftErrors = {};
  if (!draft.title.trim()) errors.title = 'Give the exam a title.';
  if (!isWhole(draft.duration, 1, 600)) errors.duration = 'Use a whole number from 1 to 600.';
  if (!isWhole(draft.attempts, 1, 10)) errors.attempts = 'Use a whole number from 1 to 10.';
  if (draft.opens && draft.closes && draft.closes <= draft.opens) errors.closes = 'Choose a time after the first one.';
  if (draft.questions.length + draft.draws.length === 0) errors.questions = 'Add at least one question or question bank.';
  for (const { key, bankId, count } of draft.draws) {
    const bank = banks.find(({ bank_id }) => bank_id === bankId);
    if (!bank) errors[`${key}.bank`] = 'Choose a question bank.';
    else if (draft.draws.some((other) => other.key !== key && other.bankId === bankId)) errors[`${key}.bank`] = 'Each bank can be used once.';
    else if (bank.points === null) errors[`${key}.bank`] = 'All questions of a bank must be worth the same points.';
    if (!isWhole(count, 1, bank?.question_count ?? 200)) {
      errors[`${key}.count`] = `Use a whole number from 1 to ${bank?.question_count ?? 200}.`;
    }
  }
  return { ...errors, ...checkQuestions(draft.questions) };
}

export function checkBank(bank: BankDraft): DraftErrors {
  const errors: DraftErrors = {};
  if (!bank.name.trim()) errors.name = 'Give the bank a name.';
  if (bank.questions.length === 0) errors.questions = 'Add at least one question.';
  return { ...errors, ...checkQuestions(bank.questions) };
}

function checkQuestions(questions: readonly QuestionDraft[]): DraftErrors {
  const errors: DraftErrors = {};
  for (const question of questions) {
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
  draws: draft.draws.map(({ bankId, count }) => ({ bank_id: bankId, count: Number(count) })),
  shuffle_questions: draft.shuffleQuestions,
  shuffle_options: draft.shuffleOptions,
  opens_at: fromLocalInput(draft.opens),
  closes_at: fromLocalInput(draft.closes),
});

export const toNewBank = (bank: BankDraft): NewQuestionBank => ({
  name: bank.name.trim(), description: bank.description.trim(), questions: bank.questions.map(toQuestion),
});

function toQuestion({ type, prompt, points, options, correct }: QuestionDraft, index: number): Question {
  const base = { id: `q-${index + 1}`, prompt: prompt.trim(), type, points: Number(points) };
  if (type === 'short_text') return { ...base, options: [] };
  const texts = options.map((option) => option.trim());
  return { ...base, options: texts, correct_option: texts[correct as number] };
}
