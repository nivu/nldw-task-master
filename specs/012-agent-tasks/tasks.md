# Agent-Run Tasks — Tasks

Companion to [`spec.md`](spec.md) and [`plan.md`](plan.md). Slice **S1** is
listed in full. S2 to S4 are listed as headings only: they are planned after
the owner settles spec §12.

## How to use this file

- Format: `- [ ] T### [P] Description — path(s)`. **[P]**: touches only
  files no other open task in the same group touches.
- The migration is `077`. Nothing here replaces a database function; if a
  later task must, it copies the **latest** body in the tree, never memory.
- Tests: classes per spec section, module docstrings cite FR ids.
- Never commit `supabase/config.toml`.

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
- [x] T023 Database tests (written, **not run**) — `backend/tests/db/test_task_outcomes_db.py`
- [x] T024 Types and calls — `frontend/lib/api/task-types.ts`, `frontend/lib/api/tasks.ts`
- [x] T025 The Outcome block, Submit, Approve, Send back — `frontend/components/tasks/task-panel.tsx`
- [x] T026 Submit in place of the Done tick — `frontend/components/tasks/task-row.tsx`
- [x] T027 [P] Level 5 in the Admin select — `frontend/app/(portal)/admin/page.tsx`, `frontend/lib/api/types.ts`, `frontend/lib/api/portal.ts`

## D — Docs and amendments (S1)

- [x] T030 How it works — `docs/architecture/tasks.md`
- [x] T031 What people see — `docs/guides/10-tasks.md`
- [x] T032 Amend `008` FR-TASK-ROLL-01, FR-TASK-LIST-05, FR-TASK-DEL-05, TP-11 (FR-AGT-CHG-01 to -03) — `specs/008-tasks/spec.md`

## Not done in S1, on purpose

- [x] T040 Run the database gate above on a working local database (1 December 2026)
- [ ] T041 `npx supabase db push` for 077, then deploy (owner action 3)
- [ ] T042 The constitution amendment of FR-AGT-CHG-09 (needs the owner's agreement; S2)

## S2 — The agent follows up

Not planned. Needs D1 to D6 and FR-AGT-CHG-05, -06, -09 agreed.

## S3 — Claude reads

Not planned. Needs D8, FR-AGT-CHG-07, and a working Claude key and budget.

## S4 — The agent decides

Not planned. Needs D4 and FR-AGT-CHG-08 agreed.

## Coverage — spec to tasks (S1)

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
| FR-AGT-MSG-01 to -03 | T017, T020 |
| FR-AGT-ROLL-01 | T010, T019, T027 |
| NFR-AGT-03 | T021 |
