# Agent-Run Tasks — Data Model

Companion to [`spec.md`](spec.md) and [`plan.md`](plan.md). §1 to §7 are slice
S1 as built. §8 to §10 are S2 to S4, as specified on 1 December 2026.

## 1. Migrations

| File | Slice | Contains |
|---|---|---|
| `077_task_outcomes.sql` | S1 | Three columns on `tasks`; `task_criteria_ok()`; two comment kinds; three message events; the level range 0 to 5 |
| `078_task_agent_followups.sql` | S2 | `tasks.follow`; comment kind `checkin`; audit channel `slack`; tables `task_agent_sends`, `task_followups`; functions `task_agent_claim`, `task_followup_answer`, `task_followup_unanswer`; index `tasks_followed`; setting `tasks_agent_followups` |
| `079_task_ai.sql` | S3 | Tables `task_ai_usage`, `task_drafts` (one queued per task and requester), `task_verdicts`; function `task_ai_spend`; settings `tasks_ai`, `tasks_ai_budget_usd` |
| `080_task_agent_approvals.sql` | S4 | `tasks.routine`; actor kind `agent` (audit check and `task_apply`); two columns on `task_verdicts`; table `task_goals`; functions `task_goal_mark`, `task_goal_finish`; `task_agent_claim` replaced; setting `tasks_agent_approvals` |

S1 creates no table and replaces no function that writes: `task_apply` (053)
accepts any column of `tasks`, and `crm_audit_row` (074) is untouched because
no new column references `profiles`. S2 and S3 replace no function either.
S4 replaces `task_apply` (latest body: 053) and `task_agent_claim` (078).

