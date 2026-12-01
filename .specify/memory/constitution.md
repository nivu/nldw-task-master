<!--
Sync Impact Report
===================
Version change: 1.3.0 -> 1.4.0 (MINOR - the task agent and sign-off added to
  the Employee's Journey). Prepared 2026-12-01 for spec 012 (FR-AGT-CHG-09,
  D13); in force on the owner's instruction of 2026-12-01 to take the
  recommended options, and his to reverse.
Owner's explicit confirmation of this wording: pending (spec 012 owner
  action 6; needed before tasks_agent_followups is switched on).
Modified principles: None
Added sections: two sentences in The Employee's Journey
Removed sections: None
Templates requiring updates:
  - plan-template.md: OK
  - spec-template.md: OK
  - tasks-template.md: OK
Follow-up TODOs: The owner may add 'or is being given one at its requester's
  request' after 'tasks that carry an outcome' to cover S3 drafting (spec 012
  plan S3-R6).

Previous: 1.2.0 -> 1.3.0 (MINOR - task keeping added to the Employee's
  and Seller's journeys; the RLS rule worded as practised). Prepared
  2026-10-18 for spec 008 (§15.1); in force only once the owner has agreed it.
Modified principles: I. Security-First (the RLS bullet says what every table
  since 010 does: RLS on, no policy, no browser grant, the backend deciding
  who sees each row)
Added sections: task-keeping paragraphs in The Employee's Journey and The
  Seller's Journey
Removed sections: None
Templates requiring updates:
  - plan-template.md: OK
  - spec-template.md: OK
  - tasks-template.md: OK
Follow-up TODOs: none outstanding.

Previous: 1.1.0 -> 1.2.0 (MINOR - product scope widened to include the
  sales CRM; CRM-only accounts and CRM workspaces allowed)
Modified principles: I. Security-First (CRM-only account and workspace isolation
  rules added; RLS helper name corrected from current_role() to
  current_app_role()); IV. Clear Boundaries (frontend data access corrected to
  backend-only; CRM Google Drive links noted)
Added sections: The Seller's Journey; CRM paragraphs in What This Product Is
Removed sections: None
Templates requiring updates:
  - plan-template.md: OK
  - spec-template.md: OK
  - tasks-template.md: OK
Follow-up TODOs: none outstanding.
-->

# nldw-task-master Constitution

---

## What This Product Is

The Nunnari Employee Portal is an internal tool for the people who work at
Nunnari. Version 1 does one thing: it replaces leave-by-email with a calendar.

Today, someone who wakes up unwell mails their lead at 08:00. The lead reads it
at 12:30, by which point the day has already been planned around that person
being present. Work from home is worse — nothing announces it at all, and a lead
discovers it by walking into the office and not finding the person. The
information exists; it just arrives after it could have been useful.

The portal serves three groups. **Employees** — including the interns and junior
engineers for whom the existing ClickUp workflow has proved too heavy — mark a
leave or a work-from-home day in ten to fifteen seconds, from a phone, often
from bed. **Leads** open one screen and see who is available today. **Vinita**,
as admin, administers allowances and the holiday calendar without anyone editing
code.

The bar this must clear is not feature parity with an HR suite. It is *lower
friction than sending an email*. A flow slower than that will not be adopted,
and an unadopted portal solves nothing.

The portal also carries Nunnari's sales pipeline: a CRM that takes a company
from first contact to a won deal, and hands the won deal to the portal as a
project. It exists because the pipeline lived first in a spreadsheet and then
in a separate CRM that could not see projects, allocations or the P&L. The CRM
serves a fourth group: **the people who sell**. Nunnari Labs and DeepWeaver
sell as one team; Nunnari Academy's B2B team sells as another. Some of these
people do not work for Nunnari Labs. They sign in to the CRM and see nothing
else.

The CRM is divided into workspaces, one per sales team, and no CRM record
crosses from one workspace to another. Workspaces exist only inside the CRM.
Leave, time, projects and money remain one company's records, as before.

This document is the highest-authority governing document for this project.
All implementation decisions, architectural choices, and tradeoffs MUST comply
with the principles described here.

---

## The Journeys

### The Employee's Journey

Deepika has a dentist appointment on the 28th and will be unreachable all
morning. She opens the portal on her phone, taps the 28th, chooses "Casual
leave" and "Half day", types "Dentist appointment", and confirms. Three
interactions. Her remaining casual-leave balance drops by half a day in front of
her before she confirms, so she never has to do the arithmetic herself. Her lead
is notified immediately.

Tarun wakes with a fever on a Friday. He marks today as sick leave, full day.
The system accepts it despite being same-day, because sick leave is by nature
unplanned and the rules for it are not the rules for a planned holiday.

Devansh marked the 1st as work from home and then went to the office anyway. At
21:00 that evening he removes the booking and the day returns to his allowance.
On the 2nd, the same attempt is refused — the day is closed. That boundary is
what makes the record trustworthy.

Deepika also keeps her own work in the portal. She types "send the draft to
the client fri" into the box at the top of any page, sees it read as due
Friday before she saves, and finds it under This week in her task list. A
task she keeps for herself is seen by her and nobody else — not her lead, not
an admin. A task about a project is seen by the people who run that project;
a task never carries hours, and her day log stays the only record of her
time. When someone gives her a task with a stated outcome, she submits it and
that person signs it off. The portal's agent may remind her of it, at most
once a working day and never on a day she is away; it reads only tasks that
carry an outcome, and never a task she keeps for herself.

### The Lead's Journey

A lead opens the team view and sees today without navigating or filtering: who
is on casual leave, who is sick, who is working from home, who is present, and
which of those absences are agreed versus merely requested. When one of their
reports files a request, it reaches them where they already are — Slack, with
email as the fallback — carrying enough detail to decide without opening the
portal. They approve, or they reject with a note explaining why.

A lead is also an employee. They book their own leave the same way anyone does.

### The Admin's Journey

Vinita declares 15 August as Independence Day, once, and it applies to everyone
and consumes nobody's allowance. She sets the month's work-from-home allowance
and every employee's balance reflects it. She creates accounts — nobody signs
themselves up — assigns each person to a lead, and deactivates people who leave
without destroying the record of what they took.

### The Seller's Journey

Tamil co-founded DeepWeaver and is not on the Nunnari Labs payroll. Tamil signs
in with Google and lands on the CRM's Today list: replies owed, deals whose
next step is due, companies that have gone quiet. There is no leave calendar,
no timesheet and no colleague's salary anywhere in Tamil's view, because for a
CRM-only account those pages do not exist.

Tamil moves a deal to Proposal, and the portal shows a planned project for it,
so whoever plans staffing sees the work coming before it is won. When the
client signs, the deal is marked won and the project becomes confirmed; only a
manager or admin confirms its revenue. If the client walks away, the planned
project is archived and the people pencilled in on it are free again.

Sanjeev runs the Academy's workspace and invites the Academy sales reps into
it. None of them can see a Labs deal, and nothing Sanjeev does reaches a Labs
record or a portal account outside the CRM.

Tamil keeps the CRM's tasks and private reminders in one task list. A task on
a deal is the same task on the deal, in Today and in that list: ticking it
done in one place ticks it done everywhere, and every member of the workspace
sees it, as every CRM task. A private reminder stays Tamil's alone.

---

## Core Principles

### I. Security-First (NON-NEGOTIABLE)

This product stores the stated reason for every absence. A sick-leave reason
is health information about a named colleague, written in their own words. A
leak is not an abstract compliance event — it is one person's medical situation
becoming office conversation. Reasons are readable by exactly three parties: the
person who wrote it, their assigned lead, and an admin. Nobody else, ever, and
that includes aggregate or export views.

- All user input MUST be validated and sanitized at system boundaries
- Every API route MUST enforce authentication; public endpoints are
  intentionally unauthenticated but MUST be rate-limited and validated
- Secrets MUST NOT appear in version control under any circumstances — use
  environment variables in all environments
- Supabase Row Level Security (RLS) MUST be enabled on every table, in the
  same migration that creates it. The browser reads and writes no data
  through Supabase (§IV), so a new table carries no policy and no grant to
  `anon` or `authenticated`, as every table since `010`; the backend, whose
  service role bypasses RLS, decides who may see each row, and a private
  record is guarded by one backend function and a test that tries every
  route and tool. A table that is ever opened to the browser MUST have its
  RLS policy defined in the migration that opens it
- Role and reporting-line checks in RLS policies MUST go through the
  `SECURITY DEFINER` helper functions in `supabase/migrations/003_rls_helpers.sql`
  — `public.is_admin()`, `public.is_lead()`, `public.is_lead_of(uuid)`,
  `public.current_app_role()`. Inlining a `SELECT ... FROM profiles` subquery into a
  policy ON `profiles` causes silent recursion that PostgreSQL reports as NULL,
  which RLS treats as deny — it presents as login breaking and rows vanishing,
  and is very hard to diagnose
- The audit log is append-only at the database level, not merely by convention:
  `UPDATE` and `DELETE` are revoked and a trigger rejects them. Every booking
  state transition and administrative action MUST be written to it
- A CRM-only account MUST be refused by every non-CRM page, route and tool,
  and MUST NOT appear in any portal people list, report, reminder or job
- No CRM query, search, total or tool response MAY return data from a
  workspace the caller is not a member of
- The Next.js server-side catch-all proxy (`/api/proxy/[...path]`) is the
  ONLY path through which the browser may reach the FastAPI backend — the
  backend URL (`BACKEND_URL`) is a server-side secret and MUST NOT be embedded
  in any client-side bundle or exposed via a `NEXT_PUBLIC_` variable
- OWASP Top 10 vulnerabilities MUST be actively prevented; SQL injection is
  mitigated by the Supabase client's parameterised query builder; XSS by
  React's default escaping
- Storage buckets are private by default; only service-role reads are
  permitted from the backend, and the browser receives signed URLs, never
  direct storage paths belonging to another user

### II. Simplicity (YAGNI)

The journeys described above are the product. Anything that does not serve one
of them is not the product.

- Every feature MUST trace back to a concrete need in one of the journeys
- No speculative abstractions — do not design for a hypothetical user who has
  not asked for anything
- Prefer standard framework capabilities over custom solutions
- Three similar lines of code are preferable to a premature abstraction; do
  not create a helper until you have three genuine callers
- If a new dependency can be replaced with fewer than 50 lines of clear code,
  replace it; each dependency is surface area for vulnerabilities and breaking
  changes

### III. Data Integrity

- All schema changes MUST be expressed as numbered migration files in
  `supabase/migrations/`; never make ad-hoc schema changes in the Supabase
  dashboard. Hand-applied SQL that is not committed causes production/repo
  drift, and the drift is invisible until a fresh database is built
- Migrations MUST be written to be reversible where possible; if a migration
  cannot be reversed, this MUST be explicitly noted in the file with rationale
- Existing migrations are immutable once applied
- A booking becomes immutable once its own date has passed, evaluated
  server-side in Asia/Kolkata. This is the integrity rule the whole product
  rests on: without it, a person can take a work-from-home day and then delete
  the record to reclaim the allowance. Client clocks MUST NOT be trusted for
  this check
- Balances MUST be derived from the booking ledger, never stored as a mutable
  counter. A counter drifts silently; a ledger can be recomputed and audited
- All write operations that touch multiple tables MUST be transactional where
  the database supports it
- API responses MUST NOT expose internal UUIDs of records the requesting user
  does not own, stack traces, or backend error messages verbatim

### IV. Clear Boundaries

Three layers. Three responsibilities. They do not blur.

**The Next.js Frontend** is a rendering and interaction layer. It uses
Supabase only for sign-in and the session; it reads and writes no data from
Supabase directly. All data goes through the FastAPI backend via `backendFetch`.
It contains no business rules. It has no knowledge of the backend's physical address — all
backend calls go to `/api/proxy/...` and the Next.js server resolves the real
`BACKEND_URL`.

**The FastAPI Backend** owns the logic. It uses the Supabase service-role
client, which bypasses RLS, because it is trusted server-side infrastructure —
which means it MUST enforce its own authorization before touching the database.

**Supabase** is the single source of truth. PostgreSQL holds all persistent
state, Auth all identity state, Storage all files. No other database or file
store is permitted. The CRM stores links to files kept in Google Drive; it
holds no files itself, so Drive is not a file store of the portal's.

Each layer MUST be independently deployable. A backend deployment MUST NOT
require a simultaneous frontend deployment, or vice versa. API contracts
between layers MUST be defined in code (Pydantic models on the backend,
TypeScript interfaces on the frontend) before implementation begins.

### V. Observability

- Every API endpoint MUST log: method, path, HTTP status, duration, and the
  authenticated user's ID (never their personal data)
- Every background task MUST log its inputs, the decision it took, and the
  latency of any external call it made
- Structured JSON logging MUST be used throughout the Python backend via a
  single named logger; log lines MUST be parseable by standard aggregation
  tools
- All errors returned from the backend to clients MUST follow RFC 7807 Problem
  Details format: `type`, `title`, `status`, `detail`; stack traces MUST NOT
  appear in API responses

---

## Technology Constraints

The following stack is locked in. Do not introduce alternatives without
documented justification and explicit agreement.

### Frontend
- Next.js (App Router) with TypeScript in strict mode
- Tailwind CSS + shadcn/ui for styling and primitives
- `@supabase/ssr` for auth; session refresh happens in middleware
- Server Components by default; `"use client"` only where interaction requires it

### Backend
- Python 3.11+ with FastAPI
- Celery + Redis for background work
- Pydantic for all validation; `pydantic-settings` for configuration
- ruff for linting and formatting

### Infrastructure
- Supabase for PostgreSQL, Auth, and Storage
- Docker for the backend; Netlify for the frontend

---

## Development Workflow

Features are developed following the specify → plan → tasks → implement cycle.

- All schema changes are new, numbered migration files; existing migrations
  are immutable once applied
- Frontend MUST pass `pnpm build` (which includes strict TypeScript
  type-checking) before a PR is ready for review
- Backend MUST pass `ruff check` and `ruff format --check` before a PR is ready
- Tests MUST pass where they exist
- Every PR MUST describe what changed, why, and which journey it affects
- Code review is required before merging to main
- No direct pushes to main; no force pushes to main
- Commits MUST be atomic and descriptive; one logical change per commit

---

## Governance

This constitution is the highest-authority document for this project. All
plans, PRs, and architectural decisions MUST be evaluated against it.

**Amendments** require documented rationale and explicit agreement. Version
following semver:
- **MAJOR**: Removal or redefinition of a Core Principle
- **MINOR**: New principle, new section, or material expansion
- **PATCH**: Clarifications, wording fixes, and factual updates

**Conflicts**: When a proposed feature conflicts with a principle here, the
principle wins. If a genuine exception is required, it MUST be documented in
the relevant plan's Complexity Tracking section with a written justification
that has been explicitly reviewed.

**Compliance**: Every plan produced for a feature in this codebase MUST
include a constitution check:
1. Does this serve one of the journeys?
2. Does it comply with Security-First and Clear Boundaries?
3. Does it preserve Data Integrity — no schema changes outside migrations, no
   cross-tenant data exposure?

---

**Version**: 1.4.0 | **Ratified**: 2026-09-04 | **Last Amended**: 2026-12-01
