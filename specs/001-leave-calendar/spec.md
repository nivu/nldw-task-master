# Leave Calendar — V1

| | |
|---|---|
| **Feature** | `001-leave-calendar` |
| **Status** | Implemented; open questions in §11 pending sign-off |
| **Source** | *Nunnari Employee Portal — Functional Specification* v0.1 (team sync-up, 31 August 2026) |
| **Scope** | Version 1 only — the leave calendar |
| **Review** | 7 September 2026 |

This file is the operative requirements document. The `.docx` it was derived
from is a point-in-time export and is not maintained; when the two disagree,
**this file wins**. New requirements arrive as a PR against this file.

---

## 1. Context

Nunnari runs project management on ClickUp. It works for leads and senior
engineers who have adapted to it, but it fails for interns and junior engineers,
who struggle to navigate channels, task sheets and view modes. The consistent
result is that work gets done but not recorded, so the tracking system stops
describing reality.

Separately, leave never reaches leads in time to be useful. It arrives by email
— someone mails at 08:00 to say they are unwell, the lead reads it at 12:30, and
by then the day has been planned around them being present. Work from home is
worse: nothing announces it, and the lead discovers it by walking into the
office and not finding the person.

This portal replaces the second workflow first.

### 1.1 The bar V1 must clear

Not feature parity with an HR suite. **Lower friction than sending an email.**
Marking a leave must take roughly ten to fifteen seconds and require no
arithmetic from the person doing it. A slower flow will not be adopted, and an
unadopted portal solves nothing.

---

## 2. Goals and non-goals

### 2.1 Goals

- **G-1** — A lead can see, at a glance, who is available today and who is not.
- **G-2** — An employee can record a leave or work-from-home day in under fifteen seconds.
- **G-3** — Leave allowances are administered by HR, not by engineers editing code.
- **G-4** — Records cannot be quietly rewritten after the fact.
- **G-5** — Company holidays are declared once and apply to everyone.

### 2.2 Non-goals for V1

Time tracking, project logging, task allocation, location capture, meeting
aggregation, payroll, and self-service profile editing. All are on the roadmap
(§10) and none are built now.

---

## 3. Roles

| Role | Who | Can |
|---|---|---|
| `user` | Every employee | See and manage their own calendar and balances; request leave |
| `lead` | Team leads | Everything a user can, plus approve/reject for their reports and see the team view |
| `admin` | Vinita | Manage users, allowances and holidays; see the whole organisation |

Roles are cumulative: a lead is also a user with their own leave to book.

---

## 4. User scenarios

### 4.1 Booking a half-day for an appointment

Deepika has a dentist appointment from 09:00 to 12:00 on the 28th, and will come
to the office afterwards. She is unreachable for the morning, so it is casual
leave, not work from home.

```gherkin
Given Deepika is signed in as a user
  And she has at least 0.5 days of casual leave remaining for the period
 When she opens the calendar, selects the 28th
  And chooses "Casual leave", duration "Half day"
  And enters the reason "Dentist appointment"
  And confirms
 Then a booking is created with status "pending"
  And her remaining casual leave decreases by 0.5 days
  And her lead is notified over Slack or email
  And the 28th shows as a half-day casual leave on her calendar
```

### 4.2 Same-day sick leave

```gherkin
Given Tarun is signed in
 When he marks today as "Sick leave", duration "Full day"
  And enters a reason
 Then the booking is created and his lead is notified immediately
  And the booking is accepted despite being made on the day itself
```

This depends on a sick allowance being configured (Q-01, FR-BAL-09). With
none, the booking is refused with a "not set up yet" message, not a balance
shortfall.

### 4.3 Correcting a work-from-home day

```gherkin
Given a work-from-home booking exists for the 1st
  And the current date is still the 1st
 When Devansh removes the booking at 21:00
 Then the booking is withdrawn
  And the day is returned to his work-from-home allowance

Given the same booking exists for the 1st
  And the current date is the 2nd or later
 When Devansh attempts to change or remove it
 Then the attempt is refused
  And the calendar shows the day as locked
```

### 4.4 Admin sets up the month

```gherkin
Given Vinita is signed in as admin
 When she declares 15 August as "Independence Day"
  And sets the work-from-home allowance for the period
 Then the holiday applies to every employee and consumes no allowance
  And every employee's allowance for that period reflects the new value
```

### 4.5 A lead plans the day

```gherkin
Given Devansh is signed in as a lead
 When he opens the team view
 Then he sees who is on casual leave, sick leave and work from home today
  And who is present
  And which absences are approved, pending, or unrecognised
```

---

## 5. Functional requirements

Keywords follow RFC 2119: MUST, MUST NOT, SHOULD, MAY.

### 5.1 Authentication and accounts — FR-AUTH

