# How tasks work

How tasks work *today*. What they must do lives in
[`specs/008-tasks/spec.md`](../../specs/008-tasks/spec.md), the tables and
database functions in [`data-model.md`](../../specs/008-tasks/data-model.md),
the routes, tools and the interface `009` calls in
[`contracts/api.md`](../../specs/008-tasks/contracts/api.md). Read
[`crm.md`](crm.md) first: tasks reuse the CRM's write path, audit trigger
and guard, and this page only says what is different.

All four phases are built: the shared table, personal and project tasks,
privacy, My Tasks, quick add, the Life OS import and the per-person switch
(phase 1); delegation, the views and the morning brief (phase 2); day-log
suggestions and recurrence (phase 3); voice capture, the Ideas and Reading
inbox and the weekly review (phase 4). Spec 012 adds outcomes and sign-off
(level 5), the task agent's daily follow-up, and Claude drafting outcomes
and reading evidence. Eight task tools: `task_add`,
`task_list`, `task_update`, `task_complete`, `task_submit`,
`task_send_back`, `task_brief` and `inbox_add`.

---

## One table, two writers

There is no second task table. The CRM's `crm_tasks` and `crm_task_links`
were renamed `tasks` and `task_links` (migration `047`), keeping every row,
id and link, and widened so a row can have no workspace:

| Kind | Links | `workspace_id` |
|---|---|---|
| Private | none; assignee is the creator | empty |
| Shared personal | none; assignee is someone else | empty |
| CRM | one or more CRM records of one workspace (and maybe a TVA project) | that workspace |
| Project | one TVA project (`record_type = 'tva_project'`), no CRM link | empty |

The kind is never stored; `domain/tasks/rules.kind` works it out from the
links. A task has at most one project link, and only a Labs task may carry
one alongside its CRM links.

Two database functions write the table, both in one transaction per call:

```
  CRM route ─▶ services/crm/records ─▶ crm_apply(actor, ops, p_task_needs_link := true)
                                        (048: the CRM writer, now aware of the new names)

  task route / create_task ─▶ domain/tasks/service ─▶ services/tasks/store
                          ─▶ task_apply(actor, ops)  (049: accepts rows with no workspace)
```

- **`crm_apply`** keeps writing CRM tasks as `007` built it. Its third
  parameter, `p_task_needs_link`, is the old "a task needs a linked record"
  rule, now a parameter of the writer rather than a table constraint: every
  CRM path that creates a task passes `true`.
