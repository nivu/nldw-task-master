# Agent-Run Tasks — Plan

| | |
|---|---|
| **Feature** | `012-agent-tasks` |
| **Branch** | `012-agent-tasks`, from `main` at `6fce920` |
| **Date** | 30 November 2026 |
| **Spec** | [`spec.md`](spec.md) (operative); [`source.md`](source.md) (owner's request, behaviour only) |
| **Companions** | [`data-model.md`](data-model.md), [`contracts/api.md`](contracts/api.md), [`tasks.md`](tasks.md) |
| **Builds on** | `008-tasks` as built (`domain/tasks/service.py`, `visibility.py`, `delegation.py`, `services/tasks/notices.py`, `present.py`, migrations 047–055); `009-crm-intelligence` as built, from S3 |
| **Constitution** | v1.3.0 |

This is the HOW for `spec.md`. Where this file and the spec disagree, the spec
wins and this file is wrong. FR, NFR and D ids are the spec's. It plans slice
**S1** in full and S2 to S4 in outline: those wait for the owner's decisions
(spec §12) and get their own plan revision.

---

## 1. Summary

S1 adds three columns to `tasks`, two comment kinds, three message events and
one more value of the per-person level. It adds no table, service, queue,
dependency or database function that writes. Every write still goes through
`task_apply`; every read still passes `visibility.sight`.

The rule "a task that needs sign-off is marked Done only by its requester" is
one pure function, `domain/tasks/outcomes.done_refusal`, called by the two
places a task with no workspace becomes Done (`service.update_task`,
`service.complete_task`). CRM tasks carry no outcome (D7), so the CRM's own
task routes are not touched.

## 2. Technical context

- Python 3.11, FastAPI, pydantic v2; Postgres through `task_apply` (053).
- TypeScript, Next.js App Router; every call through `backendFetch`.
- Tests: pytest on the fakes (`tests/tasks_fake.py`, `tests/crm_fake.py`);
  database tests under `tests/db/`, run with `CRM_DB_TESTS=1`.
- No model call, no new environment variable, no new Celery task in S1.

## 3. Constitution check

| Question | S1 | S2 to S4 |
|---|---|---|
| 1. Does it serve a journey? | Yes: the Employee's Journey (a task handed to her) and the Admin's (the owner hands out and signs off). | Yes, but the Employee's Journey text must change first (spec FR-AGT-CHG-09). |
| 2. Security-First and Clear Boundaries? | Yes. No new table; who sees a task is unchanged; both new routes are in the privacy sweep; rules live in the backend, the web only shows what `sign_off.may` allows. | S2 adds an actor with no account and inbound Slack buttons; S3 sends task text to a model. Each needs its own check. |
| 3. Data Integrity? | Yes. One numbered, reversible migration; each sign-off step is one transactional `task_apply` call. | To be checked per slice. |

## 4. Complexity tracking

| Item | Why | Simpler alternative rejected because |
|---|---|---|
| **S1: none.** | | |
| S2 (proposed): a pushed message and an `agent` actor conflict with the constitution's Employee's Journey as read with `008` TP-08. | The owner's request is that follow-up happens "without my intervention". | Not building S2 leaves the owner doing the chasing. **This exception has not been reviewed.** It needs the owner's explicit agreement and the amendment in FR-AGT-CHG-09 before S2 is planned. |
| S4 (proposed): the agent approving conflicts with `009` P-1. | The source says "reviewed, approved and accepted by agents". | Keeping P-1 whole means the owner signs off every routine task. **Not reviewed.** |

## 5. Architecture — S1

### 5.1 Data

Migration `077_task_outcomes.sql` (data-model §1). `task_apply` writes any
column of `tasks`, so it is not replaced. No new foreign key to `profiles`, so
`crm_audit_row` is not replaced either: the person who approved or sent back
is the audit row's actor and the comment's author.

### 5.2 Rules — `backend/app/domain/tasks/outcomes.py` (new, pure)

| Function | Rule |
|---|---|
| `clean(outcome, criteria)` | Trim; an empty outcome is none; no outcome means no criteria; at most five criteria of 1 to 200 characters; `ValueError` with a sentence safe to show. |
| `needs_sign_off(task, requester_active)` | Has an outcome, has a creator who is not the assignee, creator active (FR-AGT-REV-07). |
| `change_refusal(task, actor_id, level)` | FR-AGT-OUT-02, -03 as `(status, sentence)` or `None`. |
| `done_refusal(task, actor_id, requester_active)` | FR-AGT-REV-01. |
| `submit_refusal(...)`, `send_back_refusal(...)` | FR-AGT-REV-03, -05. |
| `state(task, viewer_id, level, requester_active)` | The `sign_off` block of `TaskOut` (FR-AGT-REV-09). |

### 5.3 Service — `backend/app/domain/tasks/service.py`

- `update_task`: accepts `outcome` and `criteria`; checks `change_refusal`
  only when they change (the file's "only what changes is checked" rule);
  refuses a change of assignee while submitted; clears `submitted_at` when
  status or Waiting on changes; calls `done_refusal` when the status becomes
  Done; labels an approval `task.approved` and tells the assignee.
- `complete_task`: `done_refusal`, the label and the message, as above.
- `add_link`: refuses a CRM link on a task with an outcome (FR-AGT-OUT-03).
- `hand_back`: refused while submitted (FR-AGT-REV-06).
- `submit_task`, `send_back` (new): one `task_apply` call each, the comment
  first and then the task, as `hand_back` does.

### 5.4 Messages — `backend/app/services/tasks/notices.py`

Three events, `submitted`, `approved`, `sent_back`, enqueued by the service
directly (not through `after_write`, whose phase-2 gate does not apply:
FR-AGT-MSG-02). `send`, the sent marker and the Celery job are reused as they
are.

### 5.5 Routes — `backend/app/api/tasks/signoff.py` (new)

`POST /tasks/{id}/submit` and `POST /tasks/{id}/send-back`, both on `TasksDep`
(level 1, FR-AGT-REV-08) with `TaskNoteIn`. Listed in `ROUTERS` before
`tasks.router`. Setting an outcome and approving use the existing
`PATCH /tasks/{id}` and `POST /tasks/{id}/complete`.

### 5.6 Level 5

The range 0 to 5 in: the migration's check, `schemas/__init__.py`
(`UserUpdate.tasks_level`), `api/admin.py` (`tasks_default_level`), the Admin
page's select. Level 5 is read in one place, `outcomes.change_refusal`; there
is no `TasksDep5`, because no route belongs to level 5 alone.

### 5.7 Web

`TaskPanel` gains an Outcome block shown when the task has an outcome or the
reader may set one (`sign_off.may.set_outcome`), so it needs no new prop and
appears nowhere for a CRM task. `TaskRow` replaces the Done tick with a
**Submit** button that opens the panel when the reader may not approve.

## 6. Requirement → code (S1)

| Requirement | Code | Test |
|---|---|---|
| FR-AGT-OUT-01, -02, -03 | `outcomes.clean`, `change_refusal`; `service.update_task`, `add_link`; migration checks | `test_task_outcomes.py`, `test_task_signoff_routes.py::TestSettingAnOutcome`, `db/test_task_outcomes_db.py` |
| FR-AGT-OUT-04 | `present.present` | `TestSettingAnOutcome` |
| FR-AGT-OUT-05 | `recurrence.COPIED` | `TestRecurring` |
| FR-AGT-OUT-06 | `schemas/tasks.TaskPatch`; `mcp/tasks.task_update` text | `test_task_create_interface.py` (unchanged pin) |
| FR-AGT-REV-01, -04, -07 | `outcomes.done_refusal`; `service.complete_task`, `update_task` | `TestDone` |
| FR-AGT-REV-02, -03, -08 | `service.submit_task` | `TestSubmit` |
| FR-AGT-REV-05, -06 | `service.send_back`, `update_task`, `hand_back` | `TestSendBack`, `TestWhileSubmitted` |
| FR-AGT-REV-09, -10 | `outcomes.state`, `present.present`, `listing.detail` | `TestSettingAnOutcome`, `TestSubmit` |
| FR-AGT-MSG-01 to -03 | `notices._text`, service enqueues | `TestMessages` |
| FR-AGT-ROLL-01 | migration, `schemas`, `admin.py`, Admin page | `test_task_rollout.py` |
| NFR-AGT-03 | `test_task_privacy_sweep.py` fixtures | the sweep |

## 7. Project structure (S1)

```text
supabase/migrations/077_task_outcomes.sql          new
backend/app/domain/tasks/outcomes.py               new
backend/app/domain/tasks/service.py                changed
backend/app/domain/tasks/recurrence.py             changed (COPIED)
backend/app/services/tasks/present.py              changed
backend/app/services/tasks/listing.py              changed (detail)
backend/app/services/tasks/notices.py              changed (_text)
backend/app/api/tasks/signoff.py                   new
backend/app/api/tasks/__init__.py                  changed (ROUTERS)
backend/app/schemas/tasks.py                       changed (TaskPatch)
backend/app/schemas/__init__.py, api/admin.py      changed (0–5)
backend/app/mcp/tasks.py                           changed (tool text)
backend/tests/…                                    new and changed
frontend/lib/api/task-types.ts, tasks.ts           changed
frontend/components/tasks/task-panel.tsx, task-row.tsx   changed
frontend/app/(portal)/admin/page.tsx               changed
docs/architecture/tasks.md, docs/guides/10-tasks.md      changed
specs/008-tasks/spec.md                            amended (FR-AGT-CHG-01 to -03)
```

## 8. Testing

- Pure rules: `tests/test_task_outcomes.py`.
- Through the routes on `TaskWorld`: `tests/test_task_signoff_routes.py`.
- Pinned tests edited on purpose: `test_task_create_interface.py` (three new
  `TaskOut` keys), `test_task_rollout.py` (0 to 5), `test_task_privacy_sweep.py`
  (two fixtures).
- Database: `tests/db/test_task_outcomes_db.py`, for what only Postgres can
  prove (the checks, the widened lists, `task_apply` writing the columns).
- Gates: `uv run pytest`, `ruff check`, `ruff format --check`, `pnpm build`,
  `pnpm lint`; then the database gate once a local database runs.

## 9. Risks

| Risk | Mitigation |
|---|---|
| The migration has not been run. The local database would not start on 30 November 2026 (Docker's disk was full). | Syntax-checked with `pglast`. The database gate (tasks.md) MUST pass before `db push`. |
| An assignee is stuck when the requester is away. | Requester inactive: no sign-off (FR-AGT-REV-07). Requester merely slow: not solved in S1; S2's decisions message is the answer. |
| A person at level 1 meets Submit unexplained. | The refusal sentence says what to do; the guide explains it; owner action 5. |
| `completed` messages and `approved` messages both fire. | Only the requester can make such a task Done, so `completed` (sent to the creator about someone else) cannot. Tested. |

## 10. Release (S1)

1. Database gate on a clean local database.
2. Owner approves `npx supabase db push` (077).
3. Deploy backend, then frontend. Either order is safe: with nobody at level 5
   no outcome can be set, and the old frontend ignores the new fields.
4. Owner raises his own level to 5.

Rollback: lower levels back to 4; outcomes already set stay in force until
their requester removes them. The migration's own reversal is in its header.

## 11. Planning decisions

| ID | Decision | Why |
|---|---|---|
| P1 | The submitted state is `status = waiting` plus `submitted_at`, not a fifth status. | `008`'s four statuses, their labels, views and CRM lists stay as they are; "Waiting on *requester*" already reads correctly everywhere. |
| P2 | No `approved_by` column. | A new foreign key to `profiles` would need `crm_audit_row` replaced. The audit row and the comment's author already say who. |
| P3 | No database rule "Done needs approval". | The database cannot know the actor is the requester without (P2). The rule is in one domain function with tests on both paths. |
| P4 | Outcomes on tasks with no workspace only. | Keeps the CRM's write path and `crm_apply` untouched (D7). |
| P5 | Outcome set through `PATCH`, not a new route. | `task_update` gets it for free; `TaskCreate` stays pinned. |
| P6 | Sign-off notes are comments. | Audited, soft-deleted and workspace-checked already; no new table. |

## 12. Outline of later slices

- **S2**: migration widening `audit_log.actor_label` and `task_apply`'s kinds
  with `agent`; `TaskActor.kind` (pinned test edited); a `task_followups`
  table for check-ins and their answers; `tasks.agent_tick` on beat;
  `api/slack.py` actions; `services/digest.py`'s leave and holiday helpers.
- **S3**: a workspace-free budget beside `services/crm/ai.call`; two output
  models; a `task_verdicts` table.
- **S4**: `tasks.routine`; the approval write as the `agent` actor.
