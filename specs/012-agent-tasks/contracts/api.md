# Agent-Run Tasks — API Contract

Companion to [`../spec.md`](../spec.md). §1 to §6 are slice S1 as built; §7 to
§9 are S2 to S4. Everything not named here is as
`specs/008-tasks/contracts/api.md` has it.

## 0. Conventions

As `008`: every route is under `/api/v1/tasks`, runs on a phase guard, answers
errors as RFC 7807, 404 "No such task." for a task the caller cannot see, 422
for a rule, 403 for a role or a phase. Every new route in S2 to S4 runs on
`TasksDep` (level 1); level 5 and the settings are read inside the rules,
never by a guard.

## 1. `TaskOut` — three new fields

```jsonc
{
  // …every field of 008's TaskOut…
  "outcome": "The site serves a valid certificate until December 2027",  // or null
  "criteria": ["Browser shows no warning", "Expiry date is in the ops calendar"],
  "sign_off": {
    "needed": true,              // FR-AGT-REV-01's "needs sign-off"
    "submitted_at": null,        // ISO time, or null
    "may": {                     // what THIS reader may do now
      "set_outcome": false,
      "submit": true,
      "approve": false,
      "send_back": false
    }
  }
}
```

`may` (008) is unchanged: `{edit, status_only, delete}`.

## 2. Routes that change

### `PATCH /tasks/{id}` (and the `task_update` tool)

Two more optional fields in `TaskPatch`:

| Field | Type | Meaning |
|---|---|---|
| `outcome` | string ≤ 500, or null | null or blank removes the outcome and its criteria |
| `criteria` | list of ≤ 5 strings, each ≤ 200, or null | null removes them |

Refusals when either changes (FR-AGT-OUT-02, -03):

