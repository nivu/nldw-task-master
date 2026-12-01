# Agent-Run Tasks — Tasks

Companion to [`spec.md`](spec.md) and [`plan.md`](plan.md). Slice **S1** is
built. Slices **S2** (T100+), **S3** (T200+) and **S4** (T300+) are listed in
full on the decisions of spec §12, taken 1 December 2026. Each slice is
built, gated and released before the next starts.

## How to use this file

- Format: `- [ ] T### [P] Description — path(s)`. **[P]**: touches only
  files no other open task in the same group touches.
- Migrations: `077` (S1), `078` (S2), `079` (S3), `080` (S4). A task that
  replaces a database function copies the **latest** body in the tree, never
  memory: `task_apply` is `053_task_recurrence.sql:61-275`;
  `task_agent_claim` is 078's.
- Tests: classes per spec section, module docstrings cite FR ids.
- Never commit `supabase/config.toml`.
- Every new route, tool, table, function, setting, beat entry, Celery task
  and store function is added to the registries in plan §15. Each slice's
  tasks below name them; the "Registries" gate checks them.
- Docs follow CLAUDE.md: no summary files; `docs/architecture/tasks.md` and
  `docs/guides/10-tasks.md` are updated in each slice's D tasks, once the
  slice is built.

### Gates — S1's "done when" includes all of these

