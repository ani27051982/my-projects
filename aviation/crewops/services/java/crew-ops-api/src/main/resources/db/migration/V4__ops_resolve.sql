-- Author: Animesh Kumar Dubey
-- Asking the solver again replaces the plans of a scenario. Plans that a decision refers to stay in the table
-- as superseded: they are no longer shown and can no longer be approved.
-- New scenario statuses: APPLYING (an approved plan is on its way to roster-service) and EXPIRED (the solver did
-- not answer in time). New decision outcome: INVALID_PLAN (422, the plan no longer fits the roster). New
-- change-request status: FAILED (MLflow refused an approved promotion).
ALTER TABLE ops.recovery_option ADD COLUMN superseded BOOLEAN NOT NULL DEFAULT FALSE;