| ID | Requirement |
|---|---|
| FR-AUTH-01 | The system MUST require authentication for every page except the sign-in page. *Amended 14 October 2026 by `007`: a signed-in person need not be an employee: a CRM-only account signs in and is refused everything outside the CRM and the shared allow-list (`007` FR-CRM-CHG-01).* |
| FR-AUTH-02 | The system MUST NOT offer self-registration. Accounts are created by an admin only. *Amended 14 October 2026 by `007`: workspace admins also create CRM-only accounts, by invitation into their own workspace (`007` FR-CRM-CHG-14).* |
| FR-AUTH-03 | An admin MUST be able to create a user with an email address, a display name, a role and an assigned lead. *(Amended 2026-09-05: no initial password — see FR-AUTH-08.)* *Amended 14 October 2026 by `007`: staff accounts are still created by admins only; CRM-only accounts are created by invitation (`007` FR-CRM-CHG-14).* |
| FR-AUTH-04 | The system MUST enforce role-based access: a user MUST NOT be able to read another user's bookings, reasons or balances. |
| ~~FR-AUTH-05~~ | ~~A user MUST be able to change their own password.~~ **Withdrawn 2026-09-05.** There are no passwords to change; identity is delegated to Google (FR-AUTH-08). Account recovery is a Google concern, which is where it belongs. |
| FR-AUTH-06 | An admin MUST be able to deactivate a user without deleting their historical records. |
| FR-AUTH-07 | Passwords MUST be stored using a salted one-way hash. Plaintext or reversible storage is prohibited. *(Satisfied vacuously from 2026-09-05: this system stores no passwords at all.)* |
| FR-AUTH-08 | Sign-in MUST be via Google only. The email/password provider MUST be disabled in production. |
| FR-AUTH-09 | A Google account MUST NOT be able to sign in unless an admin has already created a matching portal account. Google authenticates; it does not authorise. |
| FR-AUTH-10 | Sign-in MUST NOT be restricted to a single email domain. See the note below. |

**Convention.** Accounts use Nunnari IDs. Where a person has none, the
convention is `firstname.nl@gmail.com` (for example `sriram.nl@gmail.com`). This
is why self-registration is disallowed — left to themselves, people sign up with
personal addresses out of habit.

**Why Google, and why not a domain restriction (FR-AUTH-08, FR-AUTH-10).**

Passwords in a small company get shared — "just use mine, I'll approve it
later" — and a leave record that somebody else can create is not a record.
Delegating identity to Google removes the thing that can be passed around.
Nothing is stored that is worth sharing, and there is no password reset flow to
socially engineer.

It is tempting to also require a `@nunnarilabs.com` Workspace address, and it
would be wrong. The convention above puts interns and junior engineers on
`firstname.nl@gmail.com` precisely because they have no company ID — and they
are the people §1 says this product exists for. A domain gate would lock out
its primary users. The gate stays *"an admin created your account"*
(FR-AUTH-09), which is the check that actually expresses the rule.

### 5.2 Calendar — FR-CAL

| ID | Requirement |
|---|---|
| FR-CAL-01 | The calendar MUST be the primary view after sign-in, showing one month at a time. |
| FR-CAL-02 | The calendar MUST visually distinguish work from home, casual leave and sick leave from one another and from unbooked days. |
| FR-CAL-03 | The calendar MUST visually distinguish half-day from full-day bookings. |
| FR-CAL-04 | The calendar MUST show declared holidays, labelled with the holiday name. |
| FR-CAL-05 | The calendar MUST show non-working days (weekends) as non-bookable. |
| FR-CAL-06 | The calendar MUST indicate the booking status (pending, approved, rejected) on each booked day. |
| FR-CAL-07 | The user MUST be able to navigate to other months, forward and back. |
| FR-CAL-08 | Locked days (FR-BOOK-08) MUST be visually distinct from editable days. |

### 5.3 Booking — FR-BOOK

