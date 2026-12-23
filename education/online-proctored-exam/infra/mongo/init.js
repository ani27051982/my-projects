// Author: Animesh Kumar Dubey
// Starts the replica set that transactions need, then adds one demo exam. Safe to run again.
// One member is enough here. The failure tests name three in MONGO_MEMBERS and stop one of them.
const members = (process.env.MONGO_MEMBERS || 'mongodb:27017').split(',');
try {
  rs.status();
} catch (error) {
  rs.initiate({ _id: 'rs0', members: members.map((host, index) => ({ _id: index, host })) });
}
while (!db.hello().primary) sleep(200);
const main = connect(`mongodb://${members.join(',')}/?replicaSet=rs0`); // any member can be the main one

const now = new Date();
main.getSiblingDB('exam_platform').exams.updateOne(
  { _id: 'demo-exam' },
  {
    $setOnInsert: {
      tenant_id: 'demo-tenant',
      title: 'Foundations of secure systems',
      description: 'A short practice exam with multiple choice and written questions.',
      duration_minutes: 30,
      max_attempts: 3,
      proctored: true,
      questions: [
        {
          question_id: 'q-1',
          prompt: 'Which control stops a delayed autosave from overwriting a newer answer?',
          type: 'multiple_choice',
          options: ['A sequence number that must go up', 'A longer session timeout', 'A second database', 'A stronger password'],
          points: 2,
          correct_option: 'A sequence number that must go up',
        },
        {
          question_id: 'q-2',
          prompt: 'Why is an event written to the database in the same transaction as the change it describes?',
          type: 'short_text',
          options: [],
          points: 5,
        },
        {
          question_id: 'q-3',
          prompt: 'Who decides whether an exam rule was broken in this system?',
          type: 'multiple_choice',
          options: ['The risk model', 'A human reviewer', 'The browser'],
          points: 1,
          correct_option: 'A human reviewer',
        },
      ],
      status: 'PUBLISHED',
      version: 1,
      created_at: now,
      published_at: now,
    },
  },
  { upsert: true },
);
print('demo exam ready');
