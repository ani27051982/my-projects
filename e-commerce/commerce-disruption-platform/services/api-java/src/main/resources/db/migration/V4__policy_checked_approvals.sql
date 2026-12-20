-- Author: Animesh Kumar Dubey
-- Approvals record the recovery action, its cost and the policy version that checked it.
ALTER TABLE approval_decision ADD COLUMN action_type VARCHAR(32);
ALTER TABLE approval_decision ADD COLUMN estimated_cost NUMERIC(14, 2);
ALTER TABLE approval_decision ADD COLUMN policy_version VARCHAR(40);
