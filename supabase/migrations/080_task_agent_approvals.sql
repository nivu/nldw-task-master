-- 080_task_agent_approvals.sql
--
-- Spec 012 (agent-run tasks), slice S4: FR-AGT-AUTO-01, -02, -04, -05,
-- FR-AGT-ROLL-03, FR-AGT-CHG-06, NFR-AGT-04, -06; data-model §10; plan §14.1.
--
-- The agent decides:
--
-- 1. `tasks.routine` (the requester's "the agent may approve it"), off by
--    default, only on a task with an outcome (`tasks_routine_needs_outcome`).
-- 2. `audit_log.actor_label` also takes `agent`.
-- 3. `task_apply()` replaced: 053's body (the latest in the tree), with two
--    changes: the gate takes the actor kind `agent`, which needs a
--    `user_id` (the requester it acts for); and an `agent` may write only an
--    approval of a task with no workspace that its requester created
--    (status to done, and only the columns `complete_task` writes), the
--    insert of that recurring task's next occurrence, and the insert of the
--    next occurrence's links (a `$ref:` task id). Anything else is CRM04.
-- 4. `task_verdicts.approved_at` and `task_verdicts.told_send_id`.
-- 5. `task_goals` (one typed goal and its proposals, read only by its
--    author; one queued per person): a work table, RLS on with no policy,
--    nothing granted to the browser, no audit trigger.
-- 6. `task_goal_mark()`, `task_goal_finish()`, for the service role only.
-- 7. `task_agent_claim()` replaced: 078's body, and it also marks the
--    verdicts in `p_told -> 'verdicts'` as told by the new send.
-- 8. The setting `tasks_agent_approvals`, off.
--
-- Reversible: rerun 053's `task_apply` and 078's `task_agent_claim`, then
-- DROP FUNCTION task_goal_finish(uuid);
-- DROP FUNCTION task_goal_mark(uuid, integer, boolean); DROP TABLE task_goals;
-- ALTER TABLE task_verdicts DROP COLUMN told_send_id, DROP COLUMN approved_at;
-- ALTER TABLE tasks DROP CONSTRAINT tasks_routine_needs_outcome, DROP COLUMN routine;
-- DELETE FROM app_settings WHERE key = 'tasks_agent_approvals'. The actor
-- label `agent` can be narrowed again only once no audit row has it; audit
-- rows are append-only, so in practice it stays.

-- ---------------------------------------------------------------------------
-- 1. tasks.routine — data-model §10.1 (FR-AGT-AUTO-05)
-- ---------------------------------------------------------------------------

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS routine boolean NOT NULL DEFAULT false;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_routine_needs_outcome;
ALTER TABLE tasks ADD CONSTRAINT tasks_routine_needs_outcome
    CHECK (NOT routine OR outcome IS NOT NULL);

-- ---------------------------------------------------------------------------
-- 2. audit_log.actor_label — data-model §10.2 (FR-AGT-CHG-06)
-- ---------------------------------------------------------------------------

ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_actor_label_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_actor_label_check
    CHECK (actor_label IN ('user', 'system', 'import', 'sync', 'agent'));

-- ---------------------------------------------------------------------------
-- 3. task_apply — data-model §10.2 (053's, with the two changes above)
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.task_apply(p_actor jsonb, p_ops jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SET search_path = public, extensions
AS $$
DECLARE
    who      uuid := (p_actor ->> 'user_id')::uuid;
    akind    text := p_actor ->> 'kind';
    op       jsonb;
    tbl      text;
    kind     text;
    vals     jsonb;
    cols     text[];
    keys     text[];
    k        text;
    v        jsonb;
    refs     jsonb := '{}';
    results  jsonb := '[]';
    row_j    jsonb;
    old_j    jsonb;
    subject  jsonb;
    task_j   jsonb;
    target   uuid;
    collist  text;
    setlist  text;
    allowed  boolean;
BEGIN
    -- 080: `agent` acts for a requester, so it needs a `user_id` too.
    IF coalesce(akind, '') NOT IN ('user', 'system', 'import', 'agent')
       OR (akind <> 'system' AND who IS NULL) THEN
        RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'A task change needs an actor.';
    END IF;
    IF jsonb_typeof(p_ops) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'Nothing to change.';
    END IF;
    PERFORM set_config('crm.actor', p_actor::text, true);

    FOR op IN SELECT value FROM jsonb_array_elements(p_ops) LOOP
        tbl  := op ->> 'table';
        kind := op ->> 'op';
        IF tbl IS NULL
           OR tbl NOT IN ('tasks', 'task_links', 'task_comments', 'task_import_runs',
                          'inbox_items')
           OR to_regclass(format('public.%I', tbl)) IS NULL
           OR NOT EXISTS (
               SELECT 1 FROM pg_trigger
               WHERE tgrelid = to_regclass(format('public.%I', tbl))
                 AND tgname = tbl || '_crm_audit'
           ) THEN
            RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'That is not a task table.';
        END IF;
        IF kind IS NULL OR kind NOT IN ('insert', 'update', 'soft_delete', 'restore', 'delete') THEN
            RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'Unknown task operation.';
        END IF;
        -- 052: a comment is written once and never edited; its author may
        -- only delete it (FR-TASK-DEL-04).
        IF tbl = 'task_comments' AND kind NOT IN ('insert', 'soft_delete') THEN
            RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'A comment cannot be changed.';
        END IF;

        SELECT array_agg(attname::text) INTO cols
        FROM pg_attribute
        WHERE attrelid = to_regclass(format('public.%I', tbl)) AND attnum > 0
          AND NOT attisdropped;

        -- Values: resolve "$ref:<name>" to an id an earlier op created, and
        -- refuse unknown or protected columns.
        vals := '{}';
        FOR k, v IN SELECT key, value FROM jsonb_each(coalesce(op -> 'values', '{}')) LOOP
            IF NOT k = ANY (cols)
               OR k IN ('id', 'created_at')
               -- 053: only the next occurrence of a series may name its
               -- creator (checked below); every other write takes the actor.
               OR (k = 'created_by' AND NOT (tbl = 'tasks' AND kind = 'insert'))
               OR (k = 'workspace_id' AND tbl NOT IN ('tasks', 'task_links', 'task_comments')) THEN
                RAISE EXCEPTION USING ERRCODE = 'CRM22',
                    MESSAGE = format('%s cannot be set here.', k);
            END IF;
            IF jsonb_typeof(v) = 'string' AND (v #>> '{}') LIKE '$ref:%' THEN
                v := refs -> substr(v #>> '{}', 6);
                IF v IS NULL THEN
                    RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'Unknown reference.';
                END IF;
            END IF;
            vals := vals || jsonb_build_object(k, v);
        END LOOP;

        PERFORM set_config('crm.action', coalesce(op ->> 'action', ''), true);
        target := (op ->> 'id')::uuid;
        row_j := NULL;
        old_j := NULL;

        IF kind = 'insert' THEN
            IF tbl = 'tasks' AND vals ? 'created_by' THEN
                -- 053 (FR-TASK-RRULE-02): the next occurrence keeps the
                -- series' creator, so who sees it does not change; the
                -- creator must be the creator of a task of that series.
                IF NOT EXISTS (
                    SELECT 1 FROM tasks t
                    WHERE t.series_id = (vals ->> 'series_id')::uuid
                      AND t.created_by = (vals ->> 'created_by')::uuid
                ) THEN
                    RAISE EXCEPTION USING ERRCODE = 'CRM22',
                        MESSAGE = 'created_by cannot be set here.';
                END IF;
            ELSIF 'created_by' = ANY (cols) THEN
                vals := vals || jsonb_build_object('created_by', who);
            END IF;
            IF 'updated_by' = ANY (cols) THEN
                vals := vals || jsonb_build_object('updated_by', who);
            END IF;
            subject := vals;
        ELSE
            IF target IS NULL THEN
                RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'Which task?';
            END IF;
            EXECUTE format('SELECT to_jsonb(t.*) FROM %I t WHERE t.id = $1 FOR UPDATE', tbl)
            INTO old_j USING target;
            IF old_j IS NULL THEN
                RAISE EXCEPTION USING ERRCODE = 'CRM04', MESSAGE = 'No such task.';
            END IF;
            subject := old_j;
        END IF;

        -- The caller's right to the row as stored (as written, for an
        -- insert); a link or comment answers to its task.
        IF tbl IN ('tasks', 'task_links', 'task_comments') THEN
            IF tbl = 'tasks' THEN
                task_j := subject;
            ELSE
                SELECT to_jsonb(t.*) INTO task_j FROM tasks t
                WHERE t.id = (subject ->> 'task_id')::uuid;
                IF task_j IS NULL THEN
                    RAISE EXCEPTION USING ERRCODE = 'CRM04', MESSAGE = 'No such task.';
                END IF;
            END IF;
            IF task_j ->> 'workspace_id' IS NOT NULL THEN
                allowed := EXISTS (
                    SELECT 1 FROM crm_memberships
                    WHERE workspace_id = (task_j ->> 'workspace_id')::uuid AND user_id = who
                );
            ELSE
                allowed := akind IN ('system', 'import')
                    OR task_j ->> 'created_by' = who::text
                    OR task_j ->> 'assignee_id' = who::text;
            END IF;
            -- 080 (FR-AGT-AUTO-04): the agent, acting for the requester, writes
            -- only an approval of a task they created, the insert of its
            -- series' next occurrence, and that occurrence's links. The values
            -- are as the caller sent them: `updated_by` is added below.
            IF akind = 'agent' THEN
                allowed := task_j ->> 'workspace_id' IS NULL
                    AND task_j ->> 'created_by' = who::text
                    AND (
                        -- the approval: status to done, and only the columns complete_task writes
                        (tbl = 'tasks' AND kind = 'update'
                         AND vals ->> 'status' = 'done'
                         AND NOT EXISTS (
                             SELECT 1 FROM jsonb_object_keys(vals) AS c
                             WHERE c NOT IN ('status', 'completed_at', 'submitted_at', 'accepted_at',
                                             'waiting_on_id', 'waiting_on_text', 'recurrence_spawned')))
                        -- the series' next occurrence
                        OR (tbl = 'tasks' AND kind = 'insert'
                            AND vals ? 'series_id' AND vals ? 'created_by')
                        -- that occurrence's links: task_id names a task inserted earlier in this call
                        OR (tbl = 'task_links' AND kind = 'insert'
                            AND (op -> 'values' ->> 'task_id') LIKE '$ref:%'));
            END IF;
        ELSIF tbl = 'task_import_runs' THEN
            allowed := subject ->> 'uploader_id' = who::text;
        ELSE
            allowed := subject ->> 'owner_id' = who::text;
        END IF;
        IF allowed IS NOT TRUE THEN
            RAISE EXCEPTION USING ERRCODE = 'CRM04', MESSAGE = 'No such task.';
        END IF;

        IF kind = 'insert' THEN
            SELECT array_agg(key ORDER BY key) INTO keys FROM jsonb_object_keys(vals) AS key;
            SELECT string_agg(format('%I', c), ', ') INTO collist FROM unnest(keys) AS c;
            EXECUTE format(
                'INSERT INTO %I (%s) SELECT %s FROM jsonb_populate_record(NULL::%I, $1) '
                'RETURNING to_jsonb(%I.*)', tbl, collist, collist, tbl, tbl)
            INTO row_j USING vals;
        ELSE
            IF op ? 'expect_updated_at' AND op ->> 'expect_updated_at' IS NOT NULL
               AND (old_j ->> 'updated_at')::timestamptz
                   IS DISTINCT FROM (op ->> 'expect_updated_at')::timestamptz THEN
                RAISE EXCEPTION USING ERRCODE = 'CRM09',
                    MESSAGE = 'This task changed while you were editing it; reload and try again.';
            END IF;

            IF kind = 'delete' THEN
                EXECUTE format('DELETE FROM %I t WHERE t.id = $1 RETURNING to_jsonb(t.*)', tbl)
                INTO row_j USING target;
            ELSE
                IF kind = 'update' AND vals = '{}' THEN
                    RAISE EXCEPTION USING ERRCODE = 'CRM22', MESSAGE = 'Nothing to change.';
                END IF;
                IF kind IN ('soft_delete', 'restore') THEN
                    IF NOT 'deleted_at' = ANY (cols) THEN
                        RAISE EXCEPTION USING ERRCODE = 'CRM22',
                            MESSAGE = 'This kind of row cannot be deleted.';
                    END IF;
                    vals := jsonb_build_object(
                        'deleted_at', CASE WHEN kind = 'soft_delete' THEN to_jsonb(now()) END,
                        'deleted_by', CASE WHEN kind = 'soft_delete' THEN to_jsonb(who) END);
                    IF 'deleted_group' = ANY (cols) THEN
                        vals := vals || jsonb_build_object(
                            'deleted_group',
                            CASE WHEN kind = 'soft_delete' THEN op -> 'deleted_group' END);
                    END IF;
                END IF;
                IF 'updated_by' = ANY (cols) AND NOT vals ? 'updated_by' THEN
                    vals := vals || jsonb_build_object('updated_by', who);
                END IF;
                SELECT string_agg(format('%1$I = r.%1$I', key), ', ') INTO setlist
                FROM jsonb_object_keys(vals) AS key;
                EXECUTE format('UPDATE %1$I t SET %2$s FROM jsonb_populate_record(NULL::%1$I, $1) r '
                               'WHERE t.id = $2 RETURNING to_jsonb(t.*)', tbl, setlist)
                INTO row_j USING vals, target;
            END IF;
        END IF;

        IF op ? 'ref' AND row_j IS NOT NULL THEN
            refs := refs || jsonb_build_object(op ->> 'ref', row_j -> 'id');
        END IF;
        results := results || jsonb_build_array(jsonb_build_object(
            'ref', op -> 'ref', 'id', coalesce(row_j -> 'id', op -> 'id'), 'row', row_j));
        PERFORM set_config('crm.action', '', true);
    END LOOP;

    RETURN results;
END;
$$;

REVOKE ALL ON FUNCTION public.task_apply(jsonb, jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_apply(jsonb, jsonb) TO service_role;

-- ---------------------------------------------------------------------------
-- 4. task_verdicts, two more columns — data-model §10.3
-- ---------------------------------------------------------------------------

ALTER TABLE task_verdicts
    ADD COLUMN IF NOT EXISTS approved_at timestamptz,
    -- The requester's daily message that reported the approval.
    ADD COLUMN IF NOT EXISTS told_send_id uuid REFERENCES task_agent_sends(id) ON DELETE SET NULL;

-- ---------------------------------------------------------------------------
-- 5. task_goals — data-model §10.4 (work rows, deleted after 24 hours)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS task_goals (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- The requester; only they read it.
    user_id      uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    status       text NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued', 'ready', 'closed', 'failed', 'skipped')),
    -- Cleared at `closed`.
    goal         text CHECK (goal IS NULL OR char_length(btrim(goal)) BETWEEN 1 AND 1000),
    -- [{"index", "title", "outcome", "criteria", "assignee_id", "handled"}]; cleared at `closed`.
    candidates   jsonb CHECK (candidates IS NULL OR (jsonb_typeof(candidates) = 'array'
                              AND jsonb_array_length(candidates) <= 8)),
    error_public text CHECK (error_public IS NULL OR char_length(error_public) <= 500),
    created_at   timestamptz NOT NULL DEFAULT now(),
    -- When Claude's answer (or its failure) landed.
    finished_at  timestamptz
);

CREATE INDEX IF NOT EXISTS task_goals_created ON task_goals (created_at);

-- FR-AGT-AUTO-02: one goal in flight per requester.
CREATE UNIQUE INDEX IF NOT EXISTS task_goals_one_queued
    ON task_goals (user_id) WHERE status = 'queued';

ALTER TABLE task_goals ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON task_goals FROM anon, authenticated;

-- ---------------------------------------------------------------------------
-- 6. task_goal_mark, task_goal_finish — data-model §10.4 (as 054's voice pair)
-- ---------------------------------------------------------------------------

-- Sets proposal `p_index`'s `handled` to `p_handled`, only while the goal is
-- ready and the flag is still the other way; false when nothing changed
-- (already handled, closed, or swept).
CREATE OR REPLACE FUNCTION public.task_goal_mark(
    p_goal uuid, p_index integer, p_handled boolean
)
RETURNS boolean
LANGUAGE sql
SET search_path = public
AS $$
    WITH marked AS (
        UPDATE task_goals u
           SET candidates = (
                   SELECT jsonb_agg(
                              CASE WHEN (e.c ->> 'index')::integer = p_index
                                   THEN e.c || jsonb_build_object('handled', p_handled)
                                   ELSE e.c END
                              ORDER BY e.o)
                     FROM jsonb_array_elements(u.candidates) WITH ORDINALITY AS e(c, o))
         WHERE u.id = p_goal
           AND u.status = 'ready'
           AND EXISTS (
                   SELECT 1 FROM jsonb_array_elements(u.candidates) AS e(c)
                    WHERE (e.c ->> 'index')::integer = p_index
                      AND (e.c ->> 'handled')::boolean = NOT p_handled)
        RETURNING 1
    )
    SELECT EXISTS (SELECT 1 FROM marked);
$$;

-- Once every proposal is handled: status `closed`, the goal and the
-- proposals cleared. False when a proposal is still open.
CREATE OR REPLACE FUNCTION public.task_goal_finish(p_goal uuid)
RETURNS boolean
LANGUAGE sql
SET search_path = public
AS $$
    WITH finished AS (
        UPDATE task_goals u
           SET status = 'closed',
               goal = NULL,
               candidates = NULL
         WHERE u.id = p_goal
           AND u.status = 'ready'
           AND NOT EXISTS (
                   SELECT 1 FROM jsonb_array_elements(u.candidates) AS e(c)
                    WHERE NOT (e.c ->> 'handled')::boolean)
        RETURNING 1
    )
    SELECT EXISTS (SELECT 1 FROM finished);
$$;

REVOKE ALL ON FUNCTION public.task_goal_mark(uuid, integer, boolean)
    FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.task_goal_finish(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_goal_mark(uuid, integer, boolean) TO service_role;
GRANT EXECUTE ON FUNCTION public.task_goal_finish(uuid) TO service_role;

-- ---------------------------------------------------------------------------
-- 7. task_agent_claim — data-model §10.5 (078's, plus the verdicts told)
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

    -- 080: the agent's approvals this message reports.
    UPDATE task_verdicts
       SET told_send_id = send
     WHERE told_send_id IS NULL
       AND id IN (
           SELECT (t #>> '{}')::uuid
             FROM jsonb_array_elements(coalesce(p_told -> 'verdicts', '[]'::jsonb)) AS t
       );

    RETURN jsonb_build_object('send_id', send, 'followups', asked);
END;
$$;

REVOKE ALL ON FUNCTION public.task_agent_claim(uuid, date, jsonb, jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.task_agent_claim(uuid, date, jsonb, jsonb) TO service_role;

-- ---------------------------------------------------------------------------
-- 8. Setting — data-model §10.6 (FR-AGT-ROLL-03)
-- ---------------------------------------------------------------------------

INSERT INTO app_settings (key, value, description) VALUES
    ('tasks_agent_approvals', 'false',
     'Spec 012 S4: the task agent approves routine tasks whose checks Claude read as met, proposes tasks from a goal, and sends the week (true/false).')
ON CONFLICT (key) DO NOTHING;
