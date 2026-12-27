// Author: Animesh Kumar Dubey
// The shapes in docs/api-contracts.md, as the exam API's controllers send them. Field names stay in snake_case.
export type Role = 'student' | 'instructor' | 'reviewer' | 'admin';

export type QuestionType = 'multiple_choice' | 'short_text';

export interface Question {
  id: string;
  prompt: string;
  type: QuestionType;
  options: string[];
  points: number;
  /** Only staff receive this, and only for multiple choice. */
  correct_option?: string;
  /** Set on a published exam's copies of a question bank's questions. */
  bank_id?: string;
}

/** Every student gets this many questions of this bank, chosen at random. */
export interface Draw {
  bank_id: string;
  count: number;
}

export interface QuestionBankSummary {
  bank_id: string;
  name: string;
  description: string | null;
  question_count: number;
  /** null when the questions are worth different points. Such a bank can't be drawn from. */
  points: number | null;
  version: number;
  updated_at: string;
}

export interface QuestionBank extends Omit<QuestionBankSummary, 'question_count' | 'points'> {
  questions: Question[];
}

export interface NewQuestionBank {
  name: string;
  description: string;
  questions: Question[];
}

export interface ExamSummary {
  exam_id: string;
  title: string;
  description: string | null;
  duration_minutes: number;
  max_attempts: number;
  proctored: boolean;
  /** How many questions every student gets. */
  question_count: number;
  /** The first and the last moment to start, or null for any time. */
  opens_at: string | null;
  closes_at: string | null;
  status: 'draft' | 'published';
  version: number;
  server_time: string;
}

export interface Exam extends Omit<ExamSummary, 'server_time'> {
  /** Empty for a student, whose own questions come with the attempt. */
  questions: Question[];
  draws: Draw[];
  shuffle_questions: boolean;
  shuffle_options: boolean;
  published_at: string | null;
}

export interface NewExam {
  title: string;
  description: string;
  duration_minutes: number;
  max_attempts: number;
  proctored: boolean;
  questions: Question[];
  draws: Draw[];
  shuffle_questions: boolean;
  shuffle_options: boolean;
  opens_at: string | null;
  closes_at: string | null;
}

export interface Attempt {
  attempt_id: string;
  exam_id: string;
  exam_version: number;
  attempt_number: number;
  student_id: string;
  status: 'in_progress' | 'submitted';
  submit_reason: 'student' | 'time_expired' | null;
  sequence: number;
  answers: Record<string, string>;
  /** This student's paper, in its own order. Empty for attempts from before question banks existed. */
  question_ids: string[];
  /** The questions of the paper. Left out where an answer is saved or the exam is submitted. */
  questions?: Question[];
  created_at: string;
  expires_at: string;
  submitted_at: string | null;
  server_time: string;
}

export interface NewMark {
  question_id: string;
  points: number;
  comment: string;
}

export interface Mark {
  question_id: string;
  points: number;
  marked_by: 'auto' | 'instructor';
  comment: string | null;
}

export interface AttemptForMarking extends Attempt {
  /** Empty until the attempt is submitted. */
  marks: Mark[];
}

export interface ResultQuestion {
  question_id: string;
  points: number | null;
  max_points: number;
  marked_by: 'auto' | 'instructor' | null;
  comment: string | null;
}

export interface Result {
  attempt_id: string;
  status: 'in_progress' | 'awaiting_marking' | 'final';
  score: number | null;
  max_score: number;
  questions: ResultQuestion[];
}

export type OptionalSignal = 'camera' | 'microphone' | 'keystrokes';
export type Signal = 'browser' | OptionalSignal;

export interface Accommodation {
  student_id: string;
  extra_time_percent: number;
  disabled_signals: OptionalSignal[];
}

export interface ProctoringNotice {
  version: string;
  retention_days: number;
  sections: { title: string; text: string }[];
}

export type ConsentChoices = Record<OptionalSignal, boolean>;

export interface ProctorSession extends ConsentChoices {
  attempt_id: string;
  notice_version: string;
  withdrawn: boolean;
  active_signals: Signal[];
  windows_received: number;
  consented_at: string;
}

export interface WindowMeasures {
  focus_loss_count: number;
  focus_away_seconds: number;
  fullscreen_exit_count: number;
  paste_count: number;
  network_drop_count: number;
  camera_seconds: number;
  face_missing_seconds: number;
  multiple_faces_seconds: number;
  gaze_away_seconds: number;
  low_light_seconds: number;
  microphone_seconds: number;
  voice_seconds: number;
  typing_seconds: number;
  typing_rhythm_shift: number;
}

export interface MeasuredWindow extends WindowMeasures {
  started_at: string;
  duration_seconds: number;
}

export interface ProctorWindow extends MeasuredWindow {
  sequence: number;
}

export type Outcome = 'no_action' | 'needs_follow_up' | 'confirmed_violation';
export type AppealOutcome = 'upheld' | 'overturned';
export type CaseStatus = 'open' | 'decided' | 'appealed' | 'closed';

/** What the student sees of an appeal: not who decides it. */
export interface StudentAppeal {
  statement: string;
  created_at: string;
  outcome: AppealOutcome | null;
  reason: string | null;
  decided_at: string | null;
}

export interface Appeal extends StudentAppeal {
  reviewer_id: string | null;
}

export interface ReviewCase {
  case_id: string;
  attempt_id: string;
  source: 'risk_model' | 'manual';
  status: CaseStatus;
  score: number | null;
  reviewer_id: string | null;
  outcome: Outcome | null;
  reason: string | null;
  created_at: string;
  decided_at: string | null;
  appeal: Appeal | null;
}

export interface RiskReason {
  feature: string;
  label: string;
  value: number;
  contribution: number;
}

export interface RiskSignal {
  signal_id: string;
  attempt_id: string;
  model_version: string;
  model_kind: 'additive' | 'rules';
  score: number;
  threshold: number;
  requires_human_review: boolean;
  reasons: RiskReason[];
  data_quality: { code: string; message: string }[];
  observed_seconds: number;
}

export interface ReviewCaseDetail extends ReviewCase {
  /** A case can't be decided while its attempt is in progress. */
  attempt_status: Attempt['status'];
  risk: RiskSignal | null;
  session: ProctorSession | null;
  timeline: ProctorWindow[];
}

export interface StudentReview {
  status: CaseStatus;
  outcome: Outcome | null;
  reason: string | null;
  decided_at: string | null;
  appeal: StudentAppeal | null;
}

export interface PolicyPassage {
  document_id: string;
  title: string;
  section: string;
  excerpt: string;
  score: number;
}