| ID | Requirement |
|---|---|
| FR-BOOK-01 | A user MUST be able to book a day as one of: work from home, casual leave, sick leave, comp-off (`006` FR-COMP), additional leave (FR-BOOK-13), on duty (FR-BOOK-14), client location (FR-BOOK-15). *Amended 8 December 2026.* |
| FR-BOOK-02 | A booking MUST carry a duration of either full day (1.0) or half day (0.5). The API also accepts `"full"` / `"half"` (any case, or `"full day"` / `"half day"`) as synonyms, for booking and backfill alike. *Amended 10 October 2026.* |
| FR-BOOK-03 | A booking MUST capture a free-text reason. A reason MUST be required for casual and sick leave, for additional leave (FR-BOOK-13), for on duty (FR-BOOK-14) and for client location (FR-BOOK-15). *Amended 8 December 2026.* |
| FR-BOOK-04 | The system MUST reject a booking on a declared holiday or a non-working day. |
| FR-BOOK-05 | The system MUST reject a booking that would take the user's remaining allowance for that category below zero. |
| FR-BOOK-06 | A day MUST hold at most one booking. Changing the category replaces the existing booking. |
| FR-BOOK-07 | A user MUST be able to change or remove their own booking while the day is unlocked. |
| FR-BOOK-08 | A booking MUST become immutable once its own date has passed. See §6.3. |
| FR-BOOK-09 | Casual leave and work from home SHOULD be bookable only for today or a future date. |
| FR-BOOK-10 | Sick leave MUST be bookable for the current day. |
| FR-BOOK-11 | Removing a booking MUST return its cost to the user's remaining allowance for that period. |
| FR-BOOK-12 | The booking form MUST show the user's remaining allowance for the selected category before they confirm. |
| FR-BOOK-13 | A user MUST be able to book **Additional leave** once their own leave is used up: for today once sick leave cannot cover the day, for a later day once casual leave cannot. It has no allowance, is refused while the matching allowance can still cover the day, and otherwise follows the booking rules (approval, lock, half days, reason). The portal MUST NOT call it unpaid or loss of pay; the company treats these days as loss of pay outside the portal. *Added 5 November 2026.* |
| FR-BOOK-14 | A user MUST be able to book **On Duty** for a working day spent on the company's behalf away from the desk: attending an event, giving a guest lecture at a college, speaking at or attending a conference. It is a working day, not leave: no allowance, no balance, never counted as absence, leave or reduced capacity (FR-LEAD-01, `002` FR-ANALYTICS-06, `006` FR-UTIL-01), and it earns no comp-off. Once **approved**, it counts as a worked day on the timesheet: a full day is not expected to be logged and nobody is nudged for it; a half day, like a half day of leave, is still expected (`002` FR-ANALYTICS-07). While pending it changes nothing on the timesheet. Otherwise it follows the booking rules: today or a later day (an earlier day only by an admin, FR-BACK), not on a weekend or holiday (FR-BOOK-04), half or full day, reason required (which event, where), the lead approves, the lock. *Added 8 December 2026.* |
| FR-BOOK-15 | A user MUST be able to book **Client location** for a working day spent at a client's office. It is a working day exactly like work from home — full capacity, still expected on the timesheet, hours logged as usual, no allowance, no balance, no comp-off — except that a reason (which client, where) is required. Today or a later day (earlier only by an admin, FR-BACK), not on a weekend or holiday, half or full day, the lead approves, the lock. *Added 8 December 2026.* |

### 5.4 Allowances and balances — FR-BAL

| ID | Requirement |
|---|---|
| FR-BAL-01 | Allowances MUST be scoped to a calendar month, not a year. |
| FR-BAL-02 | Allowance values MUST be read from admin configuration. They MUST NOT be hardcoded. |
| FR-BAL-03 | Each category MUST have its own independent allowance. |
| FR-BAL-04 | Balances MUST support half-day granularity. |
| FR-BAL-05 | Unused allowance MUST carry forward rather than being forfeited at month end, except in a category listed under FR-BAL-10. *Amended 5 November 2026.* |
| FR-BAL-06 | The system MUST display, for the current period and per category: allowance, used, and remaining. |
| FR-BAL-07 | Changing an allowance MUST apply to the period it is set for and MUST NOT retroactively invalidate bookings already approved in a closed period. |
| FR-BAL-08 | A user MUST be able to see their own consumption history for the current year. |
| FR-BAL-09 | When no allowance has ever been configured for a category (no personal or organisation row for that period or earlier), the system MUST say so — "not set up yet, ask an admin" — distinctly from an exhausted balance, both when refusing a booking and when displaying balances. *Added 10 October 2026.* |
| FR-BAL-10 | An admin MUST be able to name categories whose unused allowance lapses at month end instead of carrying forward. In such a category every month opens at zero: neither a leftover nor an overdraft carries in. *Added 5 November 2026: company policy is that work from home and sick leave lapse monthly and casual leave carries forward.* |

### 5.5 Approval — FR-APPR

| ID | Requirement |
|---|---|
| FR-APPR-01 | A new booking MUST enter the pending state and notify the user's assigned lead. |
| FR-APPR-02 | A lead MUST be able to approve or reject a pending booking for one of their reports. |
| FR-APPR-03 | A rejection MUST capture a note from the lead. |
| FR-APPR-04 | The requesting user MUST be notified of the decision. |
| FR-APPR-05 | A lead MUST NOT be able to act on bookings outside their own reports; an admin MAY act on any. |
| FR-APPR-06 | A rejected booking MUST return its cost to the user's allowance. |
| FR-APPR-07 | Every state transition MUST be recorded with actor and timestamp. |
| FR-APPR-08 | An admin's approval queue MUST list every pending request in the organisation except their own, each showing its assigned approver: the requester's lead, or none when it falls to an admin (Q-05). See FR-APPR-05 and FR-ADMIN-05. *Added 10 October 2026.* |

