# How the sales CRM works

How the CRM works *today*. What it must do lives in
[`specs/007-crm/spec.md`](../../specs/007-crm/spec.md), the tables and
database functions in [`data-model.md`](../../specs/007-crm/data-model.md),
the routes and tools in [`contracts/api.md`](../../specs/007-crm/contracts/api.md);
why, and the rules it may not break, live in the constitution. The
intelligence layer (summaries, the Review Queue, meetings, enrichment, AI
fields, the follow-up rules, contact recency) is specified in
[`specs/009-crm-intelligence/`](../../specs/009-crm-intelligence/spec.md)
and described [below](#the-intelligence-layer). Automatic email capture
(Primary and Sent mail without a label, discovery of new leads) is specified
in [`specs/010-email-capture/`](../../specs/010-email-capture/spec.md) and
described under [Email sync and capture](#email-sync-and-capture) and
[Email capture's discovery](#email-captures-discovery-spec-010).

The CRM is a second application inside the portal: its own pages under
`/crm`, its own routes under `/api/v1/crm/`, its own `crm_*` tables, and a
narrow, deliberate set of places where it touches TVA (the time, leave and
projects side). Two workspaces exist, Nunnari Labs (`labs`, linked to TVA)
and Nunnari Academy B2B (`academy`, not linked). Nothing ever crosses from
one workspace to the other.

---

## The shape of it

```
  browser (/crm/<workspace>/…)
     │  Supabase access token, or a personal token (nunp_…)
     ▼
  Next.js  ──  /api/proxy/[...path]          ← still the only route to the backend;
     │                                          it now carries uploads ≤ 4 MB and
     │                                          CSV/JSON downloads (FR-CRM-CHG-08)
     ▼
  FastAPI  ──  app/api/deps.py               ← who you are (staff or crm_only)
     │         app/api/crm/deps.py           ← the CRM guard: workspace + role
     │         app/domain/crm/*              ← the rules, pure
     │         app/services/crm/*            ← gather rows, build a plan
     │         app/services/crm/store.py     ← the only module that touches crm_* tables
     ▼
  Postgres ──  crm_apply / crm_deal_transition / …   ← one transaction per write;
               audit trigger, workspace-scoped references, re-checks
```

Claude reaches the same routes: every `crm_*` MCP tool is one in-process call
to a `/crm` route as the token's owner (`app/mcp/crm.py`), so the web app,
the API and MCP pass through the same guard and the same rules (D3).

## The request path and the CRM guard

`app/api/deps.py` authenticates every request once (`_authenticate`: session
or personal token → an active profile) and then splits:

| Dependency | Who passes | Used by |
|---|---|---|
| `current_user` (and `LeadDep`, `ManagerDep`, `AdminDep`, …) | staff only; a `crm_only` account gets 403 "This account is for the CRM only." | every TVA route, unchanged |
| `any_account` | staff and `crm_only` | the shared allow-list only: `GET /me`, personal tokens, the OAuth consent routes |
| `crm/deps.py` `crm_context` | any member of the named workspace | every `/api/v1/crm/` route |

**Deny by default for `crm_only`.** Because the TVA dependencies kept their
names and gained the refusal, a new TVA route refuses CRM-only people without
anyone remembering to. `tests/test_crm_only_refused.py` walks `app.routes`
and fails on any route it cannot classify; the allow-list is a constant in
that test, so widening it is a visible change. Every TVA people population
(bench, resources, utilisation, team day, digests, nudges, balances, …)
leaves CRM-only accounts out because `services/supabase.list_profiles`
does unless a caller passes `include_crm_only=True`, which only the Admin
People list, the TVA admin CRM panel and the audit name lookup do.

**The workspace.** `crm_context` reads the `workspace` query parameter (a key
such as `labs`, or an id). A workspace the caller is not a member of is
answered 404 "No such workspace.", the same as one that does not exist. With
no `workspace`, a read uses the caller's last-used workspace; any other
request from a member of more than one workspace is refused 422 naming their
workspaces (D13), so a write never lands where the person did not mean it.

**The role.** Admin, Member or Viewer, per workspace. What each may do is one
pure table, `domain/crm/permissions.py` (`may(role, action, *, owns,
is_assignee)`). A TVA role grants nothing in the CRM; only a membership does.
A TVA admin who is in no workspace administers memberships from the TVA
Admin "CRM workspaces" panel (`/api/v1/crm/tva-admin/…`), guarded by the TVA
admin role, not by a membership.

**Another workspace's record is 404.** Every store read takes `workspace_id`
first and filters on it, so a record of Academy named while acting in Labs is
"not found", exactly like an id that does not exist.
`tests/test_crm_isolation_sweep.py` checks every route with an id in its
path, every list, search, Today, export, dashboard and bell, the digest
builders and every `crm_*` tool.

## The browser has no table

Every table in `public`, TVA's and the CRM's, has row-level security on and
no grant at all to `anon` or `authenticated` (025 revoked them). The browser
signs in with Supabase Auth and then reads nothing from Supabase: every byte
of data goes through the proxy to FastAPI, which holds the service-role key.
No Realtime either; the bell polls `/api/v1/crm/notifications/unread-count`.
`tests/db/test_crm_security_db.py` reads the catalogue to prove it for every
table, including ones added later.

The backend's service-role key **bypasses row-level security**. The guard in
`api/crm/deps.py` and the `workspace_id` filters in `store.py` are what keep
workspaces apart in Python; the database functions below hold the same line
again, so a Python bug cannot write across workspaces.

## The write path and the audit trigger

```
route ─▶ service: load rows ─▶ domain: decide ─▶ plan ─▶ store.rpc(fn, {p_actor, p_plan})
                                                          │  one transaction
        set_config('crm.actor', actor, true) ◀────────────┘
        INSERT / UPDATE / DELETE crm_*  ──AFTER trigger crm_audit_row──▶ audit_log
        TVA rows (projects, phases, milestones, allocations) + their own audit rows
        RAISE CRM04 / CRM09 / CRM22 ──▶ store.refusal_for ──▶ 404 / 409 / 422
```

- **Every CRM write is one database function call.** Plain creates, updates,
  soft deletes, restores and link rows go through `crm_apply(actor, ops)`;
  anything with side effects has its own function (below). The service never
  writes a `crm_*` table with a plain PostgREST insert.
- **The actor** is `{user_id, kind: user|system|import|sync, channel:
  web|mcp|null, workspace_id}`, built from the `CrmContext`, never from the
  request body. `crm_apply` stamps `workspace_id` on every insert and refuses
  an update, delete or restore of a row in another workspace.
- **The audit trigger** `crm_audit_row` (on every CRM record and config
  table) writes one `audit_log` row per changed row, in the same transaction,
  with the workspace, actor kind, channel and the before and after values. A
  write with no actor set is refused: "A CRM change must be made through the
  CRM." The logs (`crm_stage_history`, `crm_job_runs`, `crm_notifications`,
  `crm_digest_sends`, the email log, `crm_import_runs`) and the static field
  registry have no audit trigger; the security test names them.
- **Stale edits.** A plan carries the `updated_at` the person saw; the
  function refuses CRM09 "This record changed while you were editing it;
  reload and try again." if the row moved on.
- **Refusals** come back as Postgres error codes and are mapped to sentences
  written in Python (`store.refusal_for`): CRM04 → 404, CRM09 → 409, CRM22 →
  422, a unique violation → 409 with its own sentence. No Postgres message
  reaches a client; anything else is logged and becomes the generic 500.
- **The audit `channel` is a label, never a permission.** `_authenticate`
  sets it to `mcp` only when the in-process MCP bridge sends the per-process
  key (`X-Portal-Channel-Key`, compared with `hmac.compare_digest`), else
  `web`. The proxy never forwards `X-Portal-*` headers. No authorization
  decision reads the channel.

## References stay inside the workspace

Every `crm_*` table that is referenced has `UNIQUE (workspace_id, id)`, and
every reference between `crm_*` tables is a composite foreign key on the pair,
`(workspace_id, company_id) REFERENCES crm_companies (workspace_id, id)`, so
a row in Labs cannot point at a row in Academy whatever the code does. The
references that cannot be foreign keys (the polymorphic `record_type` /
`record_id` of Drive, task, note and email links, favourites and
notifications, and the `channel_ids` option array) carry the
`crm_check_refs()` trigger, which raises CRM04 when the target is missing or
in another workspace. The security test reads `pg_constraint` and `pg_trigger`
to hold every reference to one rule or the other.

## Transition functions and their re-checks

The plan is built in Python, where the rules are tested with fakes; the
function writes it atomically and **trusts none of its ids**:

| Function | Does |
|---|---|
| `crm_deal_transition` | every deal write with side effects: a stage move (history, probability, the company's lead stage, open tasks closed on a loss), the Labs project create / probability sync / confirm (the handoff) / archive and release / reopen |
| `crm_link_project` | links a deal to an existing TVA project (FR-CRM-TVA-18) |
| `crm_merge_companies` | moves people, deals, tasks, notes, links, campaign members and the project link to the survivor; the merged company goes to Trash |
| `crm_purge` | permanent delete, with what hangs off the record |
| `crm_invite`, `crm_remove_membership`, `crm_convert_account` | accounts and memberships, under row locks |

Each locks the rows it changes `WHERE workspace_id = actor.workspace_id`,
works out the deal's project from `projects.source_opportunity_id` (never
from an id in the plan), requires the workspace to be `tva_linked` for any
project action, and re-checks who may do the TVA part (next section). A
caller added later (bulk, import, MCP) therefore cannot get around a rule by
building a different plan.

## Redaction

A Viewer receives no amount anywhere: deal `amount`, `amount_in_inr`,
`weighted_amount`, the FX rates, a campaign's budget and the figures derived
from its deals, and the TVA-derived `revenue`, `suggested_inr` and
`existing_tva_revenue`. The currency code stays.

- `domain/crm/objects.py` marks the amount fields; `services/crm/present.py`
  omits them for a Viewer from records, timelines (an amount change shows as
  a change, without values), search hits, kanban group headers, table
  footers, the bell and the digests.
- A Viewer filter, sort, grouping, total or column on an amount is refused
  422 "Viewers cannot filter, sort or total by amount.", in Python and again
  inside `crm_query` (`p_redact`). A shared view with an amount condition
  opens for a Viewer with the condition removed and a notice.
- Viewers cannot open the dashboard or export at all.
- Nothing is redacted in the MCP layer: the tools return what the routes
  return, so the same rules apply.

`tests/test_crm_redaction_sweep.py` walks every answer a Viewer can get, from
every route and every read tool, with its own written-out list of amount
names, so an omission in production cannot hide itself.

## TVA integration (Labs only)

A Labs deal drives one TVA project through its life; an Academy deal never
touches TVA.

| Deal | TVA project |
|---|---|
| Moves to Proposal | a **tentative** project is created with the deal's probability (a name clash is refused, naming the project, offering rename or link) |
| Probability changes while open | the project's probability follows |
| Closed Won (the handoff) | the project is **confirmed** with its lead and phase dates; revenue and milestones (INR) only when the person is a TVA manager or admin, otherwise a "Confirm revenue and milestones" task for the Labs admins |
| Closed Lost | the project is archived and its allocations **released** (who, when, why) |
| Reopened from Lost | the project is unarchived and exactly those allocations un-released |

TVA writes made by a deal move are done as the **system actor, stamped with
the person** (D8): the TVA audit row reads "*Name* (via CRM deal)". For a
linked project, the TVA Projects page and `update_project` refuse status and
probability, and archiving while tentative: "Managed by CRM deal *name*."
(the deal's name only for Labs members).

**Who may link a project.** Linking a deal to an existing TVA project (a
name clash resolved by link, an imported deal's Link TVA project, the
linkable-projects list) is for staff TVA managers and admins only, checked in
the service and again in `crm_deal_transition` / `crm_link_project` from the
actor's profile. Without that, a Member could adopt someone's tentative
project by naming a deal after it, then archive it and free its people with a
Lost move.

**Readers.** Every TVA reader of allocations (forecast, resources, bench,
over-allocation, hiring signal, utilisation, planned cost and the P&L,
project health, the CEO dashboard, digests, Home, the allocatable picker)
counts only allocations that are not released and not on an archived project,
through `services/supabase.list_counting_allocations`. An archived tentative
project also drops out of the P&L pipeline. This applies to every archived
project, not only CRM ones.

## Capacity

`services/capacity.py` is the one capacity service (FR-CRM-CHG-17): per week,
**supply** (each staff account's contracted hours between joining and leaving,
less the holidays that apply to them and their approved leave) and **demand**
(counting allocations, tentative apart from confirmed). TVA's forecast and the
CRM's capacity check (`GET /crm/capacity`, the Pipeline panel and the
dashboard) both read it. The CRM shows tentative and free hours per week,
and hides a week with fewer than three contributors, so no one person's
availability can be read off it.

## Background jobs and queues

All on the existing Celery worker and beat, except Gmail pages and the AI
jobs ([below](#worker-and-queue)):

| Job | Schedule | Queue |
|---|---|---|
| `crm.purge_trash` (90 days) | 01:10 daily | default |
| `crm.recompute_flags` (follow-up and deal-health flags, stale-deal notices) | every 30 min | default |
| `crm.digest_tick` (daily digest at 09:00 the person's time, weekly admin digest on Mondays, task reminders) | every 15 min | default |
| `crm.email_sync_tick` | every 15 min | default; enqueues pages |
| `crm.email_sync_page` (one page of one mailbox) | enqueued | `crm_sync`, served only by the `worker-crm-sync` service |
| `crm.capture_thread` (file one conversation that became known; spec 010) | enqueued by `crm_ai.capture` and by approving a `new_lead` | `crm_sync`, served only by `worker-crm-sync` |

Every run writes `crm_job_runs`; three failures in a row alert the workspace
admins once. Lateness is checked when read: admins see stale jobs on Today,
and `GET /health/jobs` answers 503 while any job is more than twice its
interval late, for an external monitor. Digests go out exactly once per
person per day (`crm_digest_sends` is claimed before sending); out-of-app
messages use the portal's `notify.deliver` (Slack DM, email fallback).

**Gmail sync is inert until switched on.** The service-account key
(`GOOGLE_SERVICE_ACCOUNT_JSON`) lives on `worker-crm-sync` only; the API,
beat and the shared worker hold just the non-secret `CRM_GMAIL_CONFIGURED`
flag. Only subjects, participants, direction and time are stored, never a
message body. Two readers of a message's text exist, both on `worker-crm-ai`
(below): the summariser and email capture's discovery job. Each holds the
text in memory and stores none of it.

### Email sync and capture

Spec [`010`](../../specs/010-email-capture/spec.md) adds a **capture
source** to each mailbox (`crm_mailboxes.capture_source`): `labels`
(*Labels only*, the default and `007`'s behaviour) or `primary_sent`
(*Primary and Sent*), with a `capture_start_date` (default 1 April 2026).

- **Capture is a wider label set, not a second sync.**
  `domain/crm/capture.py` `scan_labels` returns the configured labels in
  `labels` mode, and adds Gmail's `CATEGORY_PERSONAL` (the Primary tab) and
  `SENT` in `primary_sent` mode. Backfill, history, removal and reconcile
  already work by label, so `email_sync.sync_page` walks the wider set with
  the code `007` built. A message is in scope when it carries one of those
  labels and is in neither Trash nor Spam (`capture.in_scope`); a message
  moved out of Primary leaves scope and its stored copy is removed unless it
  still carries a configured label, and a message put in Trash or Spam leaves
  scope whatever its labels. Updates, Social,
  Promotions and Forums are never read.
- **Backfill window.** `capture.capture_after`: the start date at 00:00 IST
  for `primary_sent`, else `007`'s 90 days. Changing the email, labels,
  capture source or start date resets the cursor. Switching back to *Labels
  only* sets `reconcile_after` to the old start date, so the reconcile
  removes unlabelled captured mail back to that day.
- **Hand labels win.** A message carrying a configured label goes through
  `007`'s path unchanged: stored, linked, automation 2, bulk mail stored with
  `is_auto`. A message reached through Primary or Sent alone gets three new
  rules in `_take`: bulk or automated mail (`List-Unsubscribe`,
  `Precedence`, `Auto-Submitted`, a no-reply sender, a delivery report,
  Google Calendar's notices; `capture.is_bulk`) is skipped and stores nothing;
  automation 2 does not run on it; and when no outside participant is a
  known person or company domain it is **not stored**.
- **Discovery candidates.** Unknown, unlabelled mail leaves one
  `crm_capture_candidates` row per conversation (mailbox, Gmail thread id,
  latest message id and time; no address, no subject), upserted by
  `crm_capture_mark`, which moves only forward and returns a re-opened
  conversation to `pending`. Known mail is stored and linked exactly as
  labelled mail is, with no review and no Claude call.
- **Deal documents.** At the end of each history pass on a `primary_sent`
  mailbox, `email_sync._deal_documents` runs one Gmail search per document
  kind (`capture.DEAL_DOC_QUERIES`: SOW, proposal, quotation, MSA, purchase
  order; `filename:` queries returning ids only) over Primary, Sent and the
  configured labels since `docs_checked_at` (at most 14 days back on the
  first search). Each match from a known company with an open deal becomes a
  `deal_signal` Review Queue item: sent by us suggests *Proposal, proposal
  sent on* that date, received suggests *possibly Closed Won*. A search
  error is counted (`deal_doc_failed`) and retried next sync; the page
  itself succeeds. The signal is stored through the same company grouping as
  discovery's (`capture:deal` key, an entry with `origin = "deal_document"`;
  see [One suggestion per company](#one-suggestion-per-company-010-revision-1)),
  so a document and a discovery signal for one company make one item.
- **Invitations from outside people** (010 Revision 1, FR-CAP-INV). A
  message whose subject starts *Invitation:*, *Updated invitation:* (with or
  without "with note") or *Invitation from Google Calendar:*
  (`capture.is_invitation`) and whose participants include someone outside
  our domains is ordinary mail: `is_bulk(headers, sender, outside)` runs
  every other bulk check first (`List-Unsubscribe`, `Precedence`, auto-reply,
  delivery report, a no-reply sender other than Google Calendar's), and only
  then lets the invitation through, overriding just the subject, the
  calendar-sender rule and that sender's `Auto-Submitted`. For an invitation
  sent by Google Calendar's address, `email_rules.classify` adds the
  `Reply-To` address (the organiser) to the participants, and
  `capture.outside_people` drops the calendar sender itself, so matching, the
  ignore lists and grouping see only the organiser. A known organiser's
  invitation is filed and moves Last inbound and New → Contacted like any
  message, but is stored `is_auto` (with a transient `is_invite` that
  `email_rules.latest` and `contacted` read), so no flag (Reply owed,
  Client silent) counts it: the owner's RSVP is a skipped notice and would
  otherwise leave every client's meeting owing a reply. An unknown one marks
  a discovery candidate. Responses (*Accepted:*, *Declined:*, *Tentatively
  accepted:*) and *Canceled event:* from any sender, anything else from
  Google Calendar's sender (*Proposed new time:*, reminders, cancellations
  with a note), and invitations between colleagues only stay skipped
  (`capture.is_calendar_notice`); a person's own "Notification: …" is mail. Guests named only in the invitation's body are not read
  (FR-CAP-INV-06): a colleague's invitation to outside guests is
  internal-only on the owner's copy.
- **The one invitation rescan.** Invitations were skipped before Revision 1
  without a marker, so each capturing mailbox runs `email_sync._rescan_invites`
  once, in the incremental branch after deal documents and in its own
  `try/except`: a Gmail search (`capture.invite_rescan_query`, ids only, since
  the capture start date, Primary, Sent and configured labels) of at most
  `INVITE_RESCAN_PAGES = 5` pages of 100 a sync, no page started once
  `INVITE_RESCAN_SECONDS = 120` have passed. Stored ids are skipped before any
  metadata read; each kept invitation goes through `_take`. The page token is
  saved in `crm_mailboxes.invite_rescan_token` after each page and the finish
  in `invites_rescanned_at`; the API never resets either, and neither is
  audited (`crm_audit_row`, re-copied in 074). A failure keeps the token for
  the next sync (`invite_rescan_failed`); a saved token Gmail refuses as
  invalid is cleared and the rescan starts again (`invite_rescan_restarted`),
  which is safe because stored mail is skipped and a candidate only moves
  forward.
- Sync counts gain `skipped_bulk`, `candidates` and `deal_signals`, and with
  Revision 1 `invites_rescanned`, `invite_rescan_failed` and
  `invite_rescan_restarted`. With
  every mailbox on `labels`, as migration 071 seeds, the sync behaves exactly
  as `007` built it.

## The MCP tools

Twenty-two `crm_*` tools (`app/mcp/crm.py`): `crm_workspaces`, `crm_today`,
`crm_search`, `crm_get`, `crm_list`, `crm_create`, `crm_update`,
`crm_move_stage`, `crm_handoff`, `crm_set_next_step`, `crm_add_task`,
`crm_complete_task`, `crm_add_note`, `crm_merge`, `crm_import`,
`crm_campaign_members`, `crm_dashboard`, `crm_run_email_sync`, and spec
009's `crm_review_list`, `crm_review_decide` and `crm_thread_summary`, and
`crm_options`, the workspace's option lists. Each is one
route call. Each description opens with who may call it, in capitals; every
write says CONFIRM FIRST and is annotated as a write (destructive for a
stage move, the handoff and a merge). Every tool takes an optional
`workspace`; the route applies D13. CRM routes are exempt from spec 004's
"one tool per route" rule (FR-CRM-CHG-07); `tests/test_crm_mcp.py` holds the
set to exactly these twenty-two.

A write that takes an option (any `*_id`/`*_ids` list field, a lost reason,
a contact's role) accepts its id, key or label, any case:
`records.find_option` resolves it and the id is stored; a miss is refused
with the list's active options (`records.not_an_option`). The web app's
routes get the same.

## The intelligence layer

Spec 009 teaches the CRM to read: labelled email threads and Fireflies
meetings become short summaries and meeting notes, companies fill in a
profile from their own website, Admin-defined AI fields describe companies
and deals, and four follow-up rules point at work that needs doing. One rule
runs through all of it: **AI suggests, a person approves.** Generated output
is kept only in an AI-labelled place (a summary, an enriched value, an AI
field value, a meeting note written by the sync actor) or as a Review Queue
item; nothing generated ever changes a person-entered field, a stage, an
owner, an amount, a next step or a task by itself, and nothing is sent to a
client.

### Worker and queue

```
beat ─▶ default queue ─▶ worker (shared)      crm.recompute_flags: flags (R-2's Stuck in stage,
                                              contact recency) and automations (R-1, R-3, R-4
                                              detection; R-1 enqueues crm_ai.followup_draft with ids)
     └▶ crm-ai queue ─▶ worker-crm-ai          crm_ai.summaries, crm_ai.meetings, crm_ai.enrichment
        (concurrency 1)                       (+ crm_ai.enrichment_batch), crm_ai.ai_fields   every 15 min
                                              crm_ai.review_expiry                             01:30 daily
                                              crm_ai.followup_draft                            enqueued
                                              crm_ai.capture (spec 010)                        hourly at :07
```

- Every model, Fireflies and full-message Gmail call runs on the
  **`worker-crm-ai`** service (`PROCESS_TYPE=worker_crm_ai`, `celery -A
  app.worker worker -Q crm-ai --concurrency=1`). `app/worker.py` routes
  `crm_ai.*` to the `crm-ai` queue in its own block after `007`'s and
  `008`'s. It is the only process holding `ANTHROPIC_API_KEY` and
  `FIREFLIES_API_KEY`; the shared worker runs no AI task, and Gmail sync
  pages stay alone on `worker-crm-sync`, so the sync lock is never held
  during a model call.
- One task at a time is deliberate: budget overshoot is bounded by the one
  call in flight. Enrichment works in batches of at most ten companies that
  chain sixty seconds apart, so summaries and meetings run between them.
- Tasks carry only ids and workspace ids and store no result
  (`ignore_result=True`), so no text reaches the broker or the result backend.
- Each job writes one `crm_job_runs` row per workspace per tick under the
  names `summaries`, `meetings`, `enrichment`, `ai_fields`, `review_expiry`,
  `followup_drafts` and spec 010's `capture`, and appears in Settings → Jobs with the usual
  failure alerts and lateness checks. One failing thread or company is a
  count inside the run (`failed_items`), not a failed run. The `automations`
  job (relabelled "Automations") checks each of its switches separately and
  is `skipped` only when all are off.
- Meetings are one task for both workspaces (one Fireflies poll), still
  recording one run per workspace. Attendee emails are matched before any
  transcript is fetched: no match, or a match in two workspaces, fetches
  nothing and creates nothing (the run counts the second case as skipped).

### The one call wrapper

Every model call of every job goes through `services/crm/ai.py` `call()`;
`services/crm/claude.py` is the raw-HTTP Messages client underneath (no
vendor SDK, timeouts set, one structured JSON log line per call with status,
latency and tokens, never content). In order, `call()`:

1. refuses unless the job's phase is on in the workspace's `ai` setting
   (skipped "Switched off");
2. refuses unless both rate settings are set (skipped "AI rates are not
   set");
3. refuses once month-to-date estimated spend, by Asia/Kolkata calendar
   month, reaches the workspace's budget (skipped "AI budget reached", with
   one bell notice and one message to the workspace's Admins that month);
   a budget of zero, the seed, means nothing runs;
4. builds the prompt from fixed rules, the job's instruction and each input
   as a quoted data block with an instruction never to follow it, phone
   numbers removed and no amounts sent;
5. makes one structured-output call and writes one `crm_ai_usage` row
   (tokens, estimated cost, outcome; no text);
6. validates the answer against the job's strict output model, asking once
   more on an invalid answer; a second invalid answer fails the item with
   one of four fixed reasons;
7. masks every money figure and drops every link except the allowed kinds
   in every string of the answer, so no job can forget to.

Any other exception becomes `SafeError`, a fixed sentence naming the step and
the exception type ("AI call failed: HTTPStatusError"), never `str(exc)`, a
response body or a traceback.

**Cost is workspace administration.** Spend lives only in `crm_ai_usage`,
which only that workspace's Admins read (`GET /crm/ai`, Settings → AI).
Job-run counts hold item counts only, so a TVA admin who sees job-run
metadata never sees cost. The rates are configuration on `worker-crm-ai`
(which estimates) and `api` (whose `GET /crm/ai` reports
`rates_configured`).

### No text at rest

Email bodies, transcripts and web pages are read by a `worker-crm-ai` task
into local variables, sent to the model and dropped. They never reach a
table, Storage, a log line, the queue, the result backend, a job-run record,
an audit row or an error message; only the validated, masked output is
stored. `gmail.message_text()` is the summariser's full-message read, called
only by the summariser (pinned by a test), for only the messages `007` stored
for the thread, with quoted history and signatures stripped before the
prompt. `gmail.thread_text()` is the second, called only from
`services/crm/capture.py` (pinned the same way), for only the messages of a
candidate conversation that survived the rules, the ignore list and the
known check; quoted and forwarded blocks are kept to their first 20 lines.
`services/crm/web_fetch.py` refuses private, loopback and link-local hosts,
connects to the address it checked, follows same-site redirects only
(re-checking each hop) and reads at most five pages of at most 1 MB each.
`tests/test_crm_ai_privacy.py` seeds a unique marker in each kind of text
the jobs must not keep and finds it nowhere afterwards.

### Where the output lives

| Table | Holds |
|---|---|
| `crm_email_summaries`, `crm_email_summary_links` | one latest summary per mailbox and Gmail thread, its watermark, and its links to companies, people and every linked open deal |
| `crm_review_items`, `crm_review_item_deals` | Review Queue items, their owner, the current value of each field they would replace, their dedupe key and status |
| `crm_company_enrichment` | enriched values and status per company, apart from the person-entered fields |
| `crm_ai_fields`, `crm_ai_field_values` | AI field definitions and their values, never on the record tables |
| `crm_ai_usage` | the usage and cost log (not exported) |
| `crm_capture_candidates` (spec 010) | one row per mailbox and Gmail thread awaiting or past discovery: latest message id and time, status, outcome, confidence, classifier version, dry-run flag; a lead's or deal signal's finding only for those two outcomes |
| `crm_capture_dry_runs` (spec 010) | each dry run: started, finished or cancelled, applied, its final counts and the recall check (thread ids and fates, no subject or address) |
| `crm_capture_ignores` (spec 010) | the workspace's ignore list: an address or a domain, who added it, the item it came from |
| `crm_notes` (existing) | Fireflies meeting notes, with a source reference and provenance |
| `crm_companies`, `crm_people` (existing) | `contact_recency`, written by `crm_set_contact_recency` only, so it moves neither `updated_at` nor the audit |

All new tables have RLS on and no browser grants, like every CRM table.
Trash, restore, purge, merge and the workspace export follow the record:
`crm_purge` and `crm_merge_companies` know the new tables.

Every value carries its provenance (source kind, model, time, a link to the
source), and the web app shows an **AI** marker that names it on hover and
focus. Generated text is always rendered as plain text.

### Email capture's discovery (spec 010)

`crm_ai.capture` (`services/crm/capture.py`) asks Claude about the
discovery candidates the sync left. It runs behind the workspace's `capture`
setting (`{"mode": "off" | "dry_run" | "live"}`, seeded off), not behind a
`009` phase: it calls `ai.call(ws, "capture", None, ...)`, so step 1 of the
wrapper is skipped and the rates and budget gates still apply. Before any
Gmail read it skips with a reason when the mode is off, Gmail sync is off,
no active mailbox is on *Primary and Sent*, a dry run is already finished,
or the Gmail key is not set on `worker-crm-ai`.

Per candidate, at most 200 a run, each step only sees what the one before
could not decide:

1. `gmail.thread_meta` (metadata only): messages out of scope are dropped;
   nothing left → `skipped`.
2. Rules: internal-only and bulk messages dropped; nothing left → `skipped`.
3. Ignore list: every outside participant on it by address or domain →
   `ignored`.
4. Known check, message by message as the sync decides: a message naming
   a person or a company domain is known-contact mail. Every message known
   → `known`, and `crm.capture_thread` is queued on `worker-crm-sync` to
   file the conversation. Otherwise only the messages naming nobody known
   go on (a known message not stored yet is still filed).
5. The gate again, then `gmail.thread_text` for those message ids only (at
   most the last 12, all the prompt holds), and one structured call (`DiscoveryOutput`): *new lead*, *deal
   signal*, *other business* or *not relevant*, with a confidence.
6. `crm_capture_record` writes the decision only if the conversation's
   latest message is still the one judged, so a newer message wins and a
   retry re-judges only `pending` rows.

**Dry run.** Started by `POST /crm/capture/dry-run` (`crm_capture_start_dry_run`):
judges every candidate since the start date, oldest first, writing decisions
and findings but no item or record, chaining itself a minute later (guarded
by the Redis key `crm:capture:next`) while candidates remain. When nothing
is pending and every capturing mailbox has finished its backfill, it
computes the **recall check**: each Sales- or Leads-labelled conversation
since the start date, judged as if it had no label, gets a fate (see
[Recall reasons](#recall-reasons-010-revision-1)). The recall applies live's
ignore list and known check before any text: a labelled thread on the ignore
list (`ignored`) or naming only people the CRM holds now (`known_now`, often
made by automation 2 from the label) never reaches Claude. Any mode change
through `PATCH /crm/settings/capture` cancels an open dry run
(`crm_capture_set_mode`); a change to Live also returns every unapplied dry
run decision to pending, so Live judges it again. Starting, applying and
changing the mode take one advisory lock per workspace, so they never
interleave.

**Apply and Live.** `POST /crm/capture/dry-runs/{id}/apply`, within 7 days
of the run finishing, turns its high- and medium-confidence findings into
Review Queue items without a second Claude call and sets the mode to Live
(`crm_capture_apply`). Live is refused until a dry run has been applied. In
Live the job judges newest first and each high- or medium-confidence finding
becomes an item before the decision is recorded; low confidence is recorded
only. A finding's suggested domain and name are checked against existing
companies (exact domain, a sibling domain on another public suffix, `007`'s
name match); a match makes the item *link to the existing company*. A
public webmail address never makes a company domain. Items are grouped by
company (below); a re-judgement that makes no item lets the conversation go
from the item that held it.

**Retention.** `crm.purge_trash` deletes every decided candidate row older
than 12 months (`crm_capture_purge`).

### One suggestion per company (010 Revision 1)

Every capture item is grouped under a **company key**
(`capture.company_key`, pure): `domain:<d>` for the suggested domain,
normalised (never a public webmail domain or a meeting host such as
`zoom.us` or `meet.google.com`, FR-CAP-INV-04); else `name:<n>` for Claude's
own company name, case-folded and whitespace collapsed (never the fallback
the builders make from the domain, the person or the address); else
`email:<address>`; else `thread:<ref>`, the conversation itself. The stored
`source_key` is `capture:<key>`; when that is over 300 characters it becomes
`capture:sha256:<hex>`, the SHA-256 of the key text.

| Item | `source_key` | `dedupe_key` |
|---|---|---|
| `new_lead`, no matched company | `capture:<company key>` | `email_thread\|capture:<key>\|new_lead\|thread` |
| `new_lead` linked to company X | `capture:linked` | `email_thread\|capture:linked\|new_lead\|company:<X>` |
| `deal_signal` on company X (discovery or deal document) | `capture:deal` | `email_thread\|capture:deal\|deal_signal\|company:<X>` |

The linked and deal keys keep the `company:<id>` tail that
`crm_merge_companies` (065) rewrites, so a company merge still moves them.

**Conversation entries.** `source_link` is `{mailbox_id, thread_id,
threads: [entry, …]}`: the top-level pair is the newest conversation's (so
"Open conversation" works as before), and each entry holds the conversation's
`ref` (`gmail:<mailbox_id>:<thread_id>`), the latest judged message id, the
date range, message count, whether the owner replied, its origin
(`discovery`, `deal_document` or `academy_routing`), Claude's reason and
confidence, and the sender's address and names. No body, no subject; `009`'s
90-day tombstone blanks it with the rest of `source_link`. The 8 KB
`suggestion` holds only the totals in `evidence` (conversations, dates,
messages, owner replied, attachments, the newest reason and confidence).
"Newest entry" means the greatest `(latest_at, message_id)`.

**Merging is in SQL** because the job, an apply through the API and the
sync's deal documents can touch one company at once. Every store goes
through `review.capture_group_upsert` (which masks money in
`item.suggestion` and `entry.reason`, as `review.upsert` does) and
`crm_capture_group_upsert` (074). Under the workspace's capture lock (the
one 072's start, mode and apply take), reading each row `FOR UPDATE` and
re-checking `status = 'open'`, it:

1. **skips** (`{skipped: true}`, counted `items_skipped`) when a decided,
   non-superseded capture item lists an entry with the same `ref` and
   `message_id` (or, before 074, had `source_key = ref` and that version): a
   dismissed company comes back only for new mail. An item expired with a
   refusal is not a decision and never blocks;
2. **releases** the conversation from every other open capture item (not for
   a `deal_document` entry, and a `deal_document` entry is never removed, so
   one document sent to two known companies keeps one signal for each);
3. **upserts** by `dedupe_key`, merging the entry into `threads` and
   recomputing the totals; the names, person, stage, `current_values` and
   deal choices are taken **only when the entry is the newest**, so the stage
   and the deals offered always come from one conversation, in whatever
   order signals arrive. Any change raises `revision`, so an approval form
   opened earlier gets `009`'s 409.

A no-item judgement calls `crm_capture_release_thread(ref, '')`: the entry
leaves its item, the totals are recomputed and an item left empty expires
(`review.expired` audit row). `crm_capture_supersede` (073) stays defined
but unused.

**Approvals and refusals at the same time.** Claim (069) and release (068)
do not take the capture lock, so: an upsert that finds its row claimed
inserts a fresh open item on the same key; 074 replaces `crm_review_release`
so that a refused capture item, before it expires, merges its threads into
the open item holding its key; and a refused item that reopens drops every
entry another open item now holds (expiring if none is left).

**Approving a grouped `new_lead`** (`review._new_lead`) creates the company
as before, then one person per distinct entry address (an address already a
person of the workspace is linked to the company; a person under another
company stays there; the newest entry is the suggestion's person, so an
edited address makes no second person), then queues one
`crm.capture_thread` per entry with a mailbox. The result counts `people`
and `threads_filed` (entries whose sender is known after approval: a
person holds the address or the company its domain; an address the
approver edited away is not). An item
from before 074 files its one link. With email sync off, filing stores
nothing, as before.

**Consolidation.** The open items made before 074 (one per conversation;
nine for HearSight in production) are regrouped by `capture._consolidate`
at the start of every tick, right after the Off check and before the other
gates, since it calls neither Gmail nor Claude: with capture Off nothing is
read or changed. Python plans (`capture.consolidation_plan`): each open
capture item's target key from its candidate's stored finding, else from its
suggestion, where a company name equal to its domain, email or person's name
is the builders' fallback, not Claude's, so it keys by domain, then address;
groups of two or more, or a single item on a pre-074 `gmail:` key, need
work. `crm_capture_consolidate` (074) applies it under the capture lock,
keeping only members still open plus any open item already on the target
key: the newest (by `created_at`, then id) survives with every member's
entries and is re-keyed; each other member expires with `result =
{superseded_by, reason: "Merged into one suggestion for <company>."}` and a
`review.expired` audit row, keeping its own `source_link`. Decided items are
never read or changed; a second run plans nothing. Counts `consolidated`,
`rekeyed`; a failure is logged and counted `consolidate_failed`, and the run
continues. The page shows an expired item with `superseded_by` as "Merged
into another suggestion". Expiry stays 14 days from creation.

### Recall reasons (010 Revision 1)

A labelled conversation counts as **tested** only when Claude judged it.
`capture._fate` decides each recall row's fate from headers and records
only, before any text, in this order (the first that applies):

1. Gmail returned no message, or a malformed one → `not_judged`;
2. no message in Primary or Sent → `outside_scope`;
3. every message dropped by the rules → `capture._drop_reason`, the reason
   that dropped most messages (ties: calendar, then automated, then
   internal): `internal_only` (including an invitation between colleagues
   only), `calendar` (`is_calendar_notice`) or `automated` (`is_bulk`);
4. on the ignore list → `ignored`;
5. contacts known before → `filed_known`;
6. contacts known now → `known_now`;
7. Claude: a failure → `not_judged`; a high- or medium-confidence lead or
   deal signal → `found`, except an Academy finding with no Academy target
   → `academy_unrouted`; otherwise `judged_otherwise`.

`capture.FATES` lists these eleven plus the legacy `skipped_rules`, read
from runs stored before Revision 1 and never written. `recall_summary(rows)`
gives `{total, tested, found, untested, capped, academy_unrouted}` (found
includes `academy_unrouted`, which is also given on its own; `filed_known` and `known_now` both count as "involve
contacts now in the CRM (filed automatically)"), and `recall_line(rows)`
the sentence of spec FR-CAP-RPT-07: "None of your 60 labelled conversations
could be tested: …" or "Of the 18 that could be tested, the dry run found
15. 42 could not be tested: …", with ", of which N were course enquiries
the Academy could not take" added to the found sentence when
`academy_unrouted` is not zero, zero reasons left out, singulars, and "Only
the first 500 were checked." only when `_recall` stopped at the cap with
labelled conversations still unchecked (it then stores a `{"capped": true}`
marker row; rows without `thread_id` are skipped when read). `GET
/crm/capture` returns `recall: {line, rows, summary}`; the page shows the
summary as a list under the line and each row's reason. Old runs render
with their stored fates, unsplit.

### Course enquiries to the Academy (010 Revision 1)

In the TVA-linked workspace (Labs), `DiscoveryOutput.business` says whether
a lead or deal signal is an Academy matter (a course enrolment, student
training, a college or university programme) or a Labs one; it defaults to
`labs` and is forced to `labs` in any other workspace, so nothing is routed
the other way (`CLASSIFIER_VERSION = "010.2"`; old decisions are not
re-judged).

**Target.** `capture._academy_target()` (cached per run): the workspace with
key `academy`, at least one active Admin, and its own `capture_routing`
setting `{"accept_routed": true}` (074 adds the key to the settings CHECK
and seeds it on in every workspace; only the Academy's is read, changed by
an Academy Admin through `PATCH /crm/settings/capture_routing`).

**Routing** (`_route_academy`, in live `_judge` and in `apply`), for a high-
or medium-confidence Academy finding:

1. Labs makes no item and releases the conversation from any earlier Labs
   item;
2. no target → the Labs finding gets `routed = false`, counted
   `academy_unrouted`, nothing suggested anywhere;
3. otherwise `routed = true`, counted `academy_routed` whatever the Academy
   then does, and the Academy step runs under a `sync` actor of the Academy:
   every outside person on the **Academy's** ignore list, or an earlier
   Academy decision on that conversation, ends it, logged only as
   `capture.academy_skipped` in the Academy's structured log; otherwise
   `capture.academy_lead_item` makes a `new_lead` (a deal signal becomes one
   with a stage hint), grouped by company key within the Academy, checked
   for duplicates against Academy companies only, owned by the mailbox owner
   when an active Academy Admin or Member, else the Academy's Admins, and
   stored through `review.capture_group_upsert`. Its entries carry
   `ref = gmail:<mailbox email>:<thread_id>` and **no `mailbox_id`**, so
   there is nothing to open or file. A fault anywhere in this step (a
   database error inside the Academy) is caught and logged only as
   `crm_capture_academy_step_failed` with the Academy workspace id and the
   exception type; the Labs run, candidate and counts are unchanged.

Live, the Labs ignore list is read before any text, so a course enquiry
from an ignored sender is never judged or routed; on apply a routed finding
reads only the Academy's list. Apply writes each routed candidate's
`finding.routed` and the run's `academy` and `academy_unrouted` counts
through `crm_capture_apply_routed` (074) before `crm_capture_apply`.
Whenever a Labs judgement ends as a Labs item or no item and the Academy
workspace exists, `_back_to_labs` releases the conversation from any
Academy item (an Academy item left empty expires). The call is paid from
the Labs budget; the Academy's gate is not consulted.

**Approving in the Academy** (`review._new_lead`, `evidence.origin ==
"academy_routing"`) creates the company and one person per distinct address
there, then one masked note linked to them all, one line per conversation
("Email conversation in navaneeth@nunnarilabs.com: 2 emails, 1 Oct to 2 Oct
2026. Asked about the AI course for final-year students."),
and queues nothing. Dismissing follows FR-CAP-REV-03 against the Academy's
own ignore list (written only when an ignore choice is made).

**Isolation.** The constitution forbids a CRM *record* crossing workspaces.
What crosses here is a suggestion built only from values read from Gmail
(names, an address, dates, counts, Claude's reason), the values the Academy
would hold had the mail reached an Academy mailbox. No Labs company,
person, deal, mailbox, candidate or run id enters any Academy column, and
no Academy id, ignore entry, duplicate or decision enters any Labs row,
report or count: the Labs candidate keeps `business` and `routed` with
`duplicate_company_id` null, and its rows look the same for an enquiry the
Academy filed, joined, skipped or ignored. The one Academy-derived fact
Labs can see is whether the Academy takes enquiries now (`routed = false`,
`academy_unrouted`), an accepted disclosure (spec FR-CAP-ACAD-07).
`test_crm_isolation_sweep.py` and `test_crm_ai_isolation.py` assert both
directions. Course enquiries open in Labs before 074 stay there until
dismissed or expired.

**Report.** `GET /crm/capture` counts `academy` and `academy_unrouted` from
the run's findings (from the counts Apply stored, once applied; 0 for runs
applied before 074); `crm_capture_report` (072) is unchanged.

### The approval path

```
POST /crm/review/{id}/approve ─▶ services/crm/review.approve
   item visible to the caller (its owner, or a workspace Admin)?   else 404
   crm_review_claim: open → approved                               lost race → 409
   read the target now; a field the item would replace has moved?  release; 409 "changed"
   the same service a manual edit uses (deals, records, campaigns),
     with a copied context carrying suggestion_id                  every rule, lock and audit applies
   or 008's create_task with TaskActor(suggestion_id=item id)      for task items
   refused ─▶ crm_review_release(refusal), item open again;  ok ─▶ crm_review_release(result)
```

Items are created by the jobs through `crm_review_upsert` with a dedupe key
(source, source key, type, target): a re-run never makes a second open
item, and a dismissed or expired item is not made again from the same
source. Each item has one owner, decided at creation; Members see their
own, workspace Admins see all, Viewers have no queue, and an item owned by
a Viewer, an inactive person or nobody known goes to the Admins. Staleness
is checked per field, so email sync touching Last inbound does not refuse
an approval. The audit row of an approved change names the approver and
carries the item id in `audit_log.suggestion_id`, which `crm_audit_row`
reads from `crm.actor`. Creating an item sends no notice: Today's **To
review** section and the daily digest carry them. `review_expiry` expires
items untouched for 14 days and, after 90 days, reduces decided items to a
dedupe tombstone with no suggestion text.

Approval is deliberately **not** one transaction: the manual services each
commit their own, and the claim-then-release pair is what stops two
approvals both going through (spec 009 plan CT-1).

**Capture's two item types (spec 010).** Both are owned by the mailbox
owner. Since Revision 1 they are keyed on the company, not the conversation
(see [One suggestion per company](#one-suggestion-per-company-010-revision-1)),
and list their conversations in `source_link.threads`; a decided item does
not return for the same conversation at the same latest message. Each shows
its evidence (conversations, date range, message count, whether the owner
replied, attachment names, Claude's reason) and never message text.

- **`new_lead`** has no target, or the duplicate company it links to.
  Approving it (`review._new_lead`) creates the company at New through
  `records.create` (or reuses the linked one, one already holding the
  domain, or the one an earlier partial approval made), moves it to the
  suggested lead stage through `records.update`, creates one person per
  distinct sender address, and queues one `crm.capture_thread` per listed
  conversation (in the Academy, one note instead and nothing filed); the company and
  person audit rows carry the item id. A failure after the company exists
  releases the item with `result.company_id`, so a retry reuses it.
- **`deal_signal`** targets a known company; its deal choices are the
  company's open deals. Approving it calls `deals.create` (at Discovery) or
  `deals.move`, so Proposal asks for amount and expected close and, in Labs,
  creates the tentative TVA project; Closed Won in Labs is refused with the
  handoff sentence. A suggested stage at or behind the deal's is refused.
- **Dismissing** a `new_lead` may add the sender's address or, except for a
  public webmail domain, the whole domain to the ignore list
  (`ReviewDismissIn.ignore`; also through `crm_review_decide`). A Member who
  may decide the item may add to the list this way; editing the list
  directly is Admin only.

### Jobs, one line each

| Job | Reads | Writes |
|---|---|---|
| `summaries` (phase 1, Gmail live) | threads whose latest stored qualifying message is newer than the summary's watermark; never the 90-day backfill | the summary, `next_step_change` and `task_from_commitment` items, in `crm_store_summary` |
| `meetings` (phase 2) | Fireflies metadata, then the transcript only after a match in exactly one workspace | a `meeting` note (once per transcript; updated only until a person edits it), `task_from_meeting`, `next_step_change` and `deal_link` items, in `crm_store_meeting_note` |
| `enrichment` (phase 2) | the company's own site, queued on create, on a website change or by **Enrich selected**; at most ten a minute per workspace | enriched values or a failure reason; an `enrichment_conflict` item where a filled field differs |
| `ai_fields` (phase 3) | the record's own fields (no amounts), summaries, meeting notes, enriched values, next-step dates, time in stage; at most once an hour per record | `crm_ai_field_values` |
| `followup_drafts` (phase 3, R-1) | a thread's stored summary and the record's fields, never a body | an R-1 `rule_suggestion` with a draft for the owner to send from their own mail |
| `review_expiry` | open and decided items | expiries and tombstones |
| `capture` (spec 010; its own `capture` mode, not a phase) | pending discovery candidates: a metadata thread read, then the text of only the messages that passed the rules, the ignore list and the known check; hourly, newest first in Live, oldest first in a dry run | decisions in `crm_capture_record`; first, in Dry run and Live, consolidation of open capture items into one per company (`crm_capture_consolidate`); in Live, `new_lead` and `deal_signal` items grouped per company (`crm_capture_group_upsert`), and in Labs course enquiries routed to the Academy's queue; in a dry run, findings and the recall check with a reason per untested conversation; queues `crm.capture_thread` for a conversation that became known |
| `crm.capture_thread` (on `worker-crm-sync`, not a `JOBS` entry) | one conversation's metadata, Primary, Sent and configured labels only | the conversation's messages, stored and linked as known mail; a failure logs `crm_capture_thread_failed` |

### Rules as flag extensions

There is no rule engine. The four follow-up rules extend `007`'s flags and
switchable automations: each has a flat switch in the `automations` setting
(`no_reply_draft`, `stuck_notice`, `lead_cold`, `campaign_followthrough`)
and whole-day parameters in `flag_thresholds`, all seeded off, and every
rule also needs phase 3 on.

- **R-1 No reply after outreach** builds on the reply facts of email sync:
  the `automations` job finds the trigger and queues a draft on `crm-ai`.
- **R-2 Stuck in stage** is a deterministic flag computed by the flags job
  from the deal's stage entered time, with a per-stage limit; it counts like
  any flag toward deal and company levels, Follow-ups owed and the
  dashboard while switched on, and is absent while off. Its owner notice is
  sent once per stage entry; a deal that also gets a Stale deal notice at
  the same level the same day gets one message.
- **R-3 Lead gone cold** and **R-4 Campaign follow-through** are detectors in
  `domain/crm/followups.py` that create `rule_suggestion` items; approving
  one goes through the manual path, so the pipeline rules still apply.

Phase 4's **contact recency** is derived, not AI: computed in the flags job
from stored email metadata and meeting notes, filterable in company and
person views.

## Three things that are easy to get wrong

### 1. `crm.actor` is transaction-scoped

The audit trigger reads the actor from `current_setting('crm.actor')`, set
with `set_config(…, true)`, which lasts for the current transaction only.
Each PostgREST call is its own transaction, so setting the actor in one RPC
and writing in the next does not work: the write is refused "A CRM change
must be made through the CRM." Set it inside the function that writes, as
`crm_apply` and every transition function do. A migration that seeds or
fixes CRM rows by hand must set the system actor first in the same
statement batch (026's seeds show how).

### 2. A new function is executable by everyone until revoked

Postgres grants `EXECUTE` on a new function to `PUBLIC`. Every CRM function
therefore ends its migration with `REVOKE ALL ON FUNCTION … FROM PUBLIC,
anon, authenticated` and `GRANT EXECUTE … TO service_role`. Forget it and
anyone holding the public anon key can call the function through PostgREST
(`/rest/v1/rpc/…`), bypassing every Python check. `CREATE OR REPLACE` keeps
the grants of the function it replaces; a new signature does not. The
security test fails on any `crm_%` function `anon` or `authenticated` can
execute.

### 3. Count allocations through the counting reader

`list_allocations` returns every allocation row, released ones and those on
archived projects included; it is for the Admin allocations list, which shows
them marked. Anything that **counts** allocations (capacity, cost, bench,
forecast, health) must use `list_counting_allocations`, or a lost deal's
people stay "busy" and its planned cost stays in the P&L.
`tests/test_allocation_release_readers.py` pins every reader to it.

## Running it locally

[`specs/007-crm/quickstart.md`](../../specs/007-crm/quickstart.md) §1: local
Supabase with `db reset` (the seed adds CRM-only people and memberships), the
API, the worker and beat, and the frontend. The real-database tests run with
`cd backend && CRM_DB_TESTS=1 uv run pytest -m db -q`; the 10,000-row timing
check is `uv run python scripts/simulations/crm_load_10k.py` (quickstart §5).
