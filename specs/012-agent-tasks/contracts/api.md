# Agent-Run Tasks — API Contract

Companion to [`../spec.md`](../spec.md). Slice S1 only. Everything not named
here is as `specs/008-tasks/contracts/api.md` has it.

## 0. Conventions

As `008`: every route is under `/api/v1/tasks`, runs on a phase guard, answers
errors as RFC 7807, 404 "No such task." for a task the caller cannot see, 422
for a rule, 403 for a role or a phase.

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
by the person who asked for it.

## 5. Messages

| Event | To | Subject |
|---|---|---|
| `submitted` | the requester | *Name* submitted your task for sign-off |
| `approved` | the assignee | *Name* approved your task |
| `sent_back` | the assignee | *Name* sent your task back |

Body: the title in quotes, "Their note is on the task." for `submitted` and
`sent_back`, and the link to My Tasks.

## 6. Frontend client — `frontend/lib/api/tasks.ts`, `task-types.ts`

`submitTask(id, note)`, `sendBackTask(id, note)`; `TaskOut`, `TaskPatch`,
`TaskDetail` and `TaskComment["kind"]` mirror §1 and §2.