### 5.6 Holidays — FR-HOL

| ID | Requirement |
|---|---|
| FR-HOL-01 | An admin MUST be able to declare a holiday with a date and a name. |
| FR-HOL-02 | Holidays MUST apply to all employees. |
| FR-HOL-03 | A holiday MUST NOT consume any allowance. |
| FR-HOL-04 | An admin MUST be able to edit or delete a declared holiday. |
| FR-HOL-05 | Declaring a holiday on a date where bookings already exist MUST release those bookings and return their cost to the affected users' allowances. |
| FR-HOL-06 | Affected users MUST be notified when FR-HOL-05 releases one of their bookings. |
| FR-HOL-07 | Only an admin MUST be able to modify the holiday calendar. |
| FR-HOL-08 | An admin MUST be able to declare up to 100 holidays in one request. Each MUST be declared exactly as FR-HOL-01/05/06 declare one (releasing bookings and telling those affected); a date already a holiday for that location, or repeated earlier in the same list, MUST be skipped and reported rather than changed; an unknown location MUST refuse the whole list before anything is written. The admin MUST see how each pasted line was read, and that bookings on those days will be released, before submitting. |

### 5.7 Admin panel — FR-ADMIN

| ID | Requirement |
|---|---|
| FR-ADMIN-01 | An admin MUST be able to set per-category allowances for a given period. |
| FR-ADMIN-01a | An admin MUST be able to remove a per-person override, so the organisation default applies to that person again. Organisation-default rows cannot be removed, only replaced, because removing one changes the resolution (A-12) for everyone. The removal is audited. *Added 10 October 2026.* |
| FR-ADMIN-02 | An admin MUST be able to create, edit and deactivate users. |
| FR-ADMIN-03 | An admin MUST be able to assign each user to a lead. |
| FR-ADMIN-04 | An admin MUST be able to manage the holiday calendar. |
| FR-ADMIN-05 | An admin MUST have the organisation-wide equivalent of the lead view. |
| FR-ADMIN-06 | Administrative actions MUST be written to the audit log. |

### 5.8 Lead and team view — FR-LEAD

| ID | Requirement |
|---|---|
| FR-LEAD-01 | A lead MUST see, for any chosen date, who is on casual leave, sick leave, work from home, and who is present. |
| FR-LEAD-02 | The view MUST distinguish approved absences from pending ones. |
| FR-LEAD-03 | The view MUST surface unrecognised absences — days someone was absent without a booking. |
| FR-LEAD-04 | A lead MUST see per-person consumption for the current period. |
| FR-LEAD-05 | The default view MUST be today, reachable without navigation or filtering. |

**Note on `unrecognised`.** This state has no automatic detector in V1 — nothing
tells the system that someone was absent. It is set manually by a lead after the
fact. Automatic detection would require attendance data the portal does not have
until day-login ships.

### 5.9 Notifications — FR-NOTIF

| ID | Requirement |
|---|---|
| FR-NOTIF-01 | The system MUST notify the assigned lead when one of their reports creates a booking. |
| FR-NOTIF-02 | Slack SHOULD be the primary channel; email MUST be available as the fallback. |
| FR-NOTIF-03 | A notification MUST carry the person, date, category, duration and reason. |
| FR-NOTIF-04 | A Slack notification SHOULD allow approve and reject without leaving Slack. |
| FR-NOTIF-05 | Notification delivery failure MUST NOT fail the booking. The booking stands and the failure is logged. |

### 5.10 Backfill — FR-BACK

Added 2026-09-04, resolving A-21. **This is the only sanctioned exception to
§6.3**, and it is deliberately narrow.

