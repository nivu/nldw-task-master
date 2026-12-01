-- 077_task_outcomes.sql
--
-- Spec 012 (agent-run tasks), slice S1: FR-AGT-OUT-01, -03, FR-AGT-REV-02,
-- -05, FR-AGT-MSG-01, FR-AGT-ROLL-01; data-model §2, §3; plan §5.1.
--
-- Outcomes and sign-off:
--
-- 1. `task_criteria_ok()`: at most five acceptance criteria, each 1-200
--    characters after trim (as `task_tags_ok`, 047).
-- 2. `tasks.outcome` (one sentence, 1-500 characters), `tasks.criteria`
--    (needs an outcome) and `tasks.submitted_at` (set while the task waits
--    for its requester's sign-off: status `waiting`, with an outcome). A
--    task with a workspace carries no outcome (FR-AGT-OUT-03): CRM tasks
--    keep the CRM's write path. No column references `profiles`, so
--    `crm_audit_row()` (074) is not replaced; `task_apply()` (053) writes
--    any column of `tasks`, so it is not replaced either. Who approved is
--    the actor of the audit row `task.approved`.
-- 3. `task_comments.kind` also takes `evidence` (the note of a submit) and
--    `sent_back` (the note of a send-back).
-- 4. `task_notice_sends.event` also takes `submitted`, `approved` and
--    `sent_back`.
-- 5. `profiles.tasks_level` and `tasks_default_level` run 0-5: level 5
--    switches on outcomes. Nobody's level and no setting's value changes.
--
-- Reversible: ALTER TABLE tasks DROP CONSTRAINT tasks_outcome_no_workspace,
-- DROP CONSTRAINT tasks_submitted, DROP CONSTRAINT tasks_criteria_need_outcome,
-- DROP COLUMN submitted_at, DROP COLUMN criteria, DROP COLUMN outcome;
-- DROP FUNCTION task_criteria_ok(text[]). The three lists of parts 3 to 5 can
-- be narrowed again once no row uses a new value.

-- ---------------------------------------------------------------------------
-- 1. task_criteria_ok — FR-AGT-OUT-01
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.task_criteria_ok(p_criteria text[])
RETURNS boolean
LANGUAGE sql
IMMUTABLE
SET search_path = public, extensions
AS $$
    SELECT coalesce(cardinality(p_criteria), 0) <= 5
       AND NOT EXISTS (
           SELECT 1 FROM unnest(p_criteria) AS c(criterion)
           WHERE criterion IS NULL OR char_length(btrim(criterion)) NOT BETWEEN 1 AND 200
       );
$$;

REVOKE ALL ON FUNCTION public.task_criteria_ok(text[]) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_criteria_ok(text[]) TO service_role;

-- ---------------------------------------------------------------------------
-- 2. tasks.outcome, tasks.criteria, tasks.submitted_at — data-model §2
-- ---------------------------------------------------------------------------

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS outcome text
        CONSTRAINT tasks_outcome
        CHECK (outcome IS NULL OR char_length(btrim(outcome)) BETWEEN 1 AND 500),
    ADD COLUMN IF NOT EXISTS criteria text[] NOT NULL DEFAULT '{}'
        CONSTRAINT tasks_criteria CHECK (task_criteria_ok(criteria)),
    ADD COLUMN IF NOT EXISTS submitted_at timestamptz;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_criteria_need_outcome;
ALTER TABLE tasks ADD CONSTRAINT tasks_criteria_need_outcome
    CHECK (outcome IS NOT NULL OR cardinality(criteria) = 0);

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_submitted;
ALTER TABLE tasks ADD CONSTRAINT tasks_submitted
    CHECK (submitted_at IS NULL OR (status = 'waiting' AND outcome IS NOT NULL));

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_outcome_no_workspace;
ALTER TABLE tasks ADD CONSTRAINT tasks_outcome_no_workspace
    CHECK (outcome IS NULL OR workspace_id IS NULL);

-- ---------------------------------------------------------------------------
-- 3. task_comments.kind — FR-AGT-REV-02, -05
-- ---------------------------------------------------------------------------

ALTER TABLE task_comments DROP CONSTRAINT IF EXISTS task_comments_kind_check;
ALTER TABLE task_comments ADD CONSTRAINT task_comments_kind_check
    CHECK (kind IN ('comment', 'hand_back', 'evidence', 'sent_back'));

-- ---------------------------------------------------------------------------
-- 4. task_notice_sends.event — FR-AGT-MSG-01
-- ---------------------------------------------------------------------------

ALTER TABLE task_notice_sends DROP CONSTRAINT IF EXISTS task_notice_sends_event_check;
ALTER TABLE task_notice_sends ADD CONSTRAINT task_notice_sends_event_check
    CHECK (event IN ('assigned', 'completed', 'handed_back',
                     'submitted', 'approved', 'sent_back'));

-- ---------------------------------------------------------------------------
-- 5. The level range — FR-AGT-ROLL-01
-- ---------------------------------------------------------------------------

ALTER TABLE profiles DROP CONSTRAINT IF EXISTS profiles_tasks_level_check;
ALTER TABLE profiles ADD CONSTRAINT profiles_tasks_level_check
    CHECK (tasks_level BETWEEN 0 AND 5);

UPDATE app_settings
   SET description = 'Phase of 008 tasks switched on for everyone without their own level '
                     '(0 = off, 1–5 cumulative; 5 = outcomes and sign-off, spec 012).'
 WHERE key = 'tasks_default_level';
