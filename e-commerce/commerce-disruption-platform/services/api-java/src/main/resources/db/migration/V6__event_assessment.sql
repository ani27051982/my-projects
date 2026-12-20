-- Author: Animesh Kumar Dubey
-- Best-effort ML assessment of each operational event: zero-shot triage and stream anomaly score.
-- Every column is nullable because intake never waits on the agent service.
ALTER TABLE case_event ADD COLUMN triage_urgency VARCHAR(20);
ALTER TABLE case_event ADD COLUMN triage_category VARCHAR(40);
ALTER TABLE case_event ADD COLUMN triage_category_matches BOOLEAN;
ALTER TABLE case_event ADD COLUMN anomaly_score DOUBLE PRECISION;
ALTER TABLE case_event ADD COLUMN anomalous BOOLEAN;
ALTER TABLE case_event ADD COLUMN assessed_by VARCHAR(200);
