// Author: Animesh Kumar Dubey
// Invented sample content for browser tests.

const ANY_TIME = { opens_at: null, closes_at: null, draws: [], shuffle_questions: false, shuffle_options: false };

export const seedBanks = () => [
  {
    bank_id: 'bank-networks', name: 'Computer networks', description: 'Short questions, two points each.', version: 3, updated_at: '2026-12-18T09:00:00Z',
    questions: ['Which layer finds the way between networks?', 'Which layer keeps the bytes in order?', 'Which layer sends bits over a cable?']
      .map((prompt, index) => ({
        id: `q-${index + 1}`, prompt, type: 'multiple_choice', options: ['Physical', 'Network', 'Transport'], points: 2,
        correct_option: ['Network', 'Transport', 'Physical'][index],
      })),
  },
];

export const seedExams = () => [
  {
    exam_id: 'exam-secure', title: 'Foundations of secure systems', description: 'Four questions on safe saving and access.',
    duration_minutes: 45, max_attempts: 1, proctored: true, status: 'published', version: 1, ...ANY_TIME,
    questions: [
      { id: 'q-1', prompt: 'Which control stops a delayed autosave from replacing newer text?', type: 'multiple_choice', options: ['A longer timeout', 'An ordered sequence number', 'A bigger text field', 'A second server'], points: 2, correct_option: 'An ordered sequence number' },
      { id: 'q-2', prompt: 'Explain in two or three sentences why a server should keep the exam time, not the browser.', type: 'short_text', options: [], points: 4, correct_option: null },
      { id: 'q-3', prompt: 'What does a unique idempotency key protect against?', type: 'multiple_choice', options: ['Doing the same thing twice', 'A weak password', 'A slow network'], points: 2, correct_option: 'Doing the same thing twice' },
      { id: 'q-4', prompt: 'Name one risk of an automatic score that nobody checks.', type: 'short_text', options: [], points: 3, correct_option: null },
    ],
  },
  {
    exam_id: 'exam-practice', title: 'Practice: getting to know the exam page', description: '', duration_minutes: 10,
    max_attempts: 5, proctored: false, status: 'published', version: 1, ...ANY_TIME,
    questions: [
      { id: 'q-1', prompt: 'Pick the answer you like.', type: 'multiple_choice', options: ['This one', 'That one'], points: 1, correct_option: 'This one' },
      { id: 'q-2', prompt: 'Write anything.', type: 'short_text', options: [], points: 1, correct_option: null },
    ],
  },
  {
    exam_id: 'exam-draft', title: 'Data structures, term 2', description: 'Draft', duration_minutes: 60, max_attempts: 2,
    proctored: true, status: 'draft', version: 1, ...ANY_TIME,
    questions: [{ id: 'q-1', prompt: 'What is a heap?', type: 'short_text', options: [], points: 5, correct_option: null }],
  },
];

export const notice = {
  version: '2026-12', retention_days: 30,
  sections: [
    { title: 'What happens', text: 'While you write, this page can note a few numbers that may point a person to parts of the exam worth a look.' },
    { title: 'What never happens', text: 'No picture, sound, key or text leaves your device. No computer decides about you.' },
    { title: 'Who sees it', text: 'A trained reviewer at your school. You can appeal every decision.' },
  ],
};

export const passages = [
  { document_id: 'policy-conduct', title: 'Exam conduct', section: 'Other people in the room', excerpt: 'A second person passing through the picture is not a breach. Ask the student before drawing a conclusion.', score: 0.82 },
  { document_id: 'policy-evidence', title: 'Evidence standard for reviewers', section: 'Scores', excerpt: 'A score alone never supports a decision. Name the evidence you relied on.', score: 0.64 },
];

function timeline(count) {
  const start = Date.parse('2026-12-20T09:00:00Z');
  return Array.from({ length: count }, (_, index) => {
    const away = index > 30 && index < 38;
    const second = index >= 70 && index < 76;
    const dark = index > 95;
    const micOn = index >= 6;
    return {
      sequence: index + 1, started_at: new Date(start + index * 15_000).toISOString(), duration_seconds: 15,
      focus_loss_count: away ? 1 : 0, focus_away_seconds: away ? 4 + (index % 5) * 2 : 0, fullscreen_exit_count: 0,
      paste_count: index === 38 ? 2 : 0, network_drop_count: index === 50 ? 1 : 0,
      camera_seconds: 15, face_missing_seconds: dark ? 5 : 0, multiple_faces_seconds: second ? 9 : 0,
      gaze_away_seconds: index % 11 === 0 ? 3 : 0, low_light_seconds: dark ? 14 : 0,
      microphone_seconds: micOn ? 15 : 0, voice_seconds: second ? 11 : 0, typing_seconds: 0, typing_rhythm_shift: 0,
    };
  });
}

const base = { reviewer_id: null, outcome: null, reason: null, decided_at: null, appeal: null };
const session = (active_signals, choices) => ({ notice_version: '2026-12', withdrawn: false, active_signals, ...choices });

export const seedReviews = () => [
  {
    ...base, case_id: 'case-1', attempt_id: 'att-1001', source: 'risk_model', status: 'open', score: 0.81, created_at: '2026-12-20T09:31:00Z',
    risk: {
      signal_id: 'sig-1', attempt_id: 'att-1001', model_version: 'nam-1', model_kind: 'additive', score: 0.81, threshold: 0.62, requires_human_review: true,
      reasons: [
        { feature: 'multiple_faces_share', label: 'More than one face was in view', value: 0.03, contribution: 1.42 },
        { feature: 'focus_away_share', label: 'The exam page was left for a while', value: 0.04, contribution: 0.77 },
        { feature: 'voice_share', label: 'A voice could be heard', value: 0.04, contribution: 0.31 },
      ],
      data_quality: [{ code: 'low_light', message: 'The light was poor for 6 minutes, so camera readings there count for less.' }, { code: 'signals_off', message: 'Typing rhythm was switched off.' }],
      observed_seconds: 1800,
    },
    session: session(['browser', 'camera', 'microphone'], { camera: true, microphone: true, keystrokes: false }), timeline: timeline(120),
  },
  {
    ...base, case_id: 'case-2', attempt_id: 'att-1002', source: 'risk_model', status: 'open', score: 0.66, created_at: '2026-12-20T10:05:00Z',
    risk: {
      signal_id: 'sig-2', attempt_id: 'att-1002', model_version: 'nam-1', model_kind: 'additive', score: 0.66, threshold: 0.62, requires_human_review: true,
      reasons: [{ feature: 'paste_per_min', label: 'Text was pasted into answers', value: 0.4, contribution: 1.1 }], data_quality: [], observed_seconds: 900,
    },
    session: session(['browser'], { camera: false, microphone: false, keystrokes: false }), timeline: timeline(20),
  },
  {
    ...base, case_id: 'case-3', attempt_id: 'att-1003', source: 'manual', status: 'appealed', score: null, created_at: '2026-12-18T10:05:00Z',
    reviewer_id: 'reviewer-1', outcome: 'needs_follow_up', reason: 'The invigilator noted a phone on the desk.', decided_at: '2026-12-19T08:00:00Z',
    appeal: { statement: 'The phone belonged to my brother, who collected it before I started writing.', created_at: '2026-12-19T12:00:00Z', reviewer_id: null, outcome: null, reason: null, decided_at: null },
    risk: null, session: null, timeline: [],
  },
];
