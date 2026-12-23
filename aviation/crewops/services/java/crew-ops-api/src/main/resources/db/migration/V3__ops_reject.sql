-- Author: Animesh Kumar Dubey
-- A controller may reject every plan of a scenario: the decision then has no option and carries the
-- reason. Outcomes: APPLIED | REJECTED_GUARD | REJECTED_VERSION | REJECTED.
ALTER TABLE ops.decision ALTER COLUMN option_id DROP NOT NULL;
ALTER TABLE ops.decision ADD COLUMN reason TEXT;
ALTER TABLE ops.decision ADD CONSTRAINT decision_option_or_reason
  CHECK ((outcome = 'REJECTED' AND option_id IS NULL AND reason IS NOT NULL)
      OR (outcome <> 'REJECTED' AND option_id IS NOT NULL));
CREATE INDEX decision_scenario ON ops.decision (scenario_id);
