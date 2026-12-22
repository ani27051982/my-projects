// Author: Animesh Kumar Dubey
// Looks in MongoDB whether the last run of exam_day.js lost anything. Compare "saves" with k6's answers_saved.
// docker compose exec -T mongodb mongosh --quiet "mongodb://localhost/exam_platform?directConnection=true" /dev/stdin < load/check_saves.js
const exam = db.exams.find({ tenant_id: 'load-test' }).sort({ created_at: -1 }).limit(1).next();
const attempts = db.attempts.find({ exam_id: exam._id }).toArray();
const ids = attempts.map((attempt) => attempt._id);
print(JSON.stringify({
  exam_id: exam._id,
  attempts: attempts.length,
  submitted: attempts.filter((attempt) => attempt.status === 'SUBMITTED').length,
  saves: attempts.reduce((sum, attempt) => sum + Number(attempt.sequence), 0),
  save_events: db.outbox_events.countDocuments({ topic: 'exam.answer.saved.v1', aggregate_id: { $in: ids } }),
  wrong_final_answers: attempts.filter((attempt) => attempt.answers['q-3'] !== `Written by ${attempt.student_id}`).length,
  risk_signals: db.risk_signals.countDocuments({ attempt_id: { $in: ids } }),
  events_not_sent: db.outbox_events.countDocuments({ status: { $ne: 'PUBLISHED' } }),
}, null, 2));
