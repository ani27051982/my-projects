// Author: Animesh Kumar Dubey
// What MongoDB holds about one exam of the load or failure tests. database.py sets examId before this script.
const attempts = db.attempts.find({ exam_id: examId }).toArray();
const ids = attempts.map((attempt) => attempt._id);
const events = (topic) => db.outbox_events.countDocuments({ topic, aggregate_id: { $in: ids } });
print(JSON.stringify({
  attempts: attempts.length,
  submitted: attempts.filter((attempt) => attempt.status === 'SUBMITTED').length,
  saves: attempts.reduce((sum, attempt) => sum + Number(attempt.sequence), 0),
  save_events: events('exam.answer.saved.v1'),
  submit_events: events('exam.attempt.submitted.v1'),
  wrong_final_answers: attempts.filter((attempt) => attempt.answers['q-2'] !== 'C' || !(attempt.answers['q-3'] || '').startsWith('Written by ')).length,
  writers: new Set(attempts.map((attempt) => attempt.answers['q-3'])).size,
  events_not_sent: db.outbox_events.countDocuments({ status: { $ne: 'PUBLISHED' } }),
}));