- [x] `cd backend && uv run pytest -q` passes (whole suite)
- [x] `cd backend && uv run ruff check . && uv run ruff format --check .` pass
- [x] Database, holding the shared lock, from a fresh reset, in **one** shell
      (1 December 2026: 742 passed, 16 skipped; the 010 sweep's range was
      narrowed to 071–074 so it stops treating 077 as 010's):

  ```bash
  LOCK="$(git rev-parse --git-common-dir)/db-test.lock"
  until mkdir "$LOCK" 2>/dev/null; do sleep 5; done
  trap 'rmdir "$LOCK"' EXIT
  npx supabase db reset \
    && (cd backend && CRM_DB_TESTS=1 uv run pytest -m db -q)
  ```

- [x] `cd frontend && pnpm build && pnpm lint` pass
- [x] `git diff --cached --name-only` does not contain `supabase/config.toml`
- [x] After a fresh reset: no profile has `tasks_level = 5` and
      `tasks_default_level` is unchanged (0)

---

## Setup

- [x] T001 Run the backend suite on the untouched branch; baseline 5669 passed, 734 skipped — no files

## S1 — Outcomes and sign-off

- [x] T010 Migration: three columns, `task_criteria_ok`, the four checks, two comment kinds, three message events, level 0 to 5 — `supabase/migrations/077_task_outcomes.sql`
- [x] T011 Mirror the checks in the fakes — `backend/tests/crm_fake.py`, `backend/tests/tasks_fake.py`
- [x] T012 [P] Pure rules and their tests — `backend/app/domain/tasks/outcomes.py`, `backend/tests/test_task_outcomes.py`
- [x] T013 `TaskPatch` takes `outcome` and `criteria` — `backend/app/schemas/tasks.py`
- [x] T014 `TaskOut` gains `outcome`, `criteria`, `sign_off`; detail gains `sign_off_notes` — `backend/app/services/tasks/present.py`, `listing.py`, `backend/tests/test_task_create_interface.py`
- [x] T015 Setting an outcome; Done refused without sign-off; approval label; a submission cleared or protected — `backend/app/domain/tasks/service.py`
- [x] T016 Submit and Send back — `backend/app/domain/tasks/service.py`, `backend/app/api/tasks/signoff.py`, `backend/app/api/tasks/__init__.py`
- [x] T017 The three messages — `backend/app/services/tasks/notices.py`
- [x] T018 [P] The next occurrence copies the outcome — `backend/app/domain/tasks/recurrence.py`
- [x] T019 [P] Level 0 to 5 — `backend/app/schemas/__init__.py`, `backend/app/api/admin.py`, `backend/tests/test_task_rollout.py`
- [x] T020 Route tests — `backend/tests/test_task_signoff_routes.py`
- [x] T021 Privacy sweep fixtures for the two routes — `backend/tests/test_task_privacy_sweep.py`
- [x] T022 [P] Tool descriptions — `backend/app/mcp/tasks.py`
- [x] T023 Database tests — `backend/tests/db/test_task_outcomes_db.py`
- [x] T024 Types and calls — `frontend/lib/api/task-types.ts`, `frontend/lib/api/tasks.ts`
- [x] T025 The Outcome block, Submit, Approve, Send back — `frontend/components/tasks/task-panel.tsx`
- [x] T026 Submit in place of the Done tick — `frontend/components/tasks/task-row.tsx`
- [x] T027 [P] Level 5 in the Admin select — `frontend/app/(portal)/admin/page.tsx`, `frontend/lib/api/types.ts`, `frontend/lib/api/portal.ts`

## D — Docs and amendments (S1)

- [x] T030 How it works — `docs/architecture/tasks.md`
- [x] T031 What people see — `docs/guides/10-tasks.md`
- [x] T032 Amend `008` FR-TASK-ROLL-01, FR-TASK-LIST-05, FR-TASK-DEL-05, TP-11 (FR-AGT-CHG-01 to -03) — `specs/008-tasks/spec.md`

## Owner and release (S1)

- [x] T040 Run the database gate above on a working local database (1 December 2026)
- [ ] T041 `npx supabase db push` for 077, then deploy (owner action 3)

## Constitution (before S2 is released)

- [x] T042 The constitution amendment of FR-AGT-CHG-09 (D13) — `.specify/memory/constitution.md`:
  1. Insert, after "her day log stays the only record of her time." (`constitution.md:104-105`, in The Employee's Journey), the sentences: "When someone gives her a task with a stated outcome, she submits it and that person signs it off. The portal's agent may remind her of it, at most once a working day and never on a day she is away; it reads only tasks that carry an outcome, and never a task she keeps for herself."
  2. Footer: `**Version**: 1.4.0 | **Ratified**: 2026-09-04 | **Last Amended**: 2026-12-01`.
  3. A new Sync Impact Report block at the top of the HTML comment, in the existing format: "Version change: 1.3.0 -> 1.4.0 (MINOR - the task agent and sign-off added to the Employee's Journey). Prepared 2026-12-01 for spec 012 (FR-AGT-CHG-09, D13); in force on the owner's instruction of 2026-12-01 to take the recommended options, and his to reverse." Modified principles: None. Added sections: two sentences in The Employee's Journey. Removed sections: None. Templates requiring updates: plan-template.md OK, spec-template.md OK, tasks-template.md OK. Follow-up TODOs: "The owner may add 'or is being given one at its requester's request' after 'tasks that carry an outcome' to cover S3 drafting (spec 012 plan S3-R6)." The current 1.2.0 -> 1.3.0 block becomes the first "Previous:" block; older blocks stay below it.
  4. The commit message cites spec 012 D13 and the rationale (the owner's request in `specs/012-agent-tasks/source.md`).
  5. The constitution asks for "explicit agreement" to an amendment (`constitution.md:321`); D13 rests on a blanket instruction. So the Sync Impact Report says "Owner's explicit confirmation of this wording: pending", and owner action 6 asks for it before S2 is switched on; once given, that line is filled in with the date; the version does not change.

---

## S2 — The agent follows up (T100+)

### Gates — S2's "done when" includes all of these

- [x] `cd backend && uv run pytest -q` passes (whole suite; 1 December 2026, after review fixes: 6037 passed, 800 skipped)
- [x] `cd backend && uv run ruff check . && uv run ruff format --check .` pass
- [x] Database gate, as S1's, from a fresh reset, in one shell holding the lock (1 December 2026, backend tasks built: 784 passed, 16 skipped)
- [x] `cd frontend && pnpm build && pnpm lint` pass
- [x] `git diff --cached --name-only` does not contain `supabase/config.toml`
- [x] After a fresh reset: `tasks_agent_followups` is `false`; every task has `follow = true`; `task_agent_sends` and `task_followups` are empty; no profile's level changed
- [x] Registries (plan §15, S2 column): `len(TASK_ROUTES) == 40`; 8 task tools; beat `tasks.*` set is purge, voice sweep and agent tick; sweep fixtures for `POST /{id}/checkin`, `task_submit`, `task_send_back`
- [x] `grep` of the S2 log calls shows ids, outcomes and channels only (NFR-AGT-02)
- [ ] T042 is merged, and the owner has explicitly confirmed the v1.4.0 wording (spec owner action 6), recorded in the Sync Impact Report before `tasks_agent_followups` is set to `true`

### Data and fakes

- [x] T100 Migration 078, exactly as data-model §8 and plan §12.1, reversal in the header — `supabase/migrations/078_task_agent_followups.sql`
- [x] T101 Fakes: `checkin` in the comment kinds (`tasks_fake.py:594-601`); `follow: True` in `crm_fake.DEFAULTS["tasks"]` (`crm_fake.py:354-360`); `task_agent_sends` and `task_followups` rows with the unique claim, the cascade on release and `told_send_id` set-null; a `FakeTaskStore` method for each of the 13 store functions of plan §12.3, `switches()` returning `self.agent_switches` (`outcomes.OFF` by default, so no test reads the real `app_settings`; plan §12.4.1); `followups_for` returning `sent`; `TaskWorld.away(who, day, *, holiday=False, leave="1.0")` feeding fake `holidays.holidays_by_person` and `timesheets.leave_days_for` — `backend/tests/tasks_fake.py`, `backend/tests/crm_fake.py`

### Rules

- [x] T102 [P] `Switches`, `OFF`, `SWITCH_KEYS`, `FOLLOW_REQUESTER`, `follow_refusal`, `follows`, `state(…, requester_level=, switches=)` with `follow`, `following` and `may.set_follow`; tests `TestFollows`, `TestFollowState` (incl. a requester below level 5: `follow` true, `following` false, `may.set_follow` true); edit on purpose the exact-dict pins of `TestState` (`test_task_outcomes.py:204-208`, `:211-222`) — `backend/app/domain/tasks/outcomes.py`, `backend/tests/test_task_outcomes.py`
- [x] T103 [P] The pure agent rules of plan §12.2.2 and their tests (`TestWindow` incl. 09:59/10:00/16:59/17:00 and Sydney; `TestCalendar` incl. half-day pending leave and WFH; `TestRules`; `TestGap`; `TestQuiet` and `TestUnanswered` incl. unsent check-ins ignored (`sent_only`); `TestDecisions` incl. the answerer named, not the current assignee; `TestEmpty`; `TestAnswerRefusal` in order, incl. a reassigned task → `NO_CHECKIN`; `TestAnswerText`; `TestWhy`) — `backend/app/domain/tasks/agent.py`, `backend/tests/test_task_agent_rules.py`
- [x] T104 [P] The message text of plan §12.2.3 and its tests (`TestCompose` per heading, caps and `MORE`; `TestEscape`; `TestForm` for both modals; `TestText` opening, stop line, subject without a title) — `backend/app/domain/tasks/agent_text.py`, `backend/tests/test_task_agent_text.py`

### Services

- [x] T105 `store.switches()` (fails closed; plan §12.3, §12.4.1); tests that a stored `"true"` string and a read failure are off — `backend/app/services/tasks/store.py`, `backend/tests/test_task_agent_settings.py`
- [x] T106 The other 12 store functions of plan §12.3 — `backend/app/services/tasks/store.py`
- [x] T107 `notify.Sent` (with `unconfirmed`), `notify.send_one`; `slack.DmResult` (the five states), `post_dm` with its own lookup and the fixed log label, `open_view`, `respond`; `_post(…, timeout=)`, `_get(…, label=)`, `_execute`'s `transport_failed`; `email.send(…, log_address=)`; tests: Slack only when found; email only on `users_not_found`; no email and `Sent(None)` on a rate-limited, timed-out or `invalid_auth` lookup and on a refused post; `Sent("slack", unconfirmed=True)` on a timed-out post; neither configured; no log line holds the address or the subject (caplog over every path); `respond` refuses a non-Slack URL; `deliver` and `send` unchanged (existing tests) — `backend/app/services/notify/__init__.py`, `backend/app/services/notify/slack.py`, `backend/app/services/notify/email.py`, `backend/tests/test_notify_send_one.py`
- [x] T108 Service: `TaskPatch.follow`; `follow_refusal` in `update_task`; `"follow"` in `recurrence.COPIED`; `present` passes `store.switches()` and requester levels; `answer_checkin`, `checkin_for` (assignee only); `listing.detail` `checkin`; `TaskCheckinIn` — `backend/app/domain/tasks/service.py`, `backend/app/domain/tasks/recurrence.py`, `backend/app/services/tasks/present.py`, `backend/app/services/tasks/listing.py`, `backend/app/schemas/tasks.py`
- [x] T109 D16 names: `notices.enqueue(…, *, by)` (keyword, only when not None), `send(…, by)`, `_who`, `_text(event, task, by)` for all six events; `after_write` passes `by`; `task_jobs.send_notice(…, by=None)`; `service._tell(…, by)` at its four callers; tests `test_task_notice_names.py` (`TestFixedAtEnqueue`: an edit by someone else between submit and send still names the submitter, and a reassignment between assign and send still names the assigner; `TestOldJobs`: `by` absent names whom S1 named); edit on purpose `test_task_delegation_routes.py::test_the_job_carries_ids_only` (`:170-177`) to record `lambda *args, **kwargs:` and assert that `by` is the actor's id, not text — `backend/app/services/tasks/notices.py`, `backend/app/tasks/task_jobs.py`, `backend/app/domain/tasks/service.py`, `backend/tests/test_task_notice_names.py`, `backend/tests/test_task_delegation_routes.py`
- [x] T110 The hourly job (plan §12.4.2) and its beat entry; edit the exact `tasks.*` beat set (`test_task_review.py:191-194`) and add the schedule assertion; tests `test_task_agent_tick.py`: `TestOff`, `TestWhoIsFollowed`, `TestLimits` (one per day, weekend, holiday, half-day pending leave, outside window, Sydney), `TestOneMessage` (two check-ins and a decision in one), `TestChannels` (incl. the `/crm?task=` link for a `crm_only` person; a rate-limited lookup sends no email and releases; a timed-out post keeps the day and sends nothing more), `TestReleaseOnFailure`, `TestStaleClaims` (an unsent claim older than 30 minutes is released and its check-ins never count), `TestUnanswered`, `TestDecisions`, `TestSight`, `TestNoTaskWrite`, `TestNoTitleInLogs`, `TestOutOfTime` — `backend/app/services/tasks/agent.py`, `backend/app/tasks/task_jobs.py`, `backend/app/worker.py`, `backend/tests/test_task_agent_tick.py`, `backend/tests/test_task_jobs.py`, `backend/tests/test_task_review.py`

### Routes, Slack, tools, settings

- [x] T111 `POST /tasks/{id}/checkin` and `ROUTERS`; `len(TASK_ROUTES) == 40` (`test_task_routes.py:85`); tests `test_task_checkin_routes.py`: `TestAnswerOnTheWeb` (each answer, each refusal of contracts §7.4, comment kind and body, task unchanged, audit channel `web`; another reader who sees the task gets `NO_CHECKIN`), `TestReassigned` (the former assignee's check-in is gone from the detail and refused), `TestFollowSwitch` (requester only, any level, CRM refused, copied to the next occurrence), `TestDetail` (`checkin` only for the person asked) — `backend/app/api/tasks/agent.py`, `backend/app/api/tasks/__init__.py`, `backend/tests/test_task_routes.py`, `backend/tests/test_task_checkin_routes.py`
- [x] T112 Slack task actions and the form (plan §12.6); tests `test_task_checkin_slack.py`, signed with `test_slack_interactions._headers`: `TestOnTrack` (answers, `{}` returned, confirmation to `response_url`), `TestWhoPressed` (another Slack user, inactive, level 0, `crm_only` allowed, no `users.info` call), `TestOpensForm` (`views.open` with the trigger id), `TestFormSubmitted` (clear; errors on `note` and `due_on`; a `_task_actor` refusal — gone, someone else, inactive, level 0 — comes back as `errors` on `note`, never an HTTP error), `TestUnknown` (400), booking tests unchanged — `backend/app/api/slack.py`, `backend/tests/test_task_checkin_slack.py`
- [x] T113 `TaskActor.channel` gains `"slack"`; edit the pin (`test_task_create_interface.py:151`) and add `("user", "slack")` to the audit parametrize (`:607-619`) — `backend/app/domain/tasks/service.py`, `backend/tests/test_task_create_interface.py`
- [x] T114 [P] `task_submit`, `task_send_back` (contracts §7.6); `CALLER_LINES`, `WRITES`, `len(names) == 8`, `test_one_api_call_each`; `INSTRUCTIONS` sentence; `update_setting` docstring; `task_update`'s description gains `follow` and `task_complete`'s names `task_submit` (plan §12.9); tests `test_task_signoff_tools.py` (each refusal as the routes) — `backend/app/mcp/tasks.py`, `backend/app/mcp/server.py`, `backend/tests/test_task_mcp.py`, `backend/tests/test_task_signoff_tools.py`
- [x] T115 `SWITCH_KEYS` validator in `update_setting`; tests `test_task_agent_settings.py` (`true`/`false` saved, `"true"`, `1`, `null` refused 422 with the sentence, audited `setting.updated`) — `backend/app/api/admin.py`, `backend/tests/test_task_agent_settings.py`
- [x] T116 Sweep fixtures: `("POST", f"{TASKS}/{{id}}/checkin")` with `_each(s, who, "POST", "/checkin", json={"answer": "on_track"})`; `("tool", "task_submit")`, `("tool", "task_send_back")` with `_tool(task_tools.task_submit(Ctx(who), i, "x"))` per id — `backend/tests/test_task_privacy_sweep.py`
- [x] T117 Pinned shapes: `sign_off` gains `follow`, `following` and `may.set_follow` (`test_task_create_interface.py`, `test_task_signoff_routes.py:99-102`, and `test_task_outcomes.py:204-222` with T102) — `backend/tests/test_task_create_interface.py`, `backend/tests/test_task_signoff_routes.py`, `backend/tests/test_task_outcomes.py`
- [x] T118 Database tests `test_task_agent_db.py`: `TestFollowColumn`, `TestCheckinKind`, `TestSlackChannel` (`slack` accepted, `sms` refused), `TestSends` (unique per person and day; second claim null; release cascades and nulls `told_send_id`), `TestFollowups` (every check), `TestAnswer` (once; wrong person; unanswer only without a comment), `TestLockdown` (RLS on both tables, no `anon`/`authenticated` privilege, the three functions not executable by them, executable by `service_role`), `TestSetting` — `backend/tests/db/test_task_agent_db.py`

### Web

- [x] T119 Types and client of contracts §7.8 — `frontend/lib/api/task-types.ts`, `frontend/lib/api/tasks.ts`
- [x] T120 `CheckIn` and its wiring; "Agent follows up" checkbox bound to `sign_off.follow`; following line; `checkin` label — `frontend/components/tasks/check-in.tsx`, `frontend/components/tasks/task-panel.tsx`
- [x] T121 `?task=<id>` opens the panel; `/crm?task=<id>` forwards to `/crm/<last key>/my-tasks?task=<id>` (plan §12.11); a Playwright case: a `crm_only` person opens `/crm?task=<id>` and sees the check-in — `frontend/components/tasks/my-tasks.tsx`, `frontend/app/(crm)/crm/page.tsx`, `frontend/e2e/tasks.spec.ts`

### D — Docs and amendments (S2)

- [x] T130 How it works: the job, the limits, the two tables, the send path, the Slack actions, the switch — `docs/architecture/tasks.md`
- [x] T131 What people see: the daily message, the three answers, "Agent follows up", `task_submit`/`task_send_back` in the tool table — `docs/guides/10-tasks.md`
- [x] T132 Amend `008` TP-08 and FR-TASK-DEL-08 (FR-AGT-CHG-05) and the audit channel list (FR-AGT-CHG-11) in their requirement rows, not in `008` §12's checkbox lines — `specs/008-tasks/spec.md`, `specs/008-tasks/contracts/api.md`

### Owner and release (S2)

- [ ] T140 `npx supabase db push` for 078; deploy `worker` and `beat`, then `api`, then frontend (plan §12.14: S1's worker rejects `by`); owner action 6, including the explicit confirmation of v1.4.0; set `tasks_agent_followups` true

---

## S3 — Claude reads (T200+)

### Gates — S3's "done when" includes all of these

- [x] S2's first five gates (suite, ruff, database, frontend, `config.toml`) (1 December 2026, after the review fixes: 6213 passed, 844 skipped; ruff clean; database 828 passed, 16 skipped; frontend build passes, lint 0 errors)
- [x] After a fresh reset: `tasks_ai` is `false`, `tasks_ai_budget_usd` is `"25.00"`; the three new tables are empty (rechecked 1 December 2026)
- [x] Registries (plan §15, S3 column): `len(TASK_ROUTES) == 42`; beat `tasks.*` set adds `tasks-ai-sweep`; `crm_ai.task_draft`/`task_verdict` route to `crm-ai`, `tasks.ai_sweep` to the default queue; sweep fixtures for both draft routes
- [x] No module under `app/api` and not `app/domain/tasks/service.py` imports `app.services.crm.claude`, `app.services.crm.ai` or `app.services.tasks.ai`
- [x] No test writes a `crm_ai_usage` row for a task job

### Data and fakes

- [x] T200 Migration 079, exactly as data-model §9, reversal in the header — `supabase/migrations/079_task_ai.sql`
- [x] T201 Fakes: the three tables; the 11 store methods of plan §13.4.3; `insert_task_ai_usage` asserts the 079 checks; `ai_rules.JOBS` mirrored — `backend/tests/tasks_fake.py`

### Rules and models

- [x] T202 [P] `ai_rules` of plan §13.2 and tests (`TestBudget`, `TestChecks`, `TestParts`, `TestVerdictResults`, `TestDraftRefusal` in order, `TestPresentVerdict`) — `backend/app/domain/tasks/ai_rules.py`, `backend/tests/test_task_ai_rules.py`
- [x] T203 [P] `TaskDraftOutput`, `TaskVerdictItem`, `TaskVerdictOutput` — `backend/app/schemas/tasks.py`
- [x] T204 `SWITCH_KEYS` gains `tasks_ai`; `store.switches()` and its fake read it; `state` adds `may.draft`; edit on purpose the `may` pins (`test_task_outcomes.py:211-222`, `test_task_signoff_routes.py:99-102`); tests — `backend/app/domain/tasks/outcomes.py`, `backend/app/services/tasks/store.py`, `backend/tests/tasks_fake.py`, `backend/tests/test_task_outcomes.py`, `backend/tests/test_task_signoff_routes.py`

### Services and jobs

- [x] T205 The 11 store functions of plan §13.4.3 — `backend/app/services/tasks/store.py`
- [x] T206 `ai_budget.gate`, `ai.call` (plan §13.4); tests with `FakeClaude` and fixed rates (`test_crm_ai_budget.py:40-50` pattern): `TestGate`, `TestTwoAttempts`, `TestUsageRows` (one per attempt, outcomes, cost), `TestBudget` (spend at the budget skips before calling), `TestNotConfigured`, `TestQuoting` (data blocks, phones stripped), `TestNoMasking` — `backend/app/services/tasks/ai_budget.py`, `backend/app/services/tasks/ai.py`, `backend/tests/test_task_ai_wrapper.py`
- [x] T207 `ai_jobs.draft`, `verdict`, `sweep` (plan §13.6); tests `test_task_ai_jobs.py`: `TestDraft`, `TestVerdict` (current submission only; evidence gone; private; one result per check), `TestRequesterLevel` (a requester lowered below level 5 or deactivated after the submission: `skipped`, no Claude call), `TestSkippedAndFailed`, `TestSweep` — `backend/app/services/tasks/ai_jobs.py`, `backend/tests/test_task_ai_jobs.py`
- [x] T208 `crm_ai.task_draft`, `crm_ai.task_verdict`, `tasks.ai_sweep`; imports; beat entry; edit the beat set; tests `test_task_ai_celery.py` (routing, registration, ids-only signatures, beat entry) — `backend/app/tasks/task_ai.py`, `backend/app/tasks/__init__.py`, `backend/app/tasks/task_jobs.py`, `backend/app/worker.py`, `backend/tests/test_task_ai_celery.py`, `backend/tests/test_task_review.py`
- [x] T209 Service: `request_draft` (one queued draft per task and requester), `read_draft`, `verdict_for`; `submit_task` claims and queues a reading only when the requester is active at level 5; `delete_comment` keeps sign-off notes; `listing.detail` `verdict` — `backend/app/domain/tasks/service.py`, `backend/app/services/tasks/listing.py`

### Routes, settings, sweeps

- [x] T210 The two draft routes and `ROUTERS`; `len(TASK_ROUTES) == 42`; tests `test_task_draft_routes.py`: `TestRequest` (202, one job queued with ids only — `CapturedCelery`, `crm_ai_fakes.py:322-345`; asking again while queued returns the same draft id and queues nothing), `TestRefusals` in the order of contracts §8.3, `TestNeverPrivate`, `TestOff`, `TestRead` (another person's draft 404) — `backend/app/api/tasks/drafts.py`, `backend/app/api/tasks/__init__.py`, `backend/tests/test_task_routes.py`, `backend/tests/test_task_draft_routes.py`
- [x] T211 Widen the AST test to forbid `app.services.tasks.ai` in `app/api` and the three Claude modules in `app/domain/tasks/service.py` — `backend/tests/test_crm_ai_jobs.py`
- [x] T212 `tasks_ai_budget_usd` validator; tests (25, "25.5" → "25.50", 0, 10000 accepted; -1, 10001, true, "abc" refused) — `backend/app/api/admin.py`, `backend/tests/test_task_agent_settings.py`
- [x] T213 Sweep fixtures: `("POST", f"{TASKS}/{{id}}/draft-outcome")` with `_each`; `("GET", f"{TASKS}/{{id}}/draft-outcome/{{draft_id}}")` with a draft of `creator`'s on each task, `must_404` for all of `TEN` — `backend/tests/test_task_privacy_sweep.py`
- [x] T214 Pinned shape: `sign_off.may.draft`; `TestNotesKept` (FR-AGT-REV-11) — `backend/tests/test_task_create_interface.py`, `backend/tests/test_task_signoff_routes.py`
- [x] T215 Database tests `test_task_ai_db.py`: `TestUsageChecks`, `TestSpend` (sums by month and job; quiet month zero), `TestDraftChecks` (incl. `task_drafts_one_queued`), `TestVerdictChecks` (one per submission), `TestLockdown`, `TestSettings` — `backend/tests/db/test_task_ai_db.py`

### Web

- [x] T216 Types and client of contracts §8.8 — `frontend/lib/api/task-types.ts`, `frontend/lib/api/tasks.ts`
- [x] T217 "Draft with Claude" and "Claude's reading" (plan §13.10) — `frontend/components/tasks/task-panel.tsx`

### D — Docs and amendments (S3)

- [x] T230 How it works: the wrapper, budget, jobs, tables, the worker — `docs/architecture/tasks.md`
- [x] T231 What people see: drafting, the reading, the budget sentence, notes kept — `docs/guides/10-tasks.md`
- [x] T232 Amend `008` T7, TP-22, §2.2 (FR-AGT-CHG-07) and FR-TASK-DEL-04 (FR-AGT-CHG-10) — `specs/008-tasks/spec.md`

### Owner and release (S3)

- [ ] T240 `db push` for 079; deploy `api`, `worker`, `beat`, `worker-crm-ai`, then frontend; owner action 7; set `tasks_ai` true (plan §13.13)

---

## S4 — The agent decides (T300+)

### Gates — S4's "done when" includes all of these

- [x] S2's first five gates (suite, ruff, database, frontend, `config.toml`) (1 December 2026, web and docs built: suite 6382 passed, 893 skipped; ruff clean; database 877 passed, 16 skipped, with no backend change since; frontend build passes, lint 0 errors; `config.toml` not staged)
- [x] After a fresh reset: `tasks_agent_approvals` is `false`; no task is routine; no audit row has `actor_label = 'agent'` (checked 1 December 2026; `task_goals` empty too)
- [x] Registries (plan §15, S4 column): `len(TASK_ROUTES) == 46`; `crm_ai.task_goal` routes to `crm-ai`, `tasks.agent_approve` to the default; sweep fixtures for the four goal routes
- [x] The database cases of `db/test_task_recurrence_db.py` and `db/test_task_write_path_db.py` still pass against 080's `task_apply` (1 December 2026, backend tasks built: database gate 877 passed, 16 skipped; backend suite 6381 passed, 844 skipped; ruff clean)

### Data and fakes

- [x] T300 Migration 080, exactly as data-model §10 and plan §14.1, `task_apply` copied from `053_task_recurrence.sql:61-275`, reversal in the header — `supabase/migrations/080_task_agent_approvals.sql`
- [x] T301 Fakes: `agent` in the actor gate (`tasks_fake.py:427-430`) and `_allowed` (`:454-473`) exactly as 080 (the approval's columns, the series insert, links to a `$ref:` task); `routine: False` in `crm_fake.DEFAULTS["tasks"]` and `tasks_routine_needs_outcome` in `_check_rows`; `task_goals` rows with one queued per person, `task_goal_mark` and `task_goal_finish`; the 9 store methods of plan §14.6–14.7 — `backend/tests/tasks_fake.py`, `backend/tests/crm_fake.py`

### Rules and actor

- [x] T302 `TaskActor.kind` gains `"agent"`; edit the pin (`test_task_create_interface.py:150`); as built, the audit parametrize of `create_task` does not take `("agent", None)`: 080 refuses an `agent` insert that is not a series' next occurrence, so `test_the_agent_creates_no_task` pins that refusal and the agent's audit row is asserted by `test_task_auto_approve.py::TestApproves`; `AUTO_APPROVED`; `_notices` skips `agent` — `backend/app/domain/tasks/service.py`, `backend/tests/test_task_create_interface.py`
- [x] T303 [P] `routine_refusal`, `may_plan`, `plan_refusal`, `SWITCH_KEYS` gains `tasks_agent_approvals` (and `store.switches()` reads it), `state` adds `routine` and `may.set_routine`; edit on purpose the `state`/`may` pins (`test_task_outcomes.py:204-222`, `test_task_signoff_routes.py:99-102`, `test_task_create_interface.py`); tests — `backend/app/domain/tasks/outcomes.py`, `backend/app/services/tasks/store.py`, `backend/tests/tasks_fake.py`, `backend/tests/test_task_outcomes.py`
- [x] T304 [P] `ai_rules` goals, `GOAL_BUSY` and `auto_approval_refusal` (each reason code, `off` incl. followups off); tests — `backend/app/domain/tasks/ai_rules.py`, `backend/tests/test_task_ai_rules.py`
- [x] T305 Goal schemas and model answers (plan §14.7, contracts §9.7) — `backend/app/schemas/tasks.py`

### Services, jobs, routes

- [x] T306 The 9 store functions (`approved_since`, `untold_agent_approvals`, `mark_verdict_approved`, `create_goal`, `get_goal`, `finish_goal`, `mark_goal_candidate`, `close_goal`, `delete_goals_before`); `followed_tasks` adds `routine` — `backend/app/services/tasks/store.py`
- [x] T307 `update_task` routine rules, removal of the outcome clears routine, `"routine"` in `COPIED`; `approve_as_agent`; `listing.history` `actor_kind`; `task_update`'s description gains `routine`; tests `test_task_routine.py` — `backend/app/domain/tasks/service.py`, `backend/app/domain/tasks/recurrence.py`, `backend/app/services/tasks/listing.py`, `backend/app/mcp/tasks.py`, `backend/tests/test_task_routine.py`
- [x] T308 `agent.approve`, `tasks.agent_approve`, the hook in `ai_jobs.verdict`; tests `test_task_auto_approve.py`: `TestApproves` (Done, audit kind `agent`, actor id the requester, action `task.auto_approved`, one `approved` message naming "The task agent"), `TestWaits` (each reason code), `TestChangedSinceRead` (conflict), `TestRecurring` (next occurrence created, routine, with its project link copied), `TestHistory`, `TestInjection` (the verdict prompt quotes the note as data and carries `VERDICT_INSTRUCTION`'s cannot_tell sentence; a verdict missing a check or with any `cannot_tell` is not approved; and, recorded as the accepted limit of S4-R1, a fake model that obeys an instructing note does approve) — `backend/app/services/tasks/agent.py`, `backend/app/tasks/task_jobs.py`, `backend/app/services/tasks/ai_jobs.py`, `backend/tests/test_task_auto_approve.py`
- [x] T309 The tick's "Approved by the agent" and the week (plan §14.6), with their creators joining People; tests `TestApprovedToldOnce` (incl. a requester whose only followed task was approved), `TestWeek` (first working day only, Monday holiday moves it to Tuesday, titles only, no counts, a private task never listed, a requester below level 5 gets none, an empty week adds nothing, a requester with only the week gets it) — `backend/app/services/tasks/agent.py`, `backend/tests/test_task_agent_tick.py`
- [x] T310 `goals.create/read/confirm/drop` (mark, create, then `close_goal`), `ai_jobs.goal`, `crm_ai.task_goal`, the sweep of goals; tests `test_task_ai_jobs.py::TestGoal` — `backend/app/services/tasks/goals.py`, `backend/app/services/tasks/ai_jobs.py`, `backend/app/tasks/task_ai.py`
- [x] T311 The four goal routes and `ROUTERS`; `len(TASK_ROUTES) == 46`; tests `test_task_goal_routes.py`: `TestCreate` (refusals, 202, ids-only job, a second goal while one is queued refused `GOAL_BUSY`), `TestRead` (another person 404), `TestConfirm` (as proposed; edited; assignee null → requester; twice refused; outcome refused before any write; the last proposal's create refused leaves it unhandled and the goal open), `TestDrop`, `TestClosed` (goal text cleared) — `backend/app/api/tasks/goals.py`, `backend/app/api/tasks/__init__.py`, `backend/tests/test_task_routes.py`, `backend/tests/test_task_goal_routes.py`
- [x] T312 `/me` `tasks.goals` for both shapes, read through `task_store.switches()`; tests; edit on purpose the six pinned `/me` `tasks` assertions to carry `"goals": False`: `test_task_routes.py:98`, `test_task_delegation_routes.py:612`, `test_crm_accounts.py:129`, `test_task_rollout.py:240, 246, 253` — `backend/app/api/me.py`, `backend/tests/test_task_rollout.py`, `backend/tests/test_task_routes.py`, `backend/tests/test_task_delegation_routes.py`, `backend/tests/test_crm_accounts.py`
- [x] T313 `tasks_agent_approvals` validator test — `backend/tests/test_task_agent_settings.py`
- [x] T314 Sweep fixtures for the four goal routes, with a goal owned by `creator` (not in `TEN`), `must_404` for every account — `backend/tests/test_task_privacy_sweep.py`
- [x] T315 Database tests `test_task_agent_actor_db.py`: `TestAgentKind` (audit label accepted; `task_apply` accepts the approval update by the requester as `agent`; refuses another person's task, a CRM task, a comment, a plain insert, a soft delete, and an update touching `assignee_id`, `outcome`, `criteria`, `routine`, `follow` or `deleted_at`; accepts a series' next occurrence and a project link to it by `$ref:`, refuses a link to an existing task), `TestRoutineCheck`, `TestGoals` (`task_goal_mark` once and undone after a refused create of the last; `task_goal_finish` closes and clears only when all are handled; one queued goal per person), `TestClaimTellsVerdicts`, `TestLockdown`, `TestSetting` — `backend/tests/db/test_task_agent_actor_db.py`

### Web

- [x] T316 Types and client of contracts §9.9; routine checkbox; "Task agent" in history; `goals` prop and both pages; `GoalPlan` — `frontend/lib/api/task-types.ts`, `frontend/lib/api/tasks.ts`, `frontend/lib/api/types.ts`, `frontend/components/tasks/task-panel.tsx`, `frontend/components/tasks/my-tasks.tsx`, `frontend/components/tasks/goal-plan.tsx`, `frontend/app/(portal)/tasks/page.tsx`, `frontend/app/(crm)/crm/[ws]/my-tasks/page.tsx`

### D — Docs and amendments (S4)

- [x] T330 How it works: the `agent` actor and its limits, approvals, goals, the week — `docs/architecture/tasks.md`
- [x] T331 What people see: routine, "Task agent" in history, Plan a goal, the week — `docs/guides/10-tasks.md`
- [x] T332 Amend `008`'s actor kinds (FR-AGT-CHG-06) and `009` P-1 (FR-AGT-CHG-08) — `specs/008-tasks/data-model.md`, `specs/008-tasks/contracts/api.md`, `specs/009-crm-intelligence/spec.md`

### Owner and release (S4)

- [ ] T340 `db push` for 080; deploy `api`, `worker`, `beat`, `worker-crm-ai`, then frontend; owner action 8; set `tasks_agent_approvals` true (plan §14.11)

---

## Coverage — spec to tasks

| Requirement | Tasks |
|---|---|
| FR-AGT-OUT-01 to -03 | T010, T012, T013, T015, T020, T023 |
| FR-AGT-OUT-04 | T014, T020 |
| FR-AGT-OUT-05 | T018, T020 |
| FR-AGT-OUT-06 | T013, T022 |
| FR-AGT-REV-01, -04, -07 | T012, T015, T020 |
| FR-AGT-REV-02, -03, -08 | T012, T016, T020 |
| FR-AGT-REV-05, -06 | T012, T015, T016, T020 |
| FR-AGT-REV-09, -10 | T012, T014, T025, T026 |
| FR-AGT-REV-11 | T202, T209, T214 |
| FR-AGT-MSG-01 to -03 | T017, T020 |
| FR-AGT-MSG-04 | T109, T308 |
| FR-AGT-ROLL-01 | T010, T019, T027 |
| FR-AGT-ROLL-02 | T102, T110, T204, T303, T308 |
| FR-AGT-ROLL-03 | T100, T115, T200, T212, T300, T313 |
| FR-AGT-FOL-01 | T102, T106, T110 |
| FR-AGT-FOL-02 | T103, T110 |
| FR-AGT-FOL-03 | T104, T107, T110, T112, T120 |
| FR-AGT-FOL-04 | T100, T103, T110, T118 |
| FR-AGT-FOL-05 | T103, T110 |
| FR-AGT-FOL-06 | T103, T104, T110 |
| FR-AGT-FOL-07 | T100, T110, T118 |
| FR-AGT-FOL-08 | T104, T110 |
| FR-AGT-FOL-09 | T114, T116 |
| FR-AGT-FOL-10 | T102, T108, T111, T117, T120 |
| FR-AGT-FOL-11 | T108, T111, T119, T120, T121 |
| FR-AGT-FOL-12 | T112 |
| FR-AGT-AI-01 | T202, T207, T209, T210, T217 |
| FR-AGT-AI-02 | T207, T209, T215, T217 |
| FR-AGT-AI-03 | T206, T208, T211 |
| FR-AGT-AI-04 | T200, T206, T212, T215 |
| FR-AGT-AI-05 | T202, T207, T210 |
| FR-AGT-AI-06 | T202, T204, T207, T210 |
| FR-AGT-AI-07 | T206 |
| FR-AGT-AUTO-01 | T304, T308, T309 |
| FR-AGT-AUTO-02 | T305, T310, T311, T314, T316 |
| FR-AGT-AUTO-03 | T309 |
| FR-AGT-AUTO-04 | T300, T301, T302, T307, T315 |
| FR-AGT-AUTO-05 | T303, T307, T316 |
| FR-AGT-CHG-05, -11 | T113, T132 |
| FR-AGT-CHG-06, -08 | T302, T332 |
| FR-AGT-CHG-07, -10 | T232 |
| FR-AGT-CHG-09 | T042 |
| NFR-AGT-02, -07 | T110 (`TestNoTitleInLogs`), S2 gate |
| NFR-AGT-03 | T021, T116, T213, T314 |
| NFR-AGT-04 | T010, T100, T200, T300 |
| NFR-AGT-06 | T118, T215, T315 |
| NFR-AGT-08 | T110 (`TestOutOfTime`) |