Every table added by S2 to S4 is a **log or work table**: it has no audit
trigger, is written by the service role outside `task_apply`, has RLS on
with no policy, and grants nothing to `anon` or `authenticated`. None is in
`task_apply`'s table list, so none belongs in `TASK_AUDIT_TABLES`
(`services/supabase.py:397`), which lists the tables whose audit rows must be
kept out of the TVA audit. The writes to existing audited tables that S2 to
S4 make (a `checkin` comment, a change to `tasks.follow` or `tasks.routine`,
the agent's approval) go through `task_apply` and are already excluded.

## 2. Columns — `tasks` (S1)

| Column | Type | Rule |
|---|---|---|
| `outcome` | `text`, null | `tasks_outcome`: null, or 1 to 500 characters and not blank |
| `criteria` | `text[] NOT NULL DEFAULT '{}'` | `tasks_criteria`: `task_criteria_ok(criteria)` — at most five, each 1 to 200 characters after trim. `tasks_criteria_need_outcome`: empty unless `outcome` is set |
| `submitted_at` | `timestamptz`, null | `tasks_submitted`: null unless `status = 'waiting'` and `outcome` is set |

And one rule across them: `tasks_outcome_no_workspace` — `outcome` is null on
a task with a workspace (FR-AGT-OUT-03, D7).

Existing rows take `outcome` null, `criteria` `{}`, `submitted_at` null, and
satisfy every check.

**Derived, never stored:** *needs sign-off* (an outcome, a creator who is not
the assignee and is active) and *submitted* (`submitted_at` set).

**Not added, on purpose:** `approved_by`, `approved_at` (plan P2). The
approval is the audit row `task.approved`, whose actor is the approver and
whose `after` holds `completed_at`.

## 3. Widened lists (S1)

| Constraint | Was | Becomes |
|---|---|---|
| `task_comments_kind_check` | `comment`, `hand_back` | + `evidence`, `sent_back` |
| `task_notice_sends_event_check` | `assigned`, `completed`, `handed_back` | + `submitted`, `approved`, `sent_back` |
| `profiles_tasks_level_check` | 0 to 4 | 0 to 5 |

`app_settings.tasks_default_level`'s description is updated; its value is not.

## 4. Lifecycle of a task that needs sign-off

```text
            submit (assignee)                 approve (requester, or the agent on a routine task — S4)
  open ───────────────────────► waiting ───────────────────────► done
   ▲   + evidence comment       submitted_at set                 submitted_at null
   │   waiting_on = requester                                    audit task.approved / task.auto_approved
   │                               │
   └───────────────────────────────┘
        send back (requester) + sent_back comment
        or the assignee sets it Open again (withdraw)
```

The requester may approve from Open as well: a submission is not required.

## 5. Audit

Each step is one `task_apply` call. The task's update carries an action:
`task.submitted`, `task.approved`, `task.sent_back`, and from S4
`task.auto_approved`. `audit_log.action` has no check, so no migration is
needed for the labels. The comment's own insert is audited as any comment.

## 6. Grants and the security sweep

`task_criteria_ok(text[])` is granted as `task_tags_ok` is: revoked from
`PUBLIC`, `anon` and `authenticated`, executable by `service_role`. No table,
policy or grant changes; RLS on `tasks` stays on with no policy.

## 7. Reversibility (S1)

```sql
ALTER TABLE tasks
    DROP CONSTRAINT tasks_outcome_no_workspace,
    DROP CONSTRAINT tasks_submitted,
    DROP CONSTRAINT tasks_criteria_need_outcome,
    DROP COLUMN submitted_at, DROP COLUMN criteria, DROP COLUMN outcome;
DROP FUNCTION task_criteria_ok(text[]);
```

The three widened lists can be narrowed again only once no row uses a new
value: comments of kind `evidence` or `sent_back`, sent markers of the three
new events, and any `tasks_level` of 5.

---

## 8. S2 — `078_task_agent_followups.sql`

### 8.1 `tasks.follow`

| Column | Type | Rule |
|---|---|---|
| `follow` | `boolean NOT NULL DEFAULT true` | "Agent follows up" (FR-AGT-FOL-10). Every existing row becomes `true`; nothing is followed until `tasks_agent_followups` is on. Written by the requester through `task_apply` (audited as a task update). |

Index for the hourly job:

```sql
CREATE INDEX IF NOT EXISTS tasks_followed ON tasks (created_by)
    WHERE outcome IS NOT NULL AND deleted_at IS NULL AND workspace_id IS NULL
      AND status IN ('open', 'waiting');
```

### 8.2 Widened lists

| Constraint | Was (latest) | Becomes |
|---|---|---|
| `task_comments_kind_check` | `comment`, `hand_back`, `evidence`, `sent_back` (077) | + `checkin` |
| `audit_log_channel_check` | `channel IS NULL OR channel IN ('web', 'mcp')` (026) | `… IN ('web', 'mcp', 'slack')` |

`task_notice_sends_event_check` is **not** widened: agent messages are not
event messages and have their own marker table (§8.3).

### 8.3 `task_agent_sends` — one agent message per person per local day

| Column | Type | Rule |
|---|---|---|
| `id` | `uuid PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `person_id` | `uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE` | the recipient |
| `local_date` | `date NOT NULL` | the recipient's date in `profiles.timezone` when claimed |
| `claimed_at` | `timestamptz NOT NULL DEFAULT now()` | |
| `sent_at` | `timestamptz` | null until a channel accepted the message |
| `channel` | `text` | `CHECK (channel IS NULL OR channel IN ('slack', 'email'))` |
| `slack_user_id` | `text` | `CHECK (slack_user_id IS NULL OR char_length(slack_user_id) <= 32)`; the Slack user the DM went to |

Constraints: `task_agent_sends_once UNIQUE (person_id, local_date)` (FR-AGT-FOL-04);
`task_agent_sends_sent CHECK ((sent_at IS NULL) = (channel IS NULL))`;
`task_agent_sends_slack CHECK (slack_user_id IS NULL OR channel = 'slack')`.

A row is claimed before sending and deleted (released) when the message could
not be built or no channel accepted it, and by the next hourly run when it
is still unsent 30 minutes after `claimed_at` (a run that stopped between
claim and send). It is never deleted after a channel accepted it, nor when
Slack's answer to a posted message was lost: that row is marked sent with
channel `slack`, so the person never gets a second message that day.

### 8.4 `task_followups` — one check-in on one task

| Column | Type | Rule |
|---|---|---|
| `id` | `uuid PRIMARY KEY DEFAULT gen_random_uuid()` | the Slack buttons' value |
| `task_id` | `uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE` | |
| `person_id` | `uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE` | the assignee asked |
| `send_id` | `uuid NOT NULL REFERENCES task_agent_sends(id) ON DELETE CASCADE` | the message that carried it; a released claim takes its check-ins with it |
| `rule` | `text NOT NULL CHECK (rule IN ('overdue', 'due_soon', 'untouched'))` | the rule that caused it (FR-AGT-FOL-07) |
| `asked_at` | `timestamptz NOT NULL DEFAULT now()` | |
| `asked_on` | `date NOT NULL` | the assignee's local date (the send's `local_date`) |
| `answer` | `text` | `CHECK (answer IS NULL OR answer IN ('on_track', 'blocked', 'more_time'))` |
| `answer_note` | `text` | `CHECK (answer_note IS NULL OR char_length(btrim(answer_note)) BETWEEN 1 AND 500)` |
| `answer_due_on` | `date` | the date asked for |
| `answered_at` | `timestamptz` | |
| `comment_id` | `uuid REFERENCES task_comments(id) ON DELETE SET NULL` | the `checkin` comment holding the answer |
| `told_send_id` | `uuid REFERENCES task_agent_sends(id) ON DELETE SET NULL` | the requester's message that reported this check-in (a *Blocked* or *Need more time* answer, or the second unanswered check-in) |

A check-in counts for the rules (FR-AGT-FOL-02, -05) only when its
`send_id`'s `sent_at` is set; the store returns that as `sent`.

Constraints:

```sql
CONSTRAINT task_followups_answered CHECK ((answer IS NULL) = (answered_at IS NULL)),
CONSTRAINT task_followups_blocked_note CHECK (answer IS DISTINCT FROM 'blocked' OR answer_note IS NOT NULL),
CONSTRAINT task_followups_more_time CHECK ((answer IS NOT DISTINCT FROM 'more_time') = (answer_due_on IS NOT NULL)),
CONSTRAINT task_followups_once UNIQUE (task_id, send_id)
```

Index: `task_followups_task ON task_followups (task_id, asked_at DESC)`.

### 8.5 Functions (all `LANGUAGE plpgsql` or `sql`, `SET search_path = public`)

| Function | Does |
|---|---|
| `task_agent_claim(p_person uuid, p_local_date date, p_followups jsonb, p_told jsonb) RETURNS jsonb` | In one transaction: `INSERT INTO task_agent_sends (person_id, local_date) … ON CONFLICT ON CONSTRAINT task_agent_sends_once DO NOTHING RETURNING id`; returns `NULL` when the day is already claimed. Otherwise inserts one `task_followups` row per element `{task_id, rule}` of `p_followups` (`person_id = p_person`, `asked_on = p_local_date`); sets `told_send_id` to the new send on each id in `p_told -> 'followups'` whose `told_send_id` is null; returns `{"send_id": …, "followups": [{"task_id": …, "id": …}]}`. |
| `task_followup_answer(p_followup uuid, p_person uuid, p_answer text, p_note text, p_due_on date) RETURNS boolean` | `UPDATE task_followups SET answer = p_answer, answer_note = nullif(btrim(p_note), ''), answer_due_on = p_due_on, answered_at = now() WHERE id = p_followup AND person_id = p_person AND answer IS NULL`; true when a row changed. The atomic claim of an answer. |
| `task_followup_unanswer(p_followup uuid) RETURNS void` | Clears the four answer columns `WHERE id = p_followup AND comment_id IS NULL`: undoes a claim whose comment could not be written. |

Each is `REVOKE ALL … FROM PUBLIC, anon, authenticated` and
`GRANT EXECUTE … TO service_role`.

### 8.6 Setting

```sql
INSERT INTO app_settings (key, value, description) VALUES
    ('tasks_agent_followups', 'false',
     'Spec 012 S2: the task agent sends check-ins and decisions, at most one message per person per working day (true/false).')
ON CONFLICT (key) DO NOTHING;
```

### 8.7 Reversibility (S2)

```sql
DROP FUNCTION task_followup_unanswer(uuid);
DROP FUNCTION task_followup_answer(uuid, uuid, text, text, date);
DROP FUNCTION task_agent_claim(uuid, date, jsonb, jsonb);
DROP TABLE task_followups;
DROP TABLE task_agent_sends;
DROP INDEX tasks_followed;
ALTER TABLE tasks DROP COLUMN follow;
DELETE FROM app_settings WHERE key = 'tasks_agent_followups';
```

The comment kind `checkin` and the channel `slack` can be narrowed again once
no comment has that kind and no audit row that channel.

---

## 9. S3 — `079_task_ai.sql`

### 9.1 `task_ai_usage` — the tasks budget's record (FR-AGT-AI-04)

| Column | Type | Rule |
|---|---|---|
| `id` | `uuid PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `job` | `text NOT NULL` | `CHECK (job IN ('task_draft', 'task_verdict', 'task_goal'))`; `task_goal` is S4's, named now so S4 changes no check |
| `model` | `text NOT NULL` | `CHECK (char_length(model) <= 100)` |
| `input_tokens` | `integer NOT NULL` | `CHECK (input_tokens >= 0)` |
| `output_tokens` | `integer NOT NULL` | `CHECK (output_tokens >= 0)` |
| `cost_usd` | `numeric(12,6) NOT NULL` | `CHECK (cost_usd >= 0)` |
| `outcome` | `text NOT NULL` | `CHECK (outcome IN ('ok', 'invalid_output', 'failed', 'timed_out'))` |
| `at` | `timestamptz NOT NULL DEFAULT now()` | |

Index `task_ai_usage_at ON task_ai_usage (at DESC)`. No task id, no person
id, no text.

### 9.2 `task_ai_spend(p_from timestamptz) RETURNS jsonb`

`LANGUAGE sql STABLE`:

```sql
SELECT jsonb_build_object(
    'total_usd', coalesce(sum(cost_usd), 0)::text,
    'by_job', coalesce((SELECT jsonb_object_agg(job, total::text)
                        FROM (SELECT job, sum(cost_usd) AS total FROM task_ai_usage
                              WHERE at >= p_from GROUP BY job) j), '{}'::jsonb))
FROM task_ai_usage WHERE at >= p_from;
```

Revoked from `PUBLIC`, `anon`, `authenticated`; `service_role` only.

### 9.3 `task_drafts` — one requested draft (FR-AGT-AI-01)

| Column | Type | Rule |
|---|---|---|
| `id` | `uuid PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `task_id` | `uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE` | |
| `requested_by` | `uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE` | only this person reads it |
| `status` | `text NOT NULL DEFAULT 'queued'` | `CHECK (status IN ('queued', 'done', 'failed', 'skipped'))` |
| `outcome` | `text` | `CHECK (outcome IS NULL OR char_length(btrim(outcome)) BETWEEN 1 AND 500)` |
| `criteria` | `text[] NOT NULL DEFAULT '{}'` | `CHECK (task_criteria_ok(criteria))` |
| `error_public` | `text` | `CHECK (error_public IS NULL OR char_length(error_public) <= 500)`; a sentence of FR-AGT-AI-06 |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` | |
| `finished_at` | `timestamptz` | |

Constraints: `task_drafts_finished CHECK ((status = 'queued') = (finished_at IS NULL))`;
`task_drafts_done CHECK (status <> 'done' OR outcome IS NOT NULL)`.
Index `task_drafts_created ON task_drafts (created_at)`. One draft in
flight per task and requester (FR-AGT-AI-01):

```sql
CREATE UNIQUE INDEX IF NOT EXISTS task_drafts_one_queued
    ON task_drafts (task_id, requested_by) WHERE status = 'queued';
```

Rows are deleted 24 hours after `created_at` (`tasks.ai_sweep`).

### 9.4 `task_verdicts` — Claude's reading of one submission (FR-AGT-AI-02)

| Column | Type | Rule |
|---|---|---|
| `id` | `uuid PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `task_id` | `uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE` | |
| `submitted_at` | `timestamptz NOT NULL` | the submission read (`tasks.submitted_at` then) |
| `evidence_id` | `uuid REFERENCES task_comments(id) ON DELETE SET NULL` | the `evidence` comment read |
| `task_updated_at` | `timestamptz NOT NULL` | `tasks.updated_at` as the submit left it; S4 approves only an unchanged task |
| `status` | `text NOT NULL DEFAULT 'queued'` | `CHECK (status IN ('queued', 'done', 'failed', 'skipped'))` |
| `results` | `jsonb` | `CHECK (results IS NULL OR (jsonb_typeof(results) = 'array' AND jsonb_array_length(results) BETWEEN 1 AND 5))`; `[{"index": 0, "result": "met", "reason": "…"}]`, one per check in order |
| `model` | `text` | `CHECK (model IS NULL OR char_length(model) <= 100)` |
| `generated_at` | `timestamptz` | |
| `error_public` | `text` | `CHECK (error_public IS NULL OR char_length(error_public) <= 500)` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` | |

Constraints: `task_verdicts_once UNIQUE (task_id, submitted_at)`;
`task_verdicts_done CHECK ((status = 'done') = (results IS NOT NULL AND model IS NOT NULL AND generated_at IS NOT NULL))`.
Verdict rows are kept with their task (provenance, `009` P-2).

### 9.5 Settings

```sql
INSERT INTO app_settings (key, value, description) VALUES
    ('tasks_ai', 'false',
     'Spec 012 S3: Claude drafts task outcomes and reads submitted evidence (true/false).'),
    ('tasks_ai_budget_usd', '"25.00"',
     'Spec 012 S3: monthly US dollar budget for Claude on tasks, separate from every CRM workspace (0-10000).')
ON CONFLICT (key) DO NOTHING;
```

### 9.6 Reversibility (S3)

```sql
DROP TABLE task_verdicts;
DROP TABLE task_drafts;
DROP FUNCTION task_ai_spend(timestamptz);
DROP TABLE task_ai_usage;
DELETE FROM app_settings WHERE key IN ('tasks_ai', 'tasks_ai_budget_usd');
```

---

## 10. S4 — `080_task_agent_approvals.sql`

### 10.1 `tasks.routine`

| Column | Type | Rule |
|---|---|---|
| `routine` | `boolean NOT NULL DEFAULT false` | `tasks_routine_needs_outcome CHECK (NOT routine OR outcome IS NOT NULL)` (FR-AGT-AUTO-05) |

### 10.2 The `agent` actor (FR-AGT-AUTO-04, FR-AGT-CHG-06)

| Object | Was (latest) | Becomes |
|---|---|---|
| `audit_log_actor_label_check` | `IN ('user', 'system', 'import', 'sync')` (026) | `+ 'agent'` |
| `task_apply(jsonb, jsonb)` gate | `NOT IN ('user', 'system', 'import')` (053:88) | `NOT IN ('user', 'system', 'import', 'agent')`; an `agent` still needs a `user_id` |
| `task_apply` permission | 053:196-205 | after `allowed` is computed, the block below: an approval's update of a task the requester created, the insert of a recurring task's next occurrence (whose named `created_by` 053 already checks against the series, `053:152-166`), and the insert of that occurrence's links |

```sql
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
```

The check runs where 053 checks `allowed`, before `updated_by` is added to an
update's values (`053:242-253`), so the column list sees only what the
caller sent. A soft delete, restore or delete, a comment, a reassignment,
or a change of the outcome, criteria, `routine` or `follow` is refused
`CRM04` "No such task.".

The agent's `user_id` is the requester it acts for, so `updated_by` on its
approval is the requester and the audit row's `actor_id` is the requester
with `actor_label = 'agent'`. `crm_apply`, `crm_deal_transition`,
`crm_stage_history` and the sync-only gates are not widened: the agent never
writes the CRM. `task_purge_expired` stays `system`-only.

### 10.3 `task_verdicts`, two more columns

| Column | Type | Rule |
|---|---|---|
| `approved_at` | `timestamptz` | set when the agent approved the task on this reading |
| `told_send_id` | `uuid REFERENCES task_agent_sends(id) ON DELETE SET NULL` | the requester's daily message that reported the approval |

### 10.4 `task_goals` — one typed goal and its proposals (FR-AGT-AUTO-02)

| Column | Type | Rule |
|---|---|---|
| `id` | `uuid PRIMARY KEY DEFAULT gen_random_uuid()` | |
| `user_id` | `uuid NOT NULL REFERENCES profiles(id) ON DELETE CASCADE` | the requester; only they read it |
| `status` | `text NOT NULL DEFAULT 'queued'` | `CHECK (status IN ('queued', 'ready', 'closed', 'failed', 'skipped'))` |
| `goal` | `text` | `CHECK (goal IS NULL OR char_length(btrim(goal)) BETWEEN 1 AND 1000)`; cleared at `closed` |
| `candidates` | `jsonb` | `CHECK (candidates IS NULL OR (jsonb_typeof(candidates) = 'array' AND jsonb_array_length(candidates) <= 8))`; `[{"index", "title", "outcome", "criteria", "assignee_id", "handled"}]`; cleared at `closed` |
| `error_public` | `text` | `CHECK (error_public IS NULL OR char_length(error_public) <= 500)` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` | |
| `finished_at` | `timestamptz` | when Claude's answer (or its failure) landed |

Index `task_goals_created ON task_goals (created_at)`. One goal in flight
per requester:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS task_goals_one_queued
    ON task_goals (user_id) WHERE status = 'queued';
```

Rows are deleted 24 hours after `created_at` (`tasks.ai_sweep`).

Two functions, as 054 has `voice_candidate_mark` and `voice_upload_finish`,
so that undoing a mark after a refused create always matches the row:

- `task_goal_mark(p_goal uuid, p_index integer, p_handled boolean) RETURNS boolean`
  is `voice_candidate_mark` (054) with `voice_uploads` → `task_goals`, the
  condition `u.status = 'ready'` and no transcript or text condition. It only
  flips one candidate's `handled`; false when nothing changed.
- `task_goal_finish(p_goal uuid) RETURNS boolean` is `voice_upload_finish`
  (054) with `voice_uploads` → `task_goals`: `WHERE u.status = 'ready'` and no
  candidate is unhandled, it sets `status = 'closed'`, `goal = NULL`,
  `candidates = NULL`; false when a candidate is still open.

Each is revoked from `PUBLIC`, `anon`, `authenticated`; `service_role` only.

### 10.5 `task_agent_claim` replaced

Same signature and body as 078, plus: sets `told_send_id` to the new send on
each `task_verdicts` id in `p_told -> 'verdicts'` whose `told_send_id` is
null.

### 10.6 Setting

```sql
INSERT INTO app_settings (key, value, description) VALUES
    ('tasks_agent_approvals', 'false',
     'Spec 012 S4: the task agent approves routine tasks whose checks Claude read as met, proposes tasks from a goal, and sends the week (true/false).')
ON CONFLICT (key) DO NOTHING;
```

### 10.7 Reversibility (S4)

Rerun 053's `task_apply` and 078's `task_agent_claim` bodies, then:

```sql
DROP FUNCTION task_goal_finish(uuid);
DROP FUNCTION task_goal_mark(uuid, integer, boolean);
DROP TABLE task_goals;
ALTER TABLE task_verdicts DROP COLUMN told_send_id, DROP COLUMN approved_at;
ALTER TABLE tasks DROP CONSTRAINT tasks_routine_needs_outcome, DROP COLUMN routine;
DELETE FROM app_settings WHERE key = 'tasks_agent_approvals';
```

`audit_log_actor_label_check` can be narrowed again only once no audit row
has `actor_label = 'agent'`; audit rows are append-only, so in practice it
stays.