| ID | Requirement |
|---|---|
| FR-BACK-01 | An admin MUST be able to record a booking on another person's behalf for a date that has already passed. |
| FR-BACK-02 | Only an admin MAY do this. A lead MUST NOT, for their own reports or anyone else. |
| FR-BACK-03 | The date MUST be strictly in the past. Today and future dates are booked by the person themselves. |
| FR-BACK-04 | A note explaining why the record is being entered by hand MUST be required, and MUST be written to the audit log. |
| FR-BACK-05 | Every backfilled booking MUST be permanently marked as such, and that marking MUST be visible to the person on their own calendar and to their lead on the team view. |
| FR-BACK-06 | A backfilled booking MUST enter the `approved` state — it has already happened, so there is nothing left to decide — and MUST NOT notify anybody. |
| FR-BACK-07 | The allowance check (FR-BOOK-05) MUST NOT apply. A backfill records what happened; a resulting negative balance MUST be reported honestly rather than clamped or refused. |
| FR-BACK-08 | Weekends, holidays, the reason requirement and the one-booking-per-day rule MUST all still apply. The exception is to the lock, and to nothing else. The one-booking-per-day rule yields only to an `unrecognised` absence: a backfill on a day that holds nothing else converts that row in place (FR-BACK-10, without the allowance check, per FR-BACK-07). A comp-off backfill MUST spend comp-off credits (spec 006 FR-COMP-03) and is refused when there are not enough. |
| FR-BACK-09 | An admin MUST be able to undo a backfill or remove an `unrecognised` absence (FR-BACK-11), and MUST NOT be able to undo anything else. A booking somebody made themselves stays locked once its date has passed. Undoing a comp-off backfill MUST return its credits. |
| FR-BACK-10 | An admin MUST be able to convert an `unrecognised` absence into the leave actually taken, on the same row and in one atomic write. A note is required (FR-BACK-04), the reason requirement, weekends and holidays apply, and the row is marked as backfilled (FR-BACK-05). Unlike FR-BACK-07, the normal allowance check (FR-BOOK-05, Q-08 `allow_excess_booking`) applies; comp-off spends credits instead. The lead's absence note stays on the row, and nobody is notified. |
| FR-BACK-11 | An admin MAY remove an `unrecognised` absence through the backfill undo. Only `mark_absent` creates that state, so this reopens no booking the person made themselves. The day becomes empty again; the row is kept as `withdrawn`, still without a category (A-18, migration 024), as a record that the mark existed. |

**Why FR-BACK-09 is worded that way.** Without an undo, one mistyped entry
permanently corrupts a person's balance. With an unrestricted one, "an admin
may withdraw any past booking" quietly repeals §6.3 — the rule that stops
someone taking a work-from-home day and later erasing the record. Confining the
undo to rows where `backfilled_by IS NOT NULL` gives an admin the ability to
correct their own mistake and no ability at all to reach a genuine record.

---

## 6. Business rules

### 6.1 Leave categories

| Category | Planned ahead | Same-day | Half-day | Reason required |
|---|---|---|---|---|
| Work from home | Yes | Yes | Yes | Optional |
| Casual leave | Yes | No | Yes | Yes |
| Sick leave | No | Yes | Yes | Yes |
| Additional leave (FR-BOOK-13) | Yes, once casual is used up | Yes, once sick is used up | Yes | Yes |
| On duty (FR-BOOK-14) — a working day | Yes | Yes | Yes | Yes |
| Client location (FR-BOOK-15) — a working day | Yes | Yes | Yes | Yes |

Casual leave is planned — a family event, an anniversary, an appointment. Sick
leave is by nature unplanned and is marked the morning it happens. The system
must not force the same notice rules on both.

### 6.2 Cost

A full day costs 1.0; a half day costs 0.5. Holidays and non-working days cost
0. Balances are therefore stored and displayed to one decimal place. Integer-day
arithmetic will be wrong.

### 6.3 The edit window

A booking is editable throughout the day it applies to, and locked from the next
day onward.

```
|  the booked day itself   |      every day after
|--------------------------|--------------------------
|  editable — change or    |  locked — counted,
|  remove freely           |  no edits, no removal
```

This is the integrity rule. Without it, someone can mark a work-from-home day,
take it, and quietly remove the record afterwards to reclaim the allowance. With
it, the correction window is real but bounded: if you marked WFH and then came
into the office, you can undo it at 21:00 the same evening; on the following day
the record stands.

### 6.4 Booking states

| State | Meaning | Entered when |
|---|---|---|
| `pending` | Requested, awaiting the lead | User creates a booking |
| `approved` | Agreed and counted | Lead approves, or auto-approval at lock |
| `rejected` | Declined, with a note | Lead rejects |
| `withdrawn` | Removed by the user inside the edit window | User clears the day |
| `released` | Cancelled by a holiday declaration | Admin declares a holiday on that date |
| `unrecognised` | Absent, never booked | Flagged manually by a lead |

```
                +---------> approved --+
(new) --> pending                      +--> locked at end of day
                +---------> rejected --+

pending/approved --> withdrawn      (user, same day only)
pending/approved --> released       (admin declares a holiday)
(no booking)     --> unrecognised   (lead, after the fact)
unrecognised     --> approved       (admin converts it to leave, FR-BACK-10)
unrecognised     --> withdrawn      (admin removes the mark, FR-BACK-11)
```

The two `unrecognised` exits are admin-only paths of their own; the ordinary
approve/reject transitions still treat `unrecognised` as terminal.

Only `approved` and `pending` consume allowance. `rejected`, `withdrawn`,
`released` and `unrecognised` return it.

---

## 7. Data model

### 7.1 `profiles`