- **`task_apply`** writes `tasks`, `task_links` and `task_import_runs` (and
  the later task tables) only. Its actor has **no** `workspace_id`: a task
  write's workspace is always the row's. For every op it re-checks, in the
  database, that the actor may touch the row as stored — an active member of
  the row's workspace, or the creator or assignee of a task with no
  workspace, or the system or an import — and answers `CRM04` ("No such
  task.") otherwise. Python has already decided the finer rule; this is the
  backstop for a caller that forgot.

Both set `crm.actor`, so the same `crm_audit_row()` trigger audits every
change to a task or link with actor, kind, channel and before and after
values (FR-TASK-DATA-10). A `task_links` row is audited with its task's
workspace (`048`), so a project link written on a Labs task is a Labs row.

## The deferred check

`tasks_workspace_check` (047, tightened by `056`) is a constraint trigger,
`DEFERRABLE INITIALLY DEFERRED`, on `tasks` and `task_links`. At **commit**,
for each live task touched, it requires:

- no CRM link → `workspace_id` empty ("A CRM task needs at least one linked
  record; delete it instead.");
- CRM links → all in one workspace, equal to the task's ("A task cannot link
  records of two workspaces.");
- a project link on a task with a workspace → that workspace is linked to
  TVA ("Only Nunnari Labs tasks can link a TVA project.").

It is deferred because every writer inserts the task before its links (the
CRM writer's apply step, the `033` deal transition). Checked per statement,
a new CRM task would fail before its first link existed. Giving a personal
task its first CRM link writes `UPDATE tasks SET workspace_id` and the link
in the same call, and the check sees both. `056` makes a link removal lock
its task row first: without it, two removals of a task's two CRM links at
once each saw the other link still there, and both committed.

Beside it, `tasks_workspace_fixed` (BEFORE UPDATE) lets `workspace_id`
change only from empty to a value, so a CRM task never becomes personal, by
either writer. Purging a CRM record (`crm_purge`) purges in the same
transaction every task of that workspace left with no CRM link
(FR-TASK-DATA-14).

## Visibility, and why there is no RLS policy

The backend uses the service-role key, which bypasses row-level security, and
no table since `010` has a browser grant. A policy keyed on `auth.uid()`
would protect nothing anyone can reach. So `tasks`, `task_links` and every
new task table have RLS **on with no policy**, `ALL` revoked from `anon` and
`authenticated`, and every task function's `EXECUTE` revoked from `public`,
`anon` and `authenticated` (plan CT-1).

Privacy is one backend function, `app/domain/tasks/visibility.py`, pure, over
two fact bundles: the `Viewer` (`services/tasks/viewer.load`: active
memberships, TVA role, every project the person is or was allocated to,
phase level) and the task. Every task route, every CRM route that returns or
changes a task, every task tool and `create_task` pass through it:

| Function | Decides |
|---|---|
| `sight` | `none`, `read_only`, `status_only` or `edit`. A CRM task: by CRM role, for active members only — creator and assignee get nothing more, and lose it when removed from the workspace. No workspace: creator and current assignee edit; a project task is read only to everyone else who can see the project (TP-02) |
| `can_see_project` | a TVA lead, manager or admin: every project; a TVA user: projects they are or were allocated to; a `crm_only` account: none. A project's lead is a label, not a permission |
| `project_field` | **CRM links win**: on a CRM task, a member who cannot see the project gets no project at all; on a project task, a creator or assignee who cannot see it gets its name only |
| `parent_field` | a parent the reader cannot see shows as `{"private": true}`, no id or title |
| `audience` | the "Visible to: …" sentence the panel and quick add show before saving |
| `history_visible` | rows written while the task had no workspace go only to its creator and to whoever was assignee at that row |

A task the caller may not see is answered **404** "No such task.", never 403.
`tests/test_task_privacy_sweep.py` builds its route list from `app.routes`
and its tool list from the MCP registry, and fails on any `/api/v1/tasks`
route, `task_*` tool, or listed task-reading CRM, TVA or admin route without
a fixture; ten kinds of account then try every fixture against a private and
a shared personal task.

The CRM side keeps its own invariant: every function of
`services/crm/store.py` that reads tasks takes `workspace_id` first and
filters on it, so a task with no workspace never reaches a CRM view, search,
export, dashboard or Today.

## Phase levels

Each phase is switched on per person (C6, TP-11):

- `profiles.tasks_level` (0–5, null = the default; 5 is `012`'s outcomes) and the
  `app_settings` row `tasks_default_level` (starts `0`, set with
  `update_setting`). Level *n* switches on phases 1 to *n*
  (`domain/tasks/rollout.level_for`).
- `api/tasks/deps.py` `TasksDep` (and `TasksDep2`–`4`) wraps
  `any_account`, so `crm_only` sellers pass, and answers 403 "Tasks are not
  switched on for you yet." below the route's phase. `test_crm_only_refused`
  asserts every route under `/api/v1/tasks` depends on one of them.
- A TVA admin sets a person's level on Admin → People or through
  `update_user` (`changes: {tasks_level}`), audited `user.tasks_level`.
- `GET /me` carries `tasks: {level}` for everyone; both shells show My Tasks
  and the quick-add box only at level 1 or more.
- Assigning a task with no workspace to someone below level 1 is refused
  "*Name* does not have My Tasks yet."

CRM task behaviour never reads the level: the migration applied to everyone
at once, and CRM tasks work for people with no phase switched on.

## Outcomes and sign-off (spec 012, S1)

Level 5 lets a person give a task they handed out an **outcome** (what done
looks like, 1–500 characters) and up to five **criteria** (checks, 1–200
characters each). Migration `077_task_outcomes.sql` adds `tasks.outcome`,
`tasks.criteria text[]` and `tasks.submitted_at`, with checks: criteria need
an outcome; `submitted_at` only on a Waiting task with an outcome; no outcome
on a task with a workspace (a CRM task, `tasks_outcome_no_workspace`).

- **Needs sign-off** is derived, never stored
  (`domain/tasks/outcomes.needs_sign_off`): an outcome, a creator who is not
  the assignee, and that creator's account still active.
- **Submitted** is `status = waiting` plus `submitted_at`, waiting on the
  creator. There is no fifth status. `POST /tasks/{id}/submit` (assignee) and
  `POST /tasks/{id}/send-back` (creator) take a `note`, kept as a
  `task_comments` row of kind `evidence` or `sent_back` in the same
  `task_apply` call. **Approve** is Done by the creator.
- **Done** on such a task is refused for anyone but the creator
  (`outcomes.done_refusal`, called from `complete_task` and `update_task`).
  Changing the status or Waiting on of a submitted task withdraws the
  submission; reassigning or handing it back is refused.
- Audit rows are labelled `task.submitted`, `task.approved` and
  `task.sent_back` through the op's `action`; the approver is that row's
  actor, so there is no `approved_by` column.
- The three messages (`submitted`, `approved`, `sent_back`) are enqueued by
  the service whatever the actor's level, through `tasks.send_notice`.
- Setting or changing an outcome needs level 5 and the creator
  (`outcomes.change_refusal`); removing one needs no level, so lowering a
  person's level never strands a task. Submit and Send back work at level 1.
- `TaskOut.sign_off` is `{needed, submitted_at, may: {set_outcome, submit,
  approve, send_back}}`; `GET /tasks/{id}` adds `sign_off_notes`, so a
  reader without phase 2 still sees the notes. 008's `may` is unchanged.

## The task agent follows up (spec 012, S2)

On a task that needs sign-off, the task agent asks the assignee how it is
going and tells the requester what waits on them, in one message a day.
It never changes a task: an answer is a `checkin` comment, written through
`task_apply` like any other.

**Who is followed** (`domain/tasks/outcomes.follows`, the one definition):
the setting `tasks_agent_followups` is `true`, the task's `follow` is true,
it needs sign-off, it is Open or Waiting, its requester is at level 5 and
its assignee is active. `TaskOut.sign_off` carries `follow` (the stored
switch), `following` (followed now) and `may.set_follow` (the requester, on
an open task that needs sign-off, while the setting is on). Only the
requester changes `follow` (`PATCH /tasks/{id}` `{follow}`, or `task_update`),
at any level; a CRM task cannot carry it. The next occurrence of a
recurring task copies it.

**The job.** `tasks.agent_tick` (`services/tasks/agent.tick`, default
queue) runs from beat at minute 23 of every hour. With the setting off it
returns at once. Otherwise it releases any day claimed more than 30 minutes
ago and never sent (its check-ins go with it), reads the followed tasks,
their check-ins and the people, and builds for each person:

- **Check-ins** on the tasks they are doing (`domain/tasks/agent.py`):
  overdue, due by the next working day, or no change for three working
  days. Not on a submitted task, not within three working days of the last
  check-in on it, not after two unanswered ones in a row or while an
  answered "more time" date is still ahead, and not to a person whose My
  Tasks is off (they could not answer).
- **Decisions** for the tasks they asked for: waiting for their sign-off,
  reported blocked, asked for more time, and no answer to two check-ins.
  Each answer is reported once (`told_send_id`), naming who answered.

The limits (FR-AGT-FOL-04): only between 10:00 and 17:00 in the person's
own zone, only on their working days (not a weekend, a holiday of their
location or a day of leave, pending and half days included; work from home
is a working day), and at most one message per person per local day. At
most 10 check-ins and 20 decisions go in a message, then "More are in the
portal." A task the person can no longer see is left out. One run stops
after 300 seconds and logs `out_of_time`; the next hour carries on.

**The two tables** (`078_task_agent_followups.sql`). `task_agent_sends` is
one row per person and local day, unique on both, claimed by
`task_agent_claim` before anything is sent, which also writes that day's
`task_followups` rows (one per check-in) and marks the decisions it will
report. A failed send deletes the claim, and its check-ins with it, so a
later hour tries again. Answers go through `task_followup_answer`, a
conditional update that lets a check-in be answered once
(`task_followup_unanswer` undoes it if the comment cannot be written).
Both tables are logs: RLS on with no policy, nothing granted to the
browser, the three functions for the service role only, no audit trigger.
Only check-ins whose message was sent count for any rule.

**The send path** (`notify.send_one`): Slack when the person has a Slack
account, else email, never both. `slack.post_dm` looks the person up by
email; only Slack's `users_not_found` falls through to email. A failed
lookup (rate limit, timeout, token) or a refused post (an `ok: false`
answer, or an HTTP error such as a 429 rate limit) sends nothing and
releases the day. A post whose answer was lost keeps the day claimed, so
nobody gets two in a day. Logs carry ids, channels and outcomes, never a
title, a note, a subject or an address. Links are
`{FRONTEND_URL}/tasks?task=<id>`, or `/crm?task=<id>` for a CRM-only person,
which the CRM landing page forwards to that workspace's My Tasks with the
task open.

**The Slack actions** (`api/slack.py`, the same `/slack/interactions`
route as the leave buttons). Each check-in has three buttons. *On track*
answers at once and posts a short confirmation to `response_url`.
*Blocked* and *Need more time* open a form (`views.open`); its submission
answers in Slack's own reply, with a refusal shown on the form's field. The
presser must be the Slack user the message went to, and that person must be
active, have My Tasks on and still be the task's assignee; the actor is
`TaskActor(kind="user", channel="slack")`, so the audit row's channel is
`slack`. CRM-only people are not refused. On the web the same answer is
`POST /tasks/{id}/checkin`; `GET /tasks/{id}` carries `checkin` only for
the person asked.

**The switch.** `tasks_agent_followups` takes `true` or `false` only
(`update_setting`; anything else is refused). It is read through
`store.switches()`, which fails closed: a stored `"true"` string or a read
failure is off. Off stops the next run and hides "Agent follows up"; answers
to messages already sent still work.

Known edges: a CRM-only person gets the default location's holidays
(they have no location); pending leave later rejected still kept that day
quiet; ordinary comments do not count as a change for "no change for three
working days", but a check-in answer does. If recording a sent message
fails twice (`task_agent_mark_failed`), the claim stays unsent and a run
30 minutes on may send that day again; a failed claim or record skips only
that person.

## Claude reads (spec 012, S3)

Claude does two things on tasks, both in the background and both only
suggestions: it **drafts** an outcome and up to five checks from a task's
title and notes (`tasks.body`) when the requester asks, and it **reads** a
submission's evidence note against each check. It never writes a task, and
never reads a private task (assignee is the creator) or a CRM task.

**The worker** (D14). The jobs are named `crm_ai.task_draft` and
`crm_ai.task_verdict` (`app/tasks/task_ai.py`), so the existing `crm_ai.*`
route sends them to the `crm-ai` queue on `worker-crm-ai`, the one process
with the Claude key. They take ids only and keep no result. Only
`services/tasks/ai.py` talks to Claude; nothing under `app/api` and not
`domain/tasks/service.py` imports it or the CRM's Claude modules
(`test_crm_ai_jobs.py` checks the imports). The service imports only
`services/tasks/ai_budget.py`, which has no Claude client.

**The wrapper** (`services/tasks/ai.call`) mirrors the CRM's `_call`: the
gate before each attempt; the system prompt is
`domain/tasks/ai_rules.PROMPT_RULES` plus the job's instruction; each part
of the task's own text is one quoted `<data>` block with phone numbers
removed; one structured-output call (`TaskDraftOutput` or
`TaskVerdictOutput`); an invalid answer is asked again once. Money and
links are not masked, because the answer goes only to people who already
see the task. No key → "Claude is not set up yet." with no usage row; a
timeout, a failed call or a second invalid answer → "Claude could not
answer this time."

**The budget** (`ai_budget.gate`). In order: `tasks_ai` must be on; the
price rates, shared with the CRM (`CRM_AI_INPUT_USD_PER_MTOK`,
`CRM_AI_OUTPUT_USD_PER_MTOK`), must be set; and this Asia/Kolkata month's
spend (`task_ai_spend`) must be under `tasks_ai_budget_usd`. It is checked
before each call, so one call can go over (as in 009). The tasks budget is
separate from the CRM's: task jobs write `task_ai_usage`, never
`crm_ai_usage`.

**The tables** (`079_task_ai.sql`). `task_ai_usage` is one row per
attempt: job, model, tokens, estimated cost and outcome, never text.
`task_drafts` holds a requester's draft (at most one `queued` per task and
requester, `task_drafts_one_queued`); `task_verdicts` holds one reading per
submission (unique on task and `submitted_at`). All three have RLS on with
no policy and nothing granted to the browser; `task_ai_spend` is for the
service role only. No audit trigger.

**Drafting.** `POST /tasks/{id}/draft-outcome` (`api/tasks/drafts.py`)
checks `ai_rules.draft_refusal` (the outcome rules, then private, then the
switch) and the gate, so a refusal is said at once; it then claims a queued
draft and, for a new one, queues the job (202 `{draft_id, status}`). Asking
again while one is queued returns the same draft. The web polls
`GET /tasks/{id}/draft-outcome/{draft_id}`, which answers only the person
who asked. A finished draft fills the form; nothing is saved until the
requester saves it. The job ends `skipped` without calling Claude if the
person who asked is no longer active or may no longer set the outcome at
level 5.

**Reading.** `submit_task`, when `tasks_ai` is on and the requester is
active at level 5, claims a `task_verdicts` row for that submission and
queues the job. The job re-checks before calling Claude: the submission is
still the current one, its evidence note is still there, the task has an
outcome, is not private, and the requester is still active at level 5;
otherwise it ends `skipped` and nothing is sent. `GET /tasks/{id}` carries
`verdict` (status, model, time, one result per check, error) while the
task is submitted and `tasks_ai` is on, for everyone who can see it.

**The sweep.** `tasks.ai_sweep` (default queue, beat every 30 minutes)
fails anything still queued after 30 minutes with "Claude did not answer in
time." and deletes drafts 24 hours after they were asked for. A job that
starts 27 minutes or more after it was queued ends the same way without
calling Claude, so the sweep never discards an answer already paid for; an
attempt cut short by the job's time limit is still one `timed_out` usage
row. If the reading cannot be queued, the submission still stands. Logs carry
ids, statuses and counts only.

**Sign-off notes are kept.** `DELETE /tasks/{id}/comments/{comment_id}`
refuses an `evidence` or `sent_back` comment, "A sign-off note cannot be
deleted." (FR-AGT-REV-11), so a reading always has its note.

**The settings.** `tasks_ai` takes `true` or `false` only;
`tasks_ai_budget_usd` an amount from 0 to 10000 US dollars, stored as text
with two decimals (`"25.00"` after the migration). Off hides "Draft with
Claude" and every reading; queued jobs then end `skipped`.

## The agent decides (spec 012, S4)

S4 lets the task agent approve one kind of task on its own, proposes tasks
for a goal, and adds the week to the daily message. Migration
`080_task_agent_approvals.sql` carries all of it; its header says how to
reverse it (rerun 053's `task_apply` and 078's `task_agent_claim`, then
drop what 080 added).

**The `agent` actor and its limits.** `TaskActor.kind` gains `agent`, and
`audit_log_actor_label_check` accepts it. The agent always acts for the
task's requester: the audit row's actor id is the requester, its label
`agent`, its action `task.auto_approved`, and `GET /tasks/{id}` gives each
history entry an `actor_kind` so the web shows "Task agent". 080's
`task_apply` (053's body, with only the widened gate and the agent block)
refuses an `agent` write with "No such task." (`CRM04`) unless it is:

- an update of a task with no workspace that the actor created, setting
  `status` to `done` and touching only `status`, `completed_at`,
  `submitted_at`, `accepted_at`, `waiting_on_id`, `waiting_on_text` and
  `recurrence_spawned` (what `complete_task` writes);
- for a recurring task, in the same call, the insert of the series' next
  occurrence, and of that occurrence's links, each naming its task by a
  `$ref:` to that insert.

A comment, a plain insert, a soft delete, another person's task, a CRM task
or any other column is refused. `_notices` skips the agent, as it skips the
import. If `complete_task` ever writes another column, the agent's approval
fails with `CRM04`, is logged, and the task waits for its requester.

**Routine.** `tasks.routine` (off by default; `tasks_routine_needs_outcome`
needs an outcome) is the requester's switch: `PATCH /tasks/{id}`
`{routine}` or `task_update`. Turning it on needs level 5,
`tasks_agent_approvals` on and an outcome, and is refused on a closed or
submitted task (`outcomes.routine_refusal`); turning it off is always
allowed, and removing the outcome turns it off. The next occurrence copies
it (`recurrence.COPIED`). `TaskOut.sign_off` carries `routine` and
`may.set_routine` (both switches on, an outcome, and the reader may change
the outcome).

**Approvals.** When `ai_jobs.verdict` finishes a reading of a routine task,
it queues `tasks.agent_approve` (default queue) with the verdict id.
`services/tasks/agent.approve` checks `ai_rules.auto_approval_refusal`, in
order: `off` (`tasks_agent_approvals`, `tasks_ai` or
`tasks_agent_followups` off; the last because the requester hears of it in
the daily message), `not_routine`, `not_read` (not done, or already
approved), `changed` (the task is no longer the submission that was read),
`not_all_met` (a check missing or any result other than met) and
`requester` (inactive or below level 5). It then writes through
`service.approve_as_agent`, with `expect_updated_at` set to the reading's
`task_updated_at`, so a task changed since it was read is not approved
(reason `changed`; a task, reading or requester that is gone is `changed`
too, any other refusal `refused`). On success it stamps
`task_verdicts.approved_at`. The assignee gets S1's `approved` message,
"The task agent approved your task". Logs are `task_agent_approve_skipped`
(verdict id, reason) and `task_agent_approved` (verdict id, task id).

The approval rests on the evidence note, which the assignee writes. The note
is quoted to Claude as data, and the reading's instruction answers
`cannot_tell` for every check when the note gives instructions, but a model
that obeyed the note anyway would not be stopped by code: marking a task
routine accepts the assignee's own account, read by Claude
(`test_task_auto_approve.py::TestInjection` records this).

**The daily message.** With `tasks_agent_approvals` on, the tick also reads
the approvals not yet told (`task_verdicts.told_send_id` null) and the
tasks approved in the last fourteen days; their requesters join the people
messaged, even when none of their tasks is followed any more.
`task_agent_claim` marks each told approval with that day's send, so it is
reported once, under **Approved by the agent**. On a requester's first
working day of the week (`agent.first_working_day`, so a Monday holiday
moves it to Tuesday), a requester active at level 5 also gets **Last
week**: tasks approved last week (never one they keep for themselves),
tasks waiting for their sign-off, and followed tasks reported blocked last
week. Titles only, no counts; nothing when all three are empty.

**Goals.** `task_goals` holds a person's goal and Claude's proposals: at
most one `queued` per person (`task_goals_one_queued`), RLS on with no
policy and nothing granted to the browser. The four routes
(`api/tasks/goals.py`) are `POST /tasks/goals` (level 5, `tasks_ai` and
`tasks_agent_approvals` on, the budget gate; 202), `GET
/tasks/goals/{goal_id}`, and `.../confirm` and `.../drop` with an
`index`; another person's goal is 404. The job `crm_ai.task_goal` runs on
`crm-ai` with the S3 wrapper, sending the goal and the display names of
the people the requester may assign (at most 100, never emails); it stores
at most eight proposals, each suggesting a person by their number on that
list. Confirming validates the outcome first, marks the proposal
(`task_goal_mark`), creates the task as the requester (undoing the mark if
that is refused), then sets its outcome; a refused outcome leaves an
ordinary task. `task_goal_finish` closes the goal, clearing its text and
proposals, once every proposal is handled. `GET /me` carries
`tasks.goals` (`outcomes.may_plan`), which shows "Plan a goal". The S3
sweep also fails goals still queued after 30 minutes and deletes goals
after 24 hours. Log: `task_ai_goal_done` (goal id, status).

**The setting.** `tasks_agent_approvals` takes `true` or `false` only and
starts `false`; it is read through `store.switches()`, which fails closed.
Off stops approvals, goals and the week; tasks already approved stay Done,
and Reopen undoes one.

## Phases 2 to 4

Each later phase is a set of routes behind `TasksDep2`–`4` on the same
write path; nothing below runs for someone below the phase.

- **Delegation (2, `052`).** `tasks.assigned_by` and `accepted_at` make a
  task "new" to its assignee until Accept. Hand back makes the creator the
  assignee and keeps the note as a `hand_back` comment in `task_comments`
  (written through `task_apply`, insert and soft delete only, carrying the
  task's workspace when written). Assigning, completing and handing back
  enqueue `tasks.send_notice` with ids only; `task_notice_sends` is claimed
  `ON CONFLICT DO NOTHING` before sending, so a retried job sends nothing
  twice.
- **Views and the brief (2).** Waiting on, Assigned by me and a TVA project's
  task panel are reads in `services/tasks/listing.py`, each row through the
  viewer filter. `GET /tasks/brief` (and `task_brief`) adds each
  workspace's sections from `services/crm/today.build`, read and never
  recomputed. Nothing is pushed (TP-08).
- **Day-log suggestions (3).** `timesheet_service.day_for` adds
  `suggestions` for the caller's own loggable day only; accept and ignore
  are screen state, and Save day is unchanged.
- **Recurrence (3, `053`).** Completing or cancelling a recurring task
  inserts its next occurrence in the same `task_apply` call
  (`domain/tasks/recurrence.py`, `python-dateutil`); the partial unique
  index `tasks_series_due` refuses a second one in a race.
- **Voice (4, `054`).** The audio sits in the private `task-voice` bucket
  until the `tasks.transcribe_voice` worker has sent it to Groq, and is
  deleted in a `finally`; `tasks.voice_sweep` (every 30 minutes) clears
  audio and transcripts older than 23 h 30 min. The transcript lives only in
  the caller's `voice_uploads` row, never in Celery's result backend or a
  log, and is cleared when the last candidate is handled. Candidates are
  split by fixed rules (`domain/tasks/voice_split.py`) and marked handled
  by `voice_candidate_mark`, one conditional update, so a candidate is
  confirmed once. A task candidate goes through `create_task` with source
  `voice`; an inbox candidate becomes an inbox item.
- **Inbox (4, `055`).** `inbox_items` belongs to its owner alone, admins
  included: `services/tasks/inbox.py` answers 404 for anyone else's item,
  and `task_apply` re-checks the owner. Make it a task builds the task from
  the item, any fields sent replacing only what they name, and creates it
  through `create_task` with the item's `processed_at` and `task_id` (with
  its `updated_at` as read) in the same `task_apply` call: both land or
  neither does.
  `task_id` is `ON DELETE SET NULL`; deleting the owner's profile removes
  the items, audited as the system by `048`'s `crm_audit_row`.
- **Weekly review (4, `055`).** `GET /tasks/review` is computed on read
  (`domain/tasks/review.py`): shown on the caller's Monday in their own zone
  unless `profiles.tasks_review_dismissed_week` holds this week's Monday.
  No job sends it.

## The 009 interface

`backend/app/domain/tasks/service.py` `create_task(actor, payload)`, with
`payload: TaskCreate` (`backend/app/schemas/tasks.py`) and
`actor: TaskActor(user, kind, channel, suggestion_id=None)`, is the one way
in for a new task. `POST /tasks`, quick add's save, the Life OS import and
`009`'s Review Queue all call it, so they get the same validation,
visibility and audit. `TaskActor.as_rpc()` puts `suggestion_id` into
`crm.actor` only when set, so a task made from an approved AI suggestion
says so in its audit rows. The shape is pinned character for character by
`tests/test_task_create_interface.py` and does not change.

## What changed in the CRM

Every place is changed or pinned by a test (plan §5.5):

- **Statuses**: `open`, `waiting`, `done`, `cancelled`. "Open" everywhere it
  meant "not done" — Today section 3, the Task overdue, Stale deal and Loose
  end flags, reminders, open-task lists, digests — now means open or
  waiting. The status select list's `todo` and `in_progress` are deactivated
  and kept for history; saved-view filters were rewritten (`047`).
- **Old keys as input**: `crm_create`, `crm_update`, `crm_list` and
  `GET /crm/tasks` still accept `todo` and `in_progress`, read as `open`;
  `status=open` returns open and waiting tasks.
- **Closed Lost** sets a deal's open and waiting tasks to `cancelled`, not
  `done`, so they never count in Dashboard Activity, which counts `done`
  only.
- **Bucket** is required on every open or waiting task; a missing one is
  filled by `rules.default_bucket` (Today when due today or earlier, else
  Later), including on reopen and in the Twenty importer, which maps To do and
  In progress to Open.
- **Fields**: Body is labelled Notes, Priority bucket is labelled Bucket;
  Priority, Tags, Parent, Waiting on and Source are new, and Priority and
  Source are view fields.
- **Removing a task's last CRM link** is refused through CRM routes, task
  routes and `task_update`, and again by the deferred check.
- The `crm_*` tools are the same tools; only their descriptions name the new
  statuses.

## Three things that are easy to get wrong

### 1. `crm.actor` is set inside the writer, and it has no workspace for a task

As for the CRM, `crm.actor` lasts for one transaction, so it must be set by
the function that writes (`task_apply` does). A task actor carries
`user_id`, `kind` and `channel` and never a `workspace_id`: the trigger takes
the workspace from the row, or for a link from its task. A migration or
script that writes `tasks` by hand must set the system actor in the same
statement batch (`scripts/simulations/tasks_load_5k.py` shows how), or the
write is refused for having no actor.

### 2. Audit rows written before the rename keep the old table names

The audit log is append-only, so rows written before `047` still say
`crm_tasks` and `crm_task_links`. Every reader of task history reads both
names: record timelines (`services/crm/store.OLD_NAMES`), the task panel's
history (`services/tasks/store.task_history`) and the presenters. A new
reader that filters on `target_table = 'tasks'` alone loses every task's
history before 008.

### 3. The TVA audit filters task tables by name, not only by workspace

`007` kept CRM rows out of the TVA audit page and `audit_log` with
`workspace_id IS NULL`. A personal task's rows have no workspace, so that
filter alone would let them through. `services/supabase.list_audit` also
leaves out every `target_table` in `TASK_AUDIT_TABLES`; a new task table
must be added there, and `tests/test_task_audit_exclusion.py` writes a
private task and checks neither reader shows it.

## Running it locally

As the CRM (`crm.md`, "Running it locally"). A person sees My Tasks only once
their level is raised: Admin → People → Tasks, or
`UPDATE profiles SET tasks_level = 1` on the local stack. The real-database
tests run under the shared lock with the reset first (plan §8.1); the
5,000-task timing check is
`uv run python scripts/simulations/tasks_load_5k.py` with the API running.