| Status | Detail |
|---|---|
| 422 | A CRM task cannot carry an outcome yet. |
| 403 | Only the person who asked for this task can set its outcome. |
| 403 | Outcomes are not switched on for you yet. |
| 422 | This task is closed. |
| 422 | Send this task back before changing its outcome. |
| 422 | Criteria need an outcome. / A criterion cannot be empty. / A criterion can be at most 200 characters. |
| 422 | An outcome over 500 characters or a sixth criterion is refused by the request model before these rules run ("An outcome can be at most 500 characters.", "A task can have at most 5 criteria." are the rules' own sentences for other callers). |

The 403s for level 5 apply to setting or changing an outcome; its requester may remove it at any level.

Other new refusals:

| When | Status | Detail |
|---|---|---|
| `status: "done"` on a task that needs sign-off, by anyone but its requester | 422 | This task has an outcome. Submit it for sign-off instead. |
| `assignee_id` changed while submitted | 422 | This task is waiting for sign-off. |

A change of `status`, `waiting_on_id` or `waiting_on_text` on a submitted task
clears `submitted_at`. The requester's `status: "done"` approves: audited
`task.approved`, and the assignee is told.

### `POST /tasks/{id}/complete` (and `task_complete`)

422 "This task has an outcome. Submit it for sign-off instead." for anyone but
the requester of a task that needs sign-off. For the requester it approves.

### `POST /tasks/{id}/links`

422 "Remove the outcome before linking a CRM record." for a CRM record on a
task that has an outcome. A project link is unaffected.

### `POST /tasks/{id}/hand-back`

422 "This task is waiting for sign-off." while submitted.

### `GET /tasks/{id}`

One more field beside `subtasks` and `history`:

```jsonc
"sign_off_notes": [
  { "id": "…", "author": {"id": "…", "name": "Deepika"},
    "body": "Renewed, expires 3 Dec 2027.", "kind": "evidence",
    "created_at": "…", "may_delete": false }
]
```

The task's comments of kind `evidence` and `sent_back`, oldest first
(FR-AGT-REV-10).

### `GET /tasks/{id}/comments`

`kind` may also be `evidence` or `sent_back`.

### `PATCH /admin/users/{id}`, `PUT /admin/settings/tasks_default_level`

`tasks_level` and the default accept 0 to 5. The refusal reads
"tasks_default_level must be a whole number from 0 to 5."

## 3. New routes — `backend/app/api/tasks/signoff.py`

Both on the level-1 guard (FR-AGT-REV-08), body `{"note": "…"}` of 1 to 2,000
characters, answer `TaskOut`.

### `POST /tasks/{id}/submit`

The assignee submits for sign-off (FR-AGT-REV-02).

| Status | Detail |
|---|---|
| 404 | No such task. |
| 403 | Only the person this task is assigned to can do that. |
| 422 | This task is closed. |
| 422 | This task needs no sign-off; mark it done. |
| 422 | This task is already waiting for sign-off. |

### `POST /tasks/{id}/send-back`

The requester sends a submitted task back (FR-AGT-REV-05).

| Status | Detail |
|---|---|
| 404 | No such task. |
| 403 | Only the person who asked for this task can do that. |
| 422 | This task is not waiting for sign-off. |

## 4. MCP — `backend/app/mcp/tasks.py`

No new tool in S1 (D11). `task_update`'s description names `outcome` and
`criteria`; `task_complete`'s says a task with an outcome is marked done only
by the person who asked for it. S2 adds two tools (§7.6).

## 5. Messages

| Event | To | Subject |
|---|---|---|
| `submitted` | the requester | *Name* submitted your task for sign-off |
| `approved` | the assignee | *Name* approved your task |
| `sent_back` | the assignee | *Name* sent your task back |

Body: the title in quotes, "Their note is on the task." for `submitted` and
`sent_back`, and the link to My Tasks. From S2, *Name* is fixed when the
message is queued (FR-AGT-MSG-04, §7.7); from S4 it is "The task agent" for an
agent's approval.

## 6. Frontend client — `frontend/lib/api/tasks.ts`, `task-types.ts`

`submitTask(id, note)`, `sendBackTask(id, note)`; `TaskOut`, `TaskPatch`,
`TaskDetail` and `TaskComment["kind"]` mirror §1 and §2.

---

## 7. S2 — the agent follows up

### 7.1 `TaskOut.sign_off` — two more fields

```jsonc
"sign_off": {
  "needed": true,
  "submitted_at": null,
  "follow": true,             // the stored "Agent follows up" switch (the checkbox)
  "following": true,          // FR-AGT-FOL-01: the agent follows this task now
  "may": {
    "set_outcome": false, "submit": true, "approve": false, "send_back": false,
    "set_follow": false       // the reader may turn "Agent follows up" on or off now
  }
}
```

`follow` = the task's stored switch, whatever the settings and levels.
`following` = `tasks_agent_followups` on, `follow` true, needs sign-off,
Open or Waiting, requester at level 5. `may.set_follow` = `tasks_agent_followups`
on, the reader is the requester, the task needs sign-off and is Open or
Waiting.

### 7.2 `PATCH /tasks/{id}` — `follow`

| Field | Type | Meaning |
|---|---|---|
| `follow` | boolean, or omitted | "Agent follows up" (FR-AGT-FOL-10) |

| Status | Detail |
|---|---|
| 422 | A CRM task cannot carry an outcome yet. |
| 403 | Only the person who asked for this task can change whether the agent follows it. |

`follow: null`, or `follow` absent, changes nothing.

### 7.3 `GET /tasks/{id}` — `checkin`

```jsonc
"checkin": {                       // or null
  "id": "…",                       // the task_followups id
  "asked_at": "2026-12-02T05:00:00+00:00",
  "rule": "due_soon",              // overdue | due_soon | untouched
  "why": "Due soon"                // agent.RULE_LABEL[rule]: Overdue | Due soon | No change for three working days
}
```

Set only for the person it was asked of, while it is unanswered, its
message was sent, the task is Open or Waiting and that person is still its
assignee: the latest such check-in.

### 7.4 `POST /tasks/{id}/checkin` — `backend/app/api/tasks/agent.py` (new)

Answers the reader's open check-in on this task (FR-AGT-FOL-11). Body
`TaskCheckinIn`, `extra="forbid"`, `str_strip_whitespace`:

```jsonc
{ "answer": "more_time",          // on_track | blocked | more_time
  "note": "Waiting on the vendor's invoice",   // ≤ 500; required for blocked
  "due_on": "2026-12-12" }        // required for more_time, else must be absent or null
```

Answers `TaskOut` (the task is unchanged; the answer is a `checkin` comment).
It answers only the reader's own check-in, so a reader who can see the task
but has none (anyone else, or a former assignee) gets 422 "There is no
check-in to answer on this task."; "Only the person this check-in was sent
to can answer it." cannot arise here.

| Status | Detail |
|---|---|
| 404 | No such task. |
| 422 | There is no check-in to answer on this task. |
| 422 | This task is closed. |
| 422 | This check-in has already been answered. |
| 422 | Say what is in the way. |
| 422 | Pick the date you need. |
| 422 | Pick a date after today. |
| 422 | Pick a date within 90 days. |

The comment's body: `On track.` / `Blocked: <note>` /
`Needs more time, until 12 Dec 2026.` or `Needs more time, until 12 Dec 2026: <note>`.

### 7.5 Slack — `POST /api/v1/slack/interactions` (same route)

The agent's DM, block by block (`domain/tasks/agent_text.py`):

```jsonc
[
  {"type": "section", "text": {"type": "mrkdwn",
    "text": "*From the portal's task agent*"}},
  // per task due a check-in (at most 10):
  {"type": "section", "block_id": "task:<task_id>", "text": {"type": "mrkdwn",
    "text": "*<https://…/tasks?task=<task_id>|Renew the SSL certificate>*\nOutcome: The site serves…\n_Due tomorrow_"}},
  {"type": "actions", "block_id": "task_checkin:<followup_id>", "elements": [
    {"type": "button", "action_id": "task_checkin_on_track", "style": "primary",
     "text": {"type": "plain_text", "text": "On track"}, "value": "<followup_id>"},
    {"type": "button", "action_id": "task_checkin_blocked",
     "text": {"type": "plain_text", "text": "Blocked"}, "value": "<followup_id>"},
    {"type": "button", "action_id": "task_checkin_more_time",
     "text": {"type": "plain_text", "text": "Need more time"}, "value": "<followup_id>"}]},
  // the requester's decisions, one section per heading that has items (at most 20 items in all):
  {"type": "section", "text": {"type": "mrkdwn",
    "text": "*Waiting for your sign-off*\n• <https://…/tasks?task=…|Title> — Deepika, submitted 1 Dec"}},
  // headings: Waiting for your sign-off | Reported blocked | Asked for more time | No answer to two check-ins
  //           | (S4) Approved by the agent | (S4) Last week
  {"type": "context", "elements": [{"type": "mrkdwn",
    "text": "To stop check-ins on a task, the person who asked for it turns off “Agent follows up” on the task."}]}
]
```

Message `text` (the notification fallback) and the email's subject: "Your
tasks today, from the task agent". Links are `{FRONTEND_URL}/tasks?task=<id>`,
or `{FRONTEND_URL}/crm?task=<id>` for a `crm_only` person, which the CRM's
landing page forwards to `/crm/<last workspace key>/my-tasks?task=<id>`. Titles and notes are escaped for mrkdwn
(`&`, `<`, `>`); an outcome, and on Slack a decision's note, is cut at 300
characters (as built: so one item stays inside Slack's 3,000-character
section). Over the caps, the last
line of the part reads "More are in the portal." No link is a URL button
(Slack would post an interaction for it).

**Button press** (`payload.type == "block_actions"`, `action_id` one of the
three, `value` the followup id):

| `action_id` | The route does | Answers Slack |
|---|---|---|
| `task_checkin_on_track` | checks the presser (FR-AGT-FOL-12), answers `on_track` | `{}` at once; posts "Noted: on track. Thank you." (or the refusal sentence) to `payload.response_url` as an ephemeral message after the response |
| `task_checkin_blocked` | `views.open` with `payload.trigger_id` and the *Blocked* form | `{}` |
| `task_checkin_more_time` | `views.open` with the *Need more time* form | `{}` |

**The forms** (`views.open`; `callback_id` `task_checkin_form`;
`private_metadata` `{"followup_id": "…", "answer": "blocked" | "more_time"}`):

```jsonc
// Blocked
{"type": "modal", "callback_id": "task_checkin_form",
 "private_metadata": "{\"followup_id\":\"…\",\"answer\":\"blocked\"}",
 "title": {"type": "plain_text", "text": "Blocked"},
 "submit": {"type": "plain_text", "text": "Send"},
 "close": {"type": "plain_text", "text": "Cancel"},
 "blocks": [
   {"type": "input", "block_id": "note",
    "label": {"type": "plain_text", "text": "What is in the way?"},
    "element": {"type": "plain_text_input", "action_id": "note_input",
                "multiline": true, "max_length": 500}}]}
// Need more time: title "Need more time"; blocks
//   {"type": "input", "block_id": "due_on", "label": "The date you need",
//    "element": {"type": "datepicker", "action_id": "due_on_input"}},
//   {"type": "input", "block_id": "note", "optional": true, "label": "Anything to add?",
//    "element": {"type": "plain_text_input", "action_id": "note_input", "multiline": true, "max_length": 500}}
```

**Form submitted** (`payload.type == "view_submission"`,
`payload.view.callback_id == "task_checkin_form"`): the note is
`view.state.values.note.note_input.value`, the date
`view.state.values.due_on.due_on_input.selected_date`. Success answers
`{"response_action": "clear"}`. A refusal answers
`{"response_action": "errors", "errors": {"<block>": "<sentence>"}}` with
`<block>` = `due_on` for a date sentence on the *Need more time* form, else
`note`. Any other `callback_id` is 400 "Unrecognised Slack action.".

**Who pressed** (FR-AGT-FOL-12): the followup must exist (else "This
check-in no longer exists.") and its message must have gone to
`payload.user.id` (`task_agent_sends.slack_user_id`), else "This check-in was
sent to someone else." The actor is the followup's person, active, with My
Tasks on (else "That Slack account is not linked to an active portal user." /
"Tasks are not switched on for you yet."), as `TaskActor(kind="user",
channel="slack")`, and must still be the task's assignee (else "There is no
check-in to answer on this task."). `users.info` is not called; `crm_only`
people are not refused. On a button these sentences go to `response_url`; on
a form they come back as `{"response_action": "errors", "errors": {"note":
"<sentence>"}}`, never as an HTTP error. The booking actions are unchanged.

### 7.6 MCP — two new tools

| Tool | Annotations | Call | Description opens with |
|---|---|---|---|
| `task_submit(task_id, note)` | WRITE | `POST /tasks/{id}/submit` `{"note": note}` | `ANYONE WITH MY TASKS SWITCHED ON, ON A TASK ASSIGNED TO THEM.` |
| `task_send_back(task_id, note)` | WRITE | `POST /tasks/{id}/send-back` `{"note": note}` | `ANYONE WITH MY TASKS SWITCHED ON, ON A TASK THEY ASKED FOR.` |

`task_submit`'s description: "Submits a task that has an outcome for sign-off
by the person who asked for it, with a note of 1 to 2,000 characters saying
what was done and where to see it. The task then waits on that person.
CONFIRM FIRST: say which task and the note, and get a yes." `task_send_back`'s:
"Sends a task that is waiting for your sign-off back to the person doing it,
with a note of 1 to 2,000 characters saying what is still missing. The task
is Open again. CONFIRM FIRST: say which task and the note, and get a yes."
Both refuse as the routes do. `task_update`'s description adds `follow`
("whether the task agent follows up the task; only the person who asked for
it changes it") to the fields `changes` may hold, and from S4 `routine`;
`task_complete`'s says the assignee of such a task submits it with
`task_submit`. `update_setting`'s description adds:
"`tasks_agent_followups`, `tasks_ai` and `tasks_agent_approvals` take true or
false; `tasks_ai_budget_usd` takes an amount from 0 to 10000."

### 7.7 Messages (FR-AGT-MSG-04)

`tasks.send_notice(task_id, event, recipient_id, occurred_at, by=None)`: `by`
is the profile id of the person who acted, or `"agent"` (S4), for all six
events (`assigned`, `completed`, `handed_back`, `submitted`, `approved`,
`sent_back`); it is passed as a keyword, and only when known. Subjects name
`by` ("The task agent" for `"agent"`); with `by` absent (a job queued before
S2) they name whom S1 named: the task's `updated_by`, or its `assigned_by`
for `assigned` and `handed_back`. The worker is deployed before the API, so
no S1 worker receives `by`.

### 7.8 Frontend client

`answerCheckin(id, {answer, note?, due_on?}) → TaskOut`
(`POST /tasks/{id}/checkin`); `TaskSignOff` gains `follow`, `following` and
`may.set_follow`; `TaskPatch` gains `follow?: boolean`; `TaskDetail` gains
`checkin: TaskCheckin | null`; `TaskComment["kind"]` gains `"checkin"`.

---

## 8. S3 — Claude reads

### 8.1 `TaskOut.sign_off.may.draft`

True when `tasks_ai` is on, the reader may set the outcome
(`change_refusal` is none) and the task is not private.

### 8.2 `GET /tasks/{id}` — `verdict`

```jsonc
"verdict": {                        // or null
  "status": "done",                 // queued | done | failed | skipped
  "model": "claude-sonnet-5-5",     // null unless done
  "generated_at": "…",              // null unless done
  "results": [                      // [] unless done; one per check, in order
    {"criterion": "Browser shows no warning", "result": "met", "label": "Met",
     "reason": "The note says the renewed certificate is live."}],
  "error": null                     // the FR-AGT-AI-06 sentence when failed or skipped
}
```

Set while the task is submitted, `tasks_ai` is on and a reading of that
submission exists, for everyone who can see the task (FR-AGT-AI-06). `criterion` is the outcome itself when the task
has no criteria.

### 8.3 `POST /tasks/{id}/draft-outcome` — `backend/app/api/tasks/drafts.py` (new)

No body. **202** `{"draft_id": "…", "status": "queued"}`. While a draft of
this task for this person is still queued, the same answer names that draft
and nothing more is queued (FR-AGT-AI-01).

| Status | Detail (in this order) |
|---|---|
| 404 | No such task. |
| 422 | A CRM task cannot carry an outcome yet. |
| 403 | Only the person who asked for this task can set its outcome. |
| 403 | Outcomes are not switched on for you yet. |
| 422 | This task is closed. |
| 422 | Send this task back before changing its outcome. |
| 422 | Claude does not read a task you keep for yourself. |
| 403 | Claude is not switched on for tasks. |
| 422 | Claude's prices are not set up yet. |
| 422 | This month's tasks AI budget is spent; sign-off works without it. |

### 8.4 `GET /tasks/{id}/draft-outcome/{draft_id}`

```jsonc
{ "status": "done",               // queued | done | failed | skipped
  "outcome": "…", "criteria": ["…"],
  "error": null }
```

404 "No such task." for a task the caller cannot see; 404 "No such draft." for
a draft of another task or another person.

### 8.5 `DELETE /tasks/{id}/comments/{comment_id}`

422 "A sign-off note cannot be deleted." for a comment of kind `evidence` or
`sent_back` (FR-AGT-REV-11), after the 404 and before the author check.

### 8.6 Celery (ids only, `ignore_result=True`)

| Task | Queue | Arguments |
|---|---|---|
| `crm_ai.task_draft` | `crm-ai` | `draft_id` |
| `crm_ai.task_verdict` | `crm-ai` | `verdict_id` |
| `tasks.ai_sweep` | default | none |

### 8.7 Model answers (`backend/app/schemas/tasks.py`)

```python
class TaskDraftOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(min_length=1, max_length=500)
    criteria: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(max_length=5)

class TaskVerdictItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int = Field(ge=0, le=4)
    result: Literal["met", "not_met", "cannot_tell"]
    reason: str = Field(min_length=1, max_length=200)

class TaskVerdictOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    results: list[TaskVerdictItem] = Field(min_length=1, max_length=5)
```

A verdict whose indexes are not exactly `0 … n-1` for `n` checks is an
invalid answer (retried once, then `failed`).

### 8.8 Frontend client

`draftOutcome(id) → {draft_id, status}`, `getDraft(id, draftId) → TaskDraft`;
`TaskSignOff.may.draft`; `TaskDetail.verdict: TaskVerdict | null`.

---

## 9. S4 — the agent decides

### 9.1 `TaskOut.sign_off` — `routine`, `may.set_routine`

```jsonc
"sign_off": { "…": "…", "routine": false,
  "may": { "…": "…", "set_routine": false } }
```

`may.set_routine` = `tasks_agent_approvals` and `tasks_ai` on, the task has an
outcome, and `change_refusal` is none for the reader (so: the requester, at
level 5, Open or Waiting, not submitted); or the task is routine, has no
workspace and the reader is its requester, whatever the level, switches or
state, so they can always turn it off (FR-AGT-AUTO-05).

### 9.2 `PATCH /tasks/{id}` — `routine`

| Field | Type | Meaning |
|---|---|---|
| `routine` | boolean, or omitted | FR-AGT-AUTO-05 |

| When | Status | Detail |
|---|---|---|
| a CRM task | 422 | A CRM task cannot carry an outcome yet. |
| not the requester | 403 | Only the person who asked for this task can set its outcome. |
| turning on below level 5 | 403 | Outcomes are not switched on for you yet. |
| turning on with `tasks_agent_approvals` off | 403 | The agent's approvals are not switched on. |
| turning on without an outcome (as stored or as sent) | 422 | Give this task an outcome before marking it routine. |
| turning on while closed / submitted | 422 | This task is closed. / Send this task back before changing its outcome. |

A change that removes the outcome also writes `routine: false`.

### 9.3 `GET /tasks/{id}` — history `actor_kind`

Each `history` entry gains `"actor_kind"`: the audit row's `actor_label`
(`user`, `system`, `import`, `sync`, `agent`, or null; `sync` is already
allowed by `audit_log_actor_label_check`). The web shows "Task agent" for
`agent`.

### 9.4 `GET /me` — `tasks.goals`

```jsonc
"tasks": { "level": 5, "goals": true }
```

`goals` = level 5, `tasks_ai` and `tasks_agent_approvals` on
(`outcomes.may_plan`). Both shells' `/me` shapes carry it.

### 9.5 Goals — `backend/app/api/tasks/goals.py` (new)

| Route | Body | Answer |
|---|---|---|
| `POST /tasks/goals` | `{"goal": "…"}` (1–1000) | **202** `{"goal_id": "…", "status": "queued"}` |
| `GET /tasks/goals/{goal_id}` | — | `{"status", "candidates": [{"index", "title", "outcome", "criteria", "assignee": {"id", "name"} \| null, "handled"}], "error"}` |
| `POST /tasks/goals/{goal_id}/confirm` | `{"index": 0, "draft": {"title", "outcome", "criteria", "assignee_id", "due_on"}?}` | `TaskOut` of the new task |
| `POST /tasks/goals/{goal_id}/drop` | `{"index": 0}` | `{"dropped": true}` |

Refusals:

| Route | Status | Detail |
|---|---|---|
| create | 403 | Outcomes are not switched on for you yet. |
| create | 403 | Planning with the agent is not switched on. |
| create | 422 | Claude's prices are not set up yet. / This month's tasks AI budget is spent; sign-off works without it. |
| create | 422 | Your last goal is still being read; try again in a minute. |
| read, confirm, drop | 404 | No such goal. (another person's, or deleted) |
| confirm, drop | 422 | That proposal was already handled. |
| confirm, drop | 422 | No such proposal. (an index not in the list) |
| confirm, drop | 422 | The proposals are not ready yet. (status not `ready`) |
| confirm | as `POST /tasks` and `PATCH /tasks/{id}` | the create and outcome refusals |

`draft.assignee_id` null means the requester; `draft` absent confirms the
proposal as Claude wrote it. `GET` while `queued` answers `candidates: []`.
When creating the task is refused, the proposal stays unhandled and can be
confirmed again; the goal closes (its text and proposals cleared) once every
proposal is confirmed or dropped.

### 9.6 Celery

| Task | Queue | Arguments |
|---|---|---|
| `crm_ai.task_goal` | `crm-ai` | `goal_id` |
| `tasks.agent_approve` | default | `verdict_id` |

### 9.7 Model answer

```python
class TaskGoalItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    outcome: str = Field(min_length=1, max_length=500)
    criteria: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(max_length=5)
    assignee: int | None = Field(default=None, ge=1)   # a number from the people list

class TaskGoalOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tasks: list[TaskGoalItem] = Field(min_length=1, max_length=8)
```

### 9.8 Messages

`tasks.send_notice(…, by="agent")` for the agent's approval: subject "The
task agent approved your task". The requester's daily message gains
**Approved by the agent** (also for a requester none of whose tasks is
followed any more) and, for a requester at level 5 on their first working
day of the week, **Last week** (approved / waiting for you / reported
blocked), by title, never a task they keep for themselves, and left out
when all three are empty.

### 9.9 Frontend client

`createGoal(goal)`, `getGoal(goalId)`, `confirmGoalCandidate(goalId, index, draft?)`,
`dropGoalCandidate(goalId, index)`; `TaskSignOff.routine`,
`may.set_routine`; `TaskPatch.routine`; `TaskHistoryEntry.actor_kind`;
`MeBase.tasks.goals`.