One row per `auth.users` row. Replaces the starter template's `orgs` /
`team_members` multi-tenant model, which V1 does not need (see A-11).

| Field | Type | Notes |
|---|---|---|
| `id` | uuid | PK, FK → `auth.users(id)` |
| `email` | text | unique; the login identifier |
| `display_name` | text | |
| `role` | enum | `user` / `lead` / `admin` |
| `lead_id` | uuid | nullable FK → `profiles` — who approves this person |
| `is_active` | bool | deactivation preserves history |
| `created_at` | timestamptz | |

### 7.2 `bookings`

| Field | Type | Notes |
|---|---|---|
| `id` | uuid | |
| `user_id` | uuid | FK |
| `date` | date | calendar date, no timezone |
| `category` | enum | `wfh` / `casual` / `sick` / `compoff` / `additional` / `on_duty` / `client_location` (migrations 012, 076, 081) |
| `duration` | numeric(2,1) | 1.0 or 0.5 |
| `reason` | text | required per FR-BOOK-03 |
| `status` | enum | see §6.4 |
| `created_at` | timestamptz | |
| `decided_by` | uuid | nullable FK |
| `decided_at` | timestamptz | nullable |
| `decision_note` | text | nullable, for rejections |

A partial unique index on `(user_id, date)` where `status IN ('pending','approved')`
enforces FR-BOOK-06 in the database rather than only in application code.

### 7.3 Balance ledger

Balances are **derived, not stored** as a mutable counter. A counter drifts; a
ledger can be recomputed and audited.

`allowances` — what was granted:

| Field | Type | Notes |
|---|---|---|
| `period` | text | `YYYY-MM` |
| `category` | enum | |
| `days` | numeric(3,1) | set by admin per FR-BAL-02 |
| `user_id` | uuid | nullable — null means the organisation default |

Remaining for a period is:

```
opening_balance(period, category)
  + allowance(period, category)
  - sum(duration of consuming bookings in that period)
```

`opening_balance` is a **function over the ledger**, not a stored column, so the
carry-forward policy (Q-02) can change without a migration. A category listed under FR-BAL-10 skips it: its opening balance is always zero.

### 7.4 `holidays`

| Field | Type | Notes |
|---|---|---|
| `date` | date | unique |
| `name` | text | |
| `created_by` | uuid | FK |

### 7.5 `audit_log`

Append-only, enforced at the database level. Every booking state transition and
every administrative action: actor, action, target, before/after, timestamp.
Required by FR-APPR-07 and FR-ADMIN-06. A transition is attributed to whoever
decided it; one nobody decided (the Q-04 sweep, a comp-off lapsing) has no
actor and reads as **System** — never as the person who made the request.

### 7.6 `app_settings`

Key/value policy switches so the open questions in §11 can be answered by
configuration rather than a migration. Seeded with the defaults in §11.

---

## 8. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-01 | The calendar MUST be usable on a phone. Leave is often marked from bed or in transit. |
| NFR-02 | Booking a leave MUST take no more than three interactions from the calendar: pick day, pick category and duration, confirm. |
| NFR-03 | All dates MUST be handled in Asia/Kolkata. Calendar dates MUST NOT be stored as UTC timestamps — that shifts days across midnight. *Amended 14 October 2026 by `007`: except CRM display and CRM digests, which use the person's own time zone; every TVA rule, lock and calendar date is unchanged (`007` FR-CRM-CHG-12).* |
| NFR-04 | The lock check (§6.3) MUST be enforced server-side. |
| NFR-05 | Reasons, particularly for sick leave, are personal data. Access MUST be limited to the person, their lead, and admins. |
| NFR-06 | The audit log MUST be append-only and MUST NOT be editable from the application. |
| NFR-07 | The system SHOULD hold the whole company (tens of users) comfortably; scale is not a design driver. |
| NFR-08 | Deployment MUST be reproducible from the repository — no manual configuration steps that live only on someone's machine. |
| NFR-09 | The portal MUST NOT be embeddable in another site (`X-Frame-Options: DENY`, `frame-ancestors 'none'`), and the production API MUST NOT publish its interactive docs or OpenAPI schema. |

---

## 9. Build and delivery

