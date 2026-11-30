# Agent-Run Tasks — Data Model

Companion to [`spec.md`](spec.md) and [`plan.md`](plan.md). Slice S1 only;
later slices add their own sections when planned.

## 1. Migrations

| File | Slice | Contains |
|---|---|---|
| `077_task_outcomes.sql` | S1 | Three columns on `tasks`; `task_criteria_ok()`; two comment kinds; three message events; the level range 0 to 5 |

No table is created. No function that writes is replaced: `task_apply` (053)
accepts any column of `tasks`, and `crm_audit_row` (074) is untouched because
no new column references `profiles`.

## 2. Columns — `tasks`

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

## 3. Widened lists

| Constraint | Was | Becomes |
|---|---|---|
| `task_comments_kind_check` | `comment`, `hand_back` | + `evidence`, `sent_back` |
| `task_notice_sends_event_check` | `assigned`, `completed`, `handed_back` | + `submitted`, `approved`, `sent_back` |
| `profiles_tasks_level_check` | 0 to 4 | 0 to 5 |

`app_settings.tasks_default_level`'s description is updated; its value is not.

## 4. Lifecycle of a task that needs sign-off

```text
            submit (assignee)                 approve (requester)
  open ───────────────────────► waiting ───────────────────────► done
   ▲   + evidence comment       submitted_at set                 submitted_at null
   │   waiting_on = requester                                    audit task.approved
   │                               │
   └───────────────────────────────┘
        send back (requester) + sent_back comment
        or the assignee sets it Open again (withdraw)
```

The requester may approve from Open as well: a submission is not required.

## 5. Audit

Each step is one `task_apply` call. The task's update carries an action:
`task.submitted`, `task.approved`, `task.sent_back`. `audit_log.action` has no
check, so no migration is needed for the labels. The comment's own insert is
audited as any comment.

## 6. Grants and the security sweep

`task_criteria_ok(text[])` is granted as `task_tags_ok` is: revoked from
`PUBLIC`, `anon` and `authenticated`, executable by `service_role`. No table,
policy or grant changes; RLS on `tasks` stays on with no policy.

## 7. Reversibility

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
