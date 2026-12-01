-- 078_task_agent_followups.sql
--
-- Spec 012 (agent-run tasks), slice S2: FR-AGT-FOL-01, -04, -07, -10,
-- FR-AGT-ROLL-03, FR-AGT-CHG-11, NFR-AGT-04, -06; data-model §8; plan §12.1.
--
-- The agent follows up:
--
-- 1. `tasks.follow` ("Agent follows up"), on by default. Written by the
--    requester through `task_apply()` (053), which writes any column of
--    `tasks`, and audited with the task by `crm_audit_row()` (074); neither
--    is replaced.
-- 2. `task_comments.kind` also takes `checkin` (a check-in's answer).
-- 3. `audit_log.channel` also takes `slack` (an answer from Slack).
-- 4. `task_agent_sends` (one agent message per person per local day) and
--    `task_followups` (one check-in on one task): log tables, RLS on with no
--    policy, nothing granted to the browser, no audit trigger. Neither
--    references a table `crm_audit_row()` audits on cascade.
-- 5. Index `tasks_followed` for the hourly job; index `task_followups_task`.
-- 6. `task_agent_claim()`, `task_followup_answer()`,
--    `task_followup_unanswer()`, for the service role only.
-- 7. The setting `tasks_agent_followups`, off.
--
-- Reversible: DROP FUNCTION task_followup_unanswer(uuid);
-- DROP FUNCTION task_followup_answer(uuid, uuid, text, text, date);
-- DROP FUNCTION task_agent_claim(uuid, date, jsonb, jsonb);
-- DROP TABLE task_followups; DROP TABLE task_agent_sends;
-- DROP INDEX tasks_followed; ALTER TABLE tasks DROP COLUMN follow;
-- DELETE FROM app_settings WHERE key = 'tasks_agent_followups'. The comment
-- kind `checkin` and the channel `slack` can be narrowed again once no
-- comment has that kind and no audit row that channel.

-- ---------------------------------------------------------------------------
-- 1. tasks.follow — FR-AGT-FOL-10
-- ---------------------------------------------------------------------------

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS follow boolean NOT NULL DEFAULT true;

-- ---------------------------------------------------------------------------
-- 2. task_comments.kind — FR-AGT-FOL-03
-- ---------------------------------------------------------------------------

ALTER TABLE task_comments DROP CONSTRAINT IF EXISTS task_comments_kind_check;
ALTER TABLE task_comments ADD CONSTRAINT task_comments_kind_check
    CHECK (kind IN ('comment', 'hand_back', 'evidence', 'sent_back', 'checkin'));

-- ---------------------------------------------------------------------------
-- 3. audit_log.channel — FR-AGT-CHG-11
-- ---------------------------------------------------------------------------

ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_channel_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_channel_check
    CHECK (channel IS NULL OR channel IN ('web', 'mcp', 'slack'));

-- ---------------------------------------------------------------------------
-- 4. task_agent_sends, task_followups — data-model §8.3, §8.4 (logs; no audit trigger)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS task_agent_sends (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    person_id     uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    -- The recipient's date in `profiles.timezone` when claimed.
    local_date    date NOT NULL,
    claimed_at    timestamptz NOT NULL DEFAULT now(),
    sent_at       timestamptz,
    channel       text CHECK (channel IS NULL OR channel IN ('slack', 'email')),
    slack_user_id text CHECK (slack_user_id IS NULL OR char_length(slack_user_id) <= 32),
    CONSTRAINT task_agent_sends_once UNIQUE (person_id, local_date),
    CONSTRAINT task_agent_sends_sent CHECK ((sent_at IS NULL) = (channel IS NULL)),
    CONSTRAINT task_agent_sends_slack CHECK (slack_user_id IS NULL OR channel = 'slack')
);

ALTER TABLE task_agent_sends ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON task_agent_sends FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS task_followups (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id       uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    -- The assignee asked.
    person_id     uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    -- The message that carried it: a released claim takes its check-ins with it.
    send_id       uuid NOT NULL REFERENCES task_agent_sends(id) ON DELETE CASCADE,
    rule          text NOT NULL CHECK (rule IN ('overdue', 'due_soon', 'untouched')),
    asked_at      timestamptz NOT NULL DEFAULT now(),
    asked_on      date NOT NULL,
    answer        text CHECK (answer IS NULL OR answer IN ('on_track', 'blocked', 'more_time')),
    answer_note   text CHECK (answer_note IS NULL OR char_length(btrim(answer_note)) BETWEEN 1 AND 500),
    answer_due_on date,
    answered_at   timestamptz,
    comment_id    uuid REFERENCES task_comments(id) ON DELETE SET NULL,
    -- The requester's message that reported this check-in.
    told_send_id  uuid REFERENCES task_agent_sends(id) ON DELETE SET NULL,
    CONSTRAINT task_followups_answered CHECK ((answer IS NULL) = (answered_at IS NULL)),
    CONSTRAINT task_followups_blocked_note CHECK (answer IS DISTINCT FROM 'blocked' OR answer_note IS NOT NULL),
    CONSTRAINT task_followups_more_time CHECK ((answer IS NOT DISTINCT FROM 'more_time') = (answer_due_on IS NOT NULL)),
    CONSTRAINT task_followups_once UNIQUE (task_id, send_id)
);

ALTER TABLE task_followups ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON task_followups FROM anon, authenticated;

-- ---------------------------------------------------------------------------
-- 5. Indexes — data-model §8.1, §8.4
-- ---------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS tasks_followed ON tasks (created_by)
    WHERE outcome IS NOT NULL AND deleted_at IS NULL AND workspace_id IS NULL
      AND status IN ('open', 'waiting');

CREATE INDEX IF NOT EXISTS task_followups_task ON task_followups (task_id, asked_at DESC);

-- ---------------------------------------------------------------------------
-- 6. Functions — data-model §8.5
-- ---------------------------------------------------------------------------

-- Claims the person's day and records its check-ins in one transaction;
-- NULL when the day is claimed already: the sender sends only on a claim.
CREATE OR REPLACE FUNCTION public.task_agent_claim(
    p_person uuid, p_local_date date, p_followups jsonb, p_told jsonb
)
RETURNS jsonb
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
    send uuid;
    asked jsonb;
BEGIN
    INSERT INTO task_agent_sends (person_id, local_date)
    VALUES (p_person, p_local_date)
    ON CONFLICT ON CONSTRAINT task_agent_sends_once DO NOTHING
    RETURNING id INTO send;

    IF send IS NULL THEN
        RETURN NULL;
    END IF;

    WITH added AS (
        INSERT INTO task_followups (task_id, person_id, send_id, rule, asked_on)
        SELECT (f->>'task_id')::uuid, p_person, send, f->>'rule', p_local_date
          FROM jsonb_array_elements(coalesce(p_followups, '[]'::jsonb)) AS f
        RETURNING task_id, id
    )
    SELECT coalesce(jsonb_agg(jsonb_build_object('task_id', task_id, 'id', id)), '[]'::jsonb)
      INTO asked
      FROM added;

    UPDATE task_followups
       SET told_send_id = send
     WHERE told_send_id IS NULL
       AND id IN (
           SELECT (t #>> '{}')::uuid
             FROM jsonb_array_elements(coalesce(p_told -> 'followups', '[]'::jsonb)) AS t
       );

    RETURN jsonb_build_object('send_id', send, 'followups', asked);
END;
$$;

REVOKE ALL ON FUNCTION public.task_agent_claim(uuid, date, jsonb, jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_agent_claim(uuid, date, jsonb, jsonb) TO service_role;

-- The atomic claim of an answer: true when this call answered it.
CREATE OR REPLACE FUNCTION public.task_followup_answer(
    p_followup uuid, p_person uuid, p_answer text, p_note text, p_due_on date
)
RETURNS boolean
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
    UPDATE task_followups
       SET answer = p_answer,
           answer_note = nullif(btrim(p_note), ''),
           answer_due_on = p_due_on,
           answered_at = now()
     WHERE id = p_followup AND person_id = p_person AND answer IS NULL;
    RETURN FOUND;
END;
$$;

REVOKE ALL ON FUNCTION public.task_followup_answer(uuid, uuid, text, text, date) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_followup_answer(uuid, uuid, text, text, date) TO service_role;

-- Undoes a claimed answer whose comment could not be written.
CREATE OR REPLACE FUNCTION public.task_followup_unanswer(p_followup uuid)
RETURNS void
LANGUAGE sql
SET search_path = public
AS $$
    UPDATE task_followups
       SET answer = NULL, answer_note = NULL, answer_due_on = NULL, answered_at = NULL
     WHERE id = p_followup AND comment_id IS NULL;
$$;

REVOKE ALL ON FUNCTION public.task_followup_unanswer(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_followup_unanswer(uuid) TO service_role;

-- ---------------------------------------------------------------------------
-- 7. Setting — FR-AGT-ROLL-03
-- ---------------------------------------------------------------------------

INSERT INTO app_settings (key, value, description) VALUES
    ('tasks_agent_followups', 'false',
     'Spec 012 S2: the task agent sends check-ins and decisions, at most one message per person per working day (true/false).')
ON CONFLICT (key) DO NOTHING;
