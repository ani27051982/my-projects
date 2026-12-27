// Author: Animesh Kumar Dubey
import { orNull, type Http } from './http';
import type {
  Accommodation, AppealOutcome, Attempt, AttemptForMarking, CaseStatus, ConsentChoices, Exam, ExamSummary,
  NewExam, NewMark, NewQuestionBank, Outcome, PolicyPassage, ProctoringNotice, ProctorSession, ProctorWindow, QuestionBank, QuestionBankSummary, Result, ReviewCase,
  ReviewCaseDetail, Signal, StudentReview,
} from './types';

const id = encodeURIComponent;
export const ATTEMPTS_PER_PAGE = 500;

/** One function per route of the exam API. */
export function createExamApi(http: Http) {
  return {
    listExams: () => http<ExamSummary[]>('/v1/exams'),
    getExam: (examId: string) => http<Exam>(`/v1/exams/${id(examId)}`),
    createExam: (exam: NewExam) => http<Exam>('/v1/exams', { method: 'POST', body: exam }),
    publishExam: (examId: string) => http<Exam>(`/v1/exams/${id(examId)}/publish`, { method: 'POST' }),
    /** One page of up to ATTEMPTS_PER_PAGE, newest first. `after` is the last attempt of the page before. */
    listAttempts: (examId: string, after?: string) =>
      http<AttemptForMarking[]>(`/v1/exams/${id(examId)}/attempts${after ? `?after=${id(after)}` : ''}`),
    saveMark: (attemptId: string, mark: NewMark) =>
      http<Result>(`/v1/attempts/${id(attemptId)}/marks`, { method: 'PUT', body: mark }),
    listAccommodations: (examId: string) => http<Accommodation[]>(`/v1/exams/${id(examId)}/accommodations`),
    saveAccommodation: (examId: string, { student_id, ...settings }: Accommodation) =>
      http<Accommodation>(`/v1/exams/${id(examId)}/accommodations/${id(student_id)}`, { method: 'PUT', body: settings }),

    listBanks: () => http<QuestionBankSummary[]>('/v1/question-banks'),
    getBank: (bankId: string) => http<QuestionBank>(`/v1/question-banks/${id(bankId)}`),
    createBank: (bank: NewQuestionBank) => http<QuestionBank>('/v1/question-banks', { method: 'POST', body: bank }),
    /** Refused with 409 when someone else saved the bank after this version was loaded. */
    replaceBank: (bankId: string, version: number, bank: NewQuestionBank) =>
      http<QuestionBank>(`/v1/question-banks/${id(bankId)}`, { method: 'PUT', body: { version, ...bank } }),
    deleteBank: (bankId: string) => http<void>(`/v1/question-banks/${id(bankId)}`, { method: 'DELETE' }),

    startAttempt: (examId: string, idempotencyKey: string) =>
      http<Attempt>(`/v1/exams/${id(examId)}/attempts`, {
        method: 'POST', headers: { 'Idempotency-Key': idempotencyKey },
      }),
    /** Every attempt of the signed-in student in all exams, newest first. */
    listOwnAttempts: () => http<Attempt[]>('/v1/attempts'),
    currentAttempt: (examId: string) => orNull(http<Attempt>(`/v1/exams/${id(examId)}/attempts/current`)),
    getAttempt: (attemptId: string) => http<Attempt>(`/v1/attempts/${id(attemptId)}`),
    saveAnswer: (attemptId: string, questionId: string, answer: string, sequence: number) =>
      http<Attempt>(`/v1/attempts/${id(attemptId)}/answers`, {
        method: 'PUT', body: { question_id: questionId, answer, sequence },
      }),
    submitAttempt: (attemptId: string) => http<Attempt>(`/v1/attempts/${id(attemptId)}/submit`, { method: 'POST' }),
    getResult: (attemptId: string) => http<Result>(`/v1/attempts/${id(attemptId)}/result`),
    getAttemptReview: (attemptId: string) => orNull(http<StudentReview>(`/v1/attempts/${id(attemptId)}/review`)),
    appeal: (attemptId: string, statement: string) =>
      http<StudentReview>(`/v1/attempts/${id(attemptId)}/appeal`, { method: 'POST', body: { statement } }),

    getNotice: () => http<ProctoringNotice>('/v1/proctoring/notice'),
    getProctorSession: (attemptId: string) => orNull(http<ProctorSession>(`/v1/attempts/${id(attemptId)}/proctor`)),
    giveConsent: (attemptId: string, noticeVersion: string, choices: ConsentChoices) =>
      http<ProctorSession>(`/v1/attempts/${id(attemptId)}/proctor/consent`, {
        method: 'PUT', body: { notice_version: noticeVersion, ...choices },
      }),
    withdrawConsent: (attemptId: string) =>
      http<ProctorSession>(`/v1/attempts/${id(attemptId)}/proctor/consent`, { method: 'DELETE' }),
    /** Answers with what may still be measured. */
    sendWindow: (attemptId: string, measured: ProctorWindow) =>
      http<{ active_signals: Signal[] } | undefined>(`/v1/attempts/${id(attemptId)}/proctor/windows`, { method: 'POST', body: measured }),

    listCases: (status?: CaseStatus) => http<ReviewCase[]>(`/v1/reviews${status ? `?status=${status}` : ''}`),
    openCase: (attemptId: string) =>
      http<ReviewCase>('/v1/reviews', { method: 'POST', body: { attempt_id: attemptId } }),
    getCase: (caseId: string) => http<ReviewCaseDetail>(`/v1/reviews/${id(caseId)}`),
    decide: (caseId: string, outcome: Outcome, reason: string) =>
      http<ReviewCase>(`/v1/reviews/${id(caseId)}/decision`, { method: 'PUT', body: { outcome, reason } }),
    decideAppeal: (caseId: string, outcome: AppealOutcome, reason: string) =>
      http<ReviewCase>(`/v1/reviews/${id(caseId)}/appeal-decision`, { method: 'PUT', body: { outcome, reason } }),
    searchPolicies: (query: string) =>
      http<{ passages: PolicyPassage[] }>(`/v1/policies/search?q=${id(query)}`),
  };
}

export type ExamApi = ReturnType<typeof createExamApi>;