| Item | Decision |
|---|---|
| Method | Spec-driven. Specs live in this repository; new requirements arrive as a PR against this file. |
| Stack | Next.js 16 / FastAPI / Supabase (the interview product's stack) |
| Database | Supabase |
| Hosting | Railway (backend) on a Nunnari subdomain, Netlify (frontend) |
| Rejected | Internal hosting via ngrok |

Milestone: V1 prototype review, 7 September 2026.

---

## 10. Roadmap — not V1

Recorded so the V1 data model does not preclude them. **None of this is built.**

- Day login and project time — an eight-hour day logged in ten seconds, producing hours-per-project analytics.
- Location capture at sign-in — deliberately deferred. If it ships, it ships with its stated framing: a cultural shift so the team knows who is working on what, explicitly *not* a credibility or accountability system.
- Task allocation and resource management, absorbing what ClickUp does today.
- Unified meetings calendar across Nunnari and project mail accounts.
- A team board where hovering a person surfaces their current work.
- Self-service profiles — photo, phone, secondary email, skills, qualifications.
- Payroll visibility for admins.

---

## 11. Open questions and the assumptions shipped in their place

**Every question below is answered in code by a default.** Each default is
listed with where it lives, so answering the question is a settings change or a
small diff — never a rebuild. Nothing here is silently decided.

| ID | Question | Shipped default | Where it lives | Owner |
|---|---|---|---|---|
| Q-01 | The actual monthly allowance figures per category. Three non-reconciling numbers were given on the call. | Seed values: wfh 4.0, casual 1.5, sick 1.0 per month, **clearly marked as placeholders** (development only). **Live figures (10 October 2026):** casual 3.0 from 2026-09 and wfh 2.0 from 2026-10, set by an admin; sick 1.0 from 2026-10, set by migration `023_sick_allowance_default.sql` because production had none and same-day sick leave (§4.2) was always refused. **Revised 5 November 2026:** casual lowered to 1.0 from 2026-09 (back-dated on the office admin's instruction; balances recompute from September). All are editable in Admin > Allowances. Blocks the first live month, not the build. **Rollout plan (confirmed 2026-09-04):** go live as early in a month as possible, with each person's leave already taken that month entered by an admin. See A-21. | `allowances` table, seeded in `supabase/seed.sql` | Devansh & Vinita |
| Q-02 | Carry-forward: rolling into the next month, or pooling to year-end? | `rolling` — cumulative from the start of tracking, no reset. `pooling` is implemented too and resets each calendar year. **Since 5 November 2026** this applies only to categories not listed in `no_carry_forward_categories` (FR-BAL-10), live as `["sick", "wfh"]`: casual carries forward, work from home and sick leave lapse monthly. | `app_settings.carry_forward_policy` | Devansh |
| Q-03 | Precise lock boundary; does approval lock earlier than midnight? | End of the booked date, 23:59:59 **Asia/Kolkata**, evaluated server-side. Approval does **not** shorten the window. | `app/domain/rules.py::is_locked` | Sriram |
| Q-04 | Fate of a pending booking that reaches its own date un-actioned. | **Auto-approve at lock.** A nightly sweep at 00:05 IST promotes them, writing `system` as the actor in the audit log. | `app/tasks/lock_sweep.py` | Devansh |
| Q-05 | Who approves a lead's own leave, and who covers an absent lead? | **A lead's leave goes to an admin.** Concretely: a booking's approver is `profiles.lead_id`, and where that is null it falls to any admin. *No provisional answer existed in the source spec — this is our default.* | `app/domain/approval.py::approver_for` | Devansh |
| Q-06 | Does the lead view show reasons, or only categories? | **Category only** in the team list; the reason is returned only on the approval screen, and only to the assigned lead or an admin. | `app/api/team.py` omits `reason` | Devansh |
| Q-07 | Is a reason mandatory for work from home? | **Optional** for WFH; required for casual and sick (and additional leave, FR-BOOK-13; on duty, FR-BOOK-14; client location, FR-BOOK-15 — working days, but the lead needs to know which event or client). | `app/domain/rules.py::REASON_REQUIRED` | Devansh |
| Q-08 | Is booking beyond the allowance blocked, or allowed and flagged? | **Blocked.** The safer default and the easier one to relax later. | `app_settings.allow_excess_booking` (false) | Devansh |
| Q-09 | Do consecutive leave days spanning a weekend consume the weekend? (The "sandwich" rule.) | **No** — weekends never consume. The setting exists and defaults to `false`; **the `true` branch is deliberately not implemented** (YAGNI — nobody has asked for it yet). Turning it on requires a small diff, not a migration. *No provisional answer existed in the source spec — this is our default.* | `app_settings.sandwich_rule` | Devansh |
| Q-10 | Confirm project names for the eventual project dropdown. | Roadmap only. Not built. | — | Devansh |

### Additional assumptions made during implementation

| ID | Assumption | Why |
|---|---|---|
| A-11 | The starter template's multi-tenant `orgs` / `team_members` model is **removed**, not extended. Migrations 001–004 were rewritten rather than added to. | Nunnari is one company; NFR-07 says scale is not a design driver; the constitution's YAGNI principle forbids designing for a hypothetical tenant. Safe because those migrations had never been applied to any database, so there was no drift to cause. |
| A-12 | Allowance resolution falls back: user-specific row for the exact period → org-default row for the exact period → **most recent org-default row for any earlier period** → 0. A personal override applies to its exact period only; it never carries into later months. When the fall-through reaches 0 with no row at all, the category is "not set up" (FR-BAL-09). | Without the third step every future month starts at zero allowance until an admin acts, which would block booking next month. Makes an admin's setting a standing policy rather than a one-month grant. |
| A-13 | Weekends are **Saturday and Sunday**. Not stated in the source spec. | FR-CAL-05 says "non-working days (weekends)" without defining them. |
| A-14 | A user may not book a date more than 365 days ahead. | Unbounded future booking lets one person consume allowance for periods no admin has configured. Not in the source spec. |
| A-15 | `unrecognised` days are created by a lead against a date **in the past only**, and consume no allowance. | §6.4 lists it as non-consuming and describes it as flagged "after the fact". |
| A-16 | Deactivating a user (FR-AUTH-06) leaves their bookings intact and blocks sign-in, but does **not** cancel future bookings. | FR-AUTH-06 says history is preserved; cancelling future leave is a separate decision nobody has made. |
| A-17 | The API returns RFC 7807 problem details, and the frontend renders `detail` verbatim to the user. | Constitution V. Observability. |
| A-18 | A booking's `category` is **nullable for `unrecognised` rows, and for the `withdrawn` row an admin leaves behind when removing one (FR-BACK-11)**. Every other status requires one. | FR-LEAD-03 has a lead flagging that somebody was absent without booking. The lead genuinely may not know which category it was, and forcing them to pick one would put a guess into the record. |
| A-19 | **RESOLVED — confirmed 2026-09-04.** §6.1's table (casual leave, "same-day: No") is authoritative over FR-BOOK-09. Casual leave is bookable for a **future date only** — not for today. | The two read as a conflict: FR-BOOK-09 is a *floor* (no booking in the past) while the §6.1 table is a positive statement about notice. Casual leave is planned by definition; somebody taking an unplanned day off today is describing sick leave or work from home. Confirmed by the product owner; FR-BOOK-09 should be reworded in the next revision of this file to remove the ambiguity. |
| A-20 | Sick leave cannot be booked for a **future** date. | §6.1's table, "planned ahead: No". Nobody knows they will be ill next Tuesday, and a future-dated sick day is almost always a mis-tap on casual. |
| A-21 | **RESOLVED — decided 2026-09-04. Implemented.** An admin can record leave somebody already took, on a date that is already locked, as a **distinctly-labelled, audited action**. See §5.10. | Go-live happens partway through a month and the leave already taken has to be recorded. The alternative — quietly reducing each person's allowance to net it off — loses which days were taken, which is the "tracking that stops describing reality" problem from §1. |
| A-22 | **On duty and client location (8 December 2026).** The owner decided: working days, full capacity, no allowance, free-text reason required, lead approves, today and future only (past days by admin backfill), no weekends or holidays, no comp-off, half days allowed; an approved On Duty day counts as worked, client location logs as normal. Taken on the owner's behalf (owner asked for the build end to end), each reversible: (a) the timesheet has no per-day expected-hours figure, only expected days, so a half day On Duty is still an expected day like a half day of leave, not "half the hours"; (b) On Duty is full capacity, so an approved full day with nothing logged lowers that month's utilisation; (c) an admin may also convert a day marked absent (FR-BACK-10) into either; (d) both appear like work from home in the Team roster, the dashboard (own counts, not under leave), the morning who's-out post and the calendar feed; (e) the task agent (`012`) treats both as working days; (f) client-location hours go in whichever column (office / home) the person chooses — no new column. | The owner answered the product questions on 8 December 2026 and asked for delivery without further check-ins. |

---

## 12. Provenance

Derived from the team sync-up of 31 August 2026 between Devansh and Sriram.
Project names spoken on the call were not transcribed reliably and are
deliberately absent rather than guessed — see Q-10.

### The prototype is not a reference implementation

The calendar prototype shown during the call was built to convey intent, before
most of these rules existed. Where it disagrees with this specification, this
specification wins:

| Prototype does | This spec requires |
|---|---|
| Annual allowances | Monthly, with carry-forward for casual; work from home and sick lapse monthly (FR-BAL-01, FR-BAL-05, FR-BAL-10) |
| Allowances hardcoded | Read from admin configuration (FR-BAL-02) |
| Instant self-approval | Request, notify, lead decides (FR-APPR-01) |
| Any day editable forever | Locked once its date passes (FR-BOOK-08, §6.3) |
| Anyone edits holidays | Admin only (FR-HOL-07) |
| No authentication; hardcoded to one person | Authentication and three roles (FR-AUTH-01…07) |

Half-day bookings and the reason field are the two things it carries over
correctly — both survive into FR-BOOK-02 and FR-BOOK-03.
