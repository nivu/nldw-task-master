-- 079_task_ai.sql
--
-- Spec 012 (agent-run tasks), slice S3: FR-AGT-AI-01, -02, -04, FR-AGT-ROLL-03,
-- NFR-AGT-04, -06; data-model §9; plan §13.1.
--
-- Claude reads:
--
-- 1. `task_ai_usage` — the tasks budget's record of each model call: job,
--    model, tokens, estimated cost and outcome; no task, person or text.
-- 2. `task_ai_spend()` — the spend since a time, in total and by job, for
--    the service role only.
-- 3. `task_drafts` — one requested draft of an outcome and its criteria,
--    read only by the person who asked; one queued per task and requester.
-- 4. `task_verdicts` — Claude's reading of one submission's evidence.
-- 5. The settings `tasks_ai` (off) and `tasks_ai_budget_usd` ("25.00").
--
-- The three tables are work and log tables: RLS on with no policy, nothing
-- granted to the browser, no audit trigger, written by the service role
-- outside `task_apply()`. No function that writes is replaced.
--
-- Reversible: DROP TABLE task_verdicts; DROP TABLE task_drafts;
-- DROP FUNCTION task_ai_spend(timestamptz); DROP TABLE task_ai_usage;
-- DELETE FROM app_settings WHERE key IN ('tasks_ai', 'tasks_ai_budget_usd').

-- ---------------------------------------------------------------------------
-- 1. task_ai_usage — data-model §9.1 (a log; no audit trigger)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS task_ai_usage (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- `task_goal` is S4's, named now so S4 changes no check.
    job           text NOT NULL CHECK (job IN ('task_draft', 'task_verdict', 'task_goal')),
    model         text NOT NULL CHECK (char_length(model) <= 100),
    input_tokens  integer NOT NULL CHECK (input_tokens >= 0),
    output_tokens integer NOT NULL CHECK (output_tokens >= 0),
    cost_usd      numeric(12,6) NOT NULL CHECK (cost_usd >= 0),
    outcome       text NOT NULL CHECK (outcome IN ('ok', 'invalid_output', 'failed', 'timed_out')),
    at            timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS task_ai_usage_at ON task_ai_usage (at DESC);

ALTER TABLE task_ai_usage ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON task_ai_usage FROM anon, authenticated;

-- ---------------------------------------------------------------------------
-- 2. task_ai_spend — data-model §9.2
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.task_ai_spend(p_from timestamptz)
RETURNS jsonb
LANGUAGE sql
STABLE
SET search_path = public
AS $$
    SELECT jsonb_build_object(
        'total_usd', coalesce(sum(cost_usd), 0)::text,
        'by_job', coalesce((SELECT jsonb_object_agg(job, total::text)
                            FROM (SELECT job, sum(cost_usd) AS total FROM task_ai_usage
                                  WHERE at >= p_from GROUP BY job) j), '{}'::jsonb))
    FROM task_ai_usage WHERE at >= p_from;
$$;

REVOKE ALL ON FUNCTION public.task_ai_spend(timestamptz) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_ai_spend(timestamptz) TO service_role;

-- ---------------------------------------------------------------------------
-- 3. task_drafts — data-model §9.3 (work rows, deleted after 24 hours)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS task_drafts (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id      uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    -- Only this person reads it.
    requested_by uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    status       text NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued', 'done', 'failed', 'skipped')),
    outcome      text CHECK (outcome IS NULL OR char_length(btrim(outcome)) BETWEEN 1 AND 500),
    criteria     text[] NOT NULL DEFAULT '{}' CHECK (task_criteria_ok(criteria)),
    -- A sentence of FR-AGT-AI-06.
    error_public text CHECK (error_public IS NULL OR char_length(error_public) <= 500),
    created_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    CONSTRAINT task_drafts_finished CHECK ((status = 'queued') = (finished_at IS NULL)),
    CONSTRAINT task_drafts_done CHECK (status <> 'done' OR outcome IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS task_drafts_created ON task_drafts (created_at);

-- FR-AGT-AI-01: one draft in flight per task and requester.
CREATE UNIQUE INDEX IF NOT EXISTS task_drafts_one_queued
    ON task_drafts (task_id, requested_by) WHERE status = 'queued';

ALTER TABLE task_drafts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON task_drafts FROM anon, authenticated;

-- ---------------------------------------------------------------------------
-- 4. task_verdicts — data-model §9.4 (kept with their task, 009 P-2)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS task_verdicts (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id         uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    -- The submission read (`tasks.submitted_at` then).
    submitted_at    timestamptz NOT NULL,
    -- The `evidence` comment read.
    evidence_id     uuid REFERENCES task_comments(id) ON DELETE SET NULL,
    -- `tasks.updated_at` as the submit left it.
    task_updated_at timestamptz NOT NULL,
    status          text NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'done', 'failed', 'skipped')),
    -- One result per check, in order: [{"index": 0, "result": "met", "reason": "…"}].
    results         jsonb CHECK (results IS NULL OR (jsonb_typeof(results) = 'array'
                                 AND jsonb_array_length(results) BETWEEN 1 AND 5)),
    model           text CHECK (model IS NULL OR char_length(model) <= 100),
    generated_at    timestamptz,
    error_public    text CHECK (error_public IS NULL OR char_length(error_public) <= 500),
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT task_verdicts_once UNIQUE (task_id, submitted_at),
    CONSTRAINT task_verdicts_done CHECK (
        (status = 'done') = (results IS NOT NULL AND model IS NOT NULL AND generated_at IS NOT NULL)
    )
);

ALTER TABLE task_verdicts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON task_verdicts FROM anon, authenticated;

-- ---------------------------------------------------------------------------
-- 5. Settings — FR-AGT-ROLL-03, FR-AGT-AI-04
-- ---------------------------------------------------------------------------

INSERT INTO app_settings (key, value, description) VALUES
    ('tasks_ai', 'false',
     'Spec 012 S3: Claude drafts task outcomes and reads submitted evidence (true/false).'),
    ('tasks_ai_budget_usd', '"25.00"',
     'Spec 012 S3: monthly US dollar budget for Claude on tasks, separate from every CRM workspace (0-10000).')
ON CONFLICT (key) DO NOTHING;
