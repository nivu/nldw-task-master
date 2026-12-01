# Agent-Run Tasks

| | |
|---|---|
| **Feature** | `012-agent-tasks` |
| **Status** | Slice S1 is committed on branch `012-agent-tasks` (`fb5a0c2`, `f0909d8`). It passed the database tests on a fresh local reset (1 December 2026: 742 passed, 16 skipped). It is not merged, not pushed to production and not deployed. Slices S2 to S4 are now specified in full: every decision in §12 was taken on 1 December 2026 at the recommended option, while the owner was away, and is his to reverse. S2 to S4 are being built; none is built yet. |
| **Source** | [`source.md`](source.md): the owner's request of 30 November 2026. Where this file and the source disagree, this file wins. |
| **Depends on** | `008-tasks` (the task table, `create_task`, visibility, delegation, the per-person level); `009-crm-intelligence` (the Claude client, its quoting rules, the `worker-crm-ai` process) from S3; constitution v1.3.0 for S1, and v1.4.0 (FR-AGT-CHG-09, D13) before S2 is released |

The number is `012` because `011` is taken by the branch `011-partner-by-hand`.

Today a task is finished when someone ticks it. Nothing says what "finished"
means, nobody checks, and nobody follows up unless the owner does. This
feature gives a task an **outcome** that someone signs off, and then puts an
agent in charge of the chasing: it follows up with the team on Slack and
email, reads the evidence against the outcome, and brings the owner only the
decisions that are his.

It is built in four slices. Each is useful alone and each sits behind its own switch:

| Slice | Contains | Uses Claude | Switch | Built |
|---|---|---|---|---|
| **S1** | Outcomes, acceptance criteria, Submit for sign-off, Approve, Send back, on the web | No | Level 5 per person | Yes |
| **S2** | The agent follows up: one daily message per person with check-ins (buttons) and the requester's decisions; Submit and Send back as tools | No | `tasks_agent_followups` | Being built |
| **S3** | Claude drafts an outcome and criteria from a title, and reads the evidence against them; a person still decides | Yes | `tasks_ai` (+ `tasks_ai_budget_usd`) | Being built |
| **S4** | The agent approves tasks marked routine, proposes tasks from a typed goal, and adds a weekly part to the daily message | Yes | `tasks_agent_approvals` | Being built |

**S1 contains no agent.** It is the part every later slice stands on: an
agent cannot chase or check an outcome that was never written down.

---

## 1. Context

`008` gave everyone My Tasks and let people hand work to each other. It
decided, on purpose, that nothing is pushed (TP-08), that no AI reads a task
(T7, TP-22), that a task has no definition of done, and that every actor is a
person, the system or an import. Those were right for a personal list. They
are the reason the owner still does the following-up himself.

The research behind this spec (30 November 2026) found four things that shape
it:

1. Systems like this fail on unclear task definitions and on checking that
   passes work which was not done, more than on model quality. So the outcome
   and its criteria come first, and a person signs off until the checking has
   been watched working.
2. A follow-up that arrives at a fixed interval is muted within weeks. One
   message per person per day, sent only when something is due, is read.
3. An agent should say what it is, act only where it was asked to, and stop
   when told. Its every write must be traceable to it.
4. Fixed rules should decide *when* the agent acts. A model is worth its cost
   only for the two jobs that need reading: drafting criteria and comparing
   evidence against them.

## 2. Goals and non-goals

### 2.1 Goals

- A handed-out task can say what will be true when it is finished, in one
  sentence and up to five checks.
- Such a task is finished when the person who asked for it says so, not when
  the person doing it ticks a box.
- From S2, the agent does the following-up, within limits a person can read,
  and the owner hears only about decisions.
- Every step is in the audit log, or in the agent's own records, with who
  (or what) took it.

### 2.2 Non-goals

- A second task system. This extends `008`'s table, service and screens.
- Measuring people. No score, no count of tasks per person, no "response
  time" anywhere, in any slice (`008` §2.2 and §16 stand).
- Hours on a task. The day log stays the only record of time.
- Widening who can see a task. Sign-off goes to someone who already sees it.
- An autonomous agent with tools. Claude is called for single, structured
  answers; it never chooses its own next step.
- Reading typed Slack replies or email replies (see D6).

## 3. Principles

| ID | Principle |
|---|---|
| A-1 | **Outcome before activity.** The agent chases an outcome that is written on the task. A task with none is never chased. |
| A-2 | **Rules decide when, a model only reads.** What the agent does, and when, is fixed code. Claude drafts criteria and compares evidence; it starts nothing. |
| A-3 | **A named person owns every sign-off** until that person marks a task routine (S4). |
| A-4 | **The agent sees what its requester sees.** It acts on a task for the person who asked for it and has no sight of its own. |
| A-5 | **Quiet by default.** One message per person per working day at most; silence when nothing is due. |
| A-6 | **Traceable.** Every write by the agent is recorded as the agent's, with the rule or the model answer that caused it. |
| A-7 | **Off until switched on**: per person for S1, and by a setting for each of S2 to S4. |

## 4. User journeys

### 4.1 A task with an outcome (S1)

Navaneeth gives Deepika "Renew the SSL certificate". In the task he writes the
outcome, "The site serves a valid certificate until December 2027", and two
checks: "Browser shows no warning" and "Expiry date is in the ops calendar".
Deepika sees them on her task. Her task has no Done tick; it has **Submit**.

### 4.2 Submit, send back, approve (S1)

Deepika submits with a note: "Renewed, expires 3 Dec 2027." The task moves to
Waiting on Navaneeth and he gets one message. The second check is missing, so
he sends it back with "Add it to the ops calendar". She gets one message, the
task is Open again with his note on it. She adds the entry and submits again.
He approves; the task is Done and she is told.

### 4.3 The agent follows up (S2)

A task with an outcome is due tomorrow. At about 10:30 the agent sends Deepika
one Slack message (an email if she has no Slack account) with the task and
three buttons: *On track*, *Blocked*, *Need more time*. She presses
*Blocked* and types one line in the short form that opens; the line is kept on
the task as a comment. She is on leave on Friday, so nothing is sent then.
Navaneeth's own message the next working day lists the task under "Reported
blocked", beside the tasks waiting for his sign-off. If Deepika had left two
check-ins on the task unanswered, the agent would have told Navaneeth once and
stopped asking her until the task changed.

### 4.4 The agent reads the evidence (S3)

When Deepika submits, Claude compares her note with each check and answers
*met*, *not met* or *cannot tell*, each with one line of why. Navaneeth sees
that beside the Approve button. He still decides.

When Navaneeth writes a new task's outcome, he can press **Draft with
Claude**: Claude proposes an outcome and checks from the title and notes. He
edits them and saves; nothing is saved until he does.

### 4.5 The agent approves (S4)

Navaneeth marks the monthly "Reconcile the bank feed" task routine. When
every check comes back *met*, the agent approves it. The assignee is told at
once; Navaneeth reads it in his next daily message. Anything else waits for
him.

### 4.6 A goal becomes tasks (S4)

Navaneeth types a goal, "Launch the Academy's January cohort". The agent
proposes up to eight tasks, each with an outcome, checks and a suggested
person. He edits two, drops one and confirms the rest one by one. Nothing is
created until he confirms it.

### 4.7 The week (S4)

On his first working day of the week, Navaneeth's daily message also lists
the outcomes approved last week, the ones still waiting for him, and what was
reported blocked. It names tasks; it counts nobody.

## 5. Functional requirements — S1 outcomes

| ID | Requirement |
|---|---|
| FR-AGT-OUT-01 | A task with no workspace MAY carry an **outcome**: one sentence of 1 to 500 characters saying what will be true when it is finished, and up to five **acceptance criteria** of 1 to 200 characters each. Criteria need an outcome. |
| FR-AGT-OUT-02 | Only the **requester** (the task's creator) MAY set, change or remove the outcome and criteria, and only with level 5 switched on (FR-AGT-ROLL-01). Anyone else is refused 403 "Only the person who asked for this task can set its outcome."; a requester below level 5, 403 "Outcomes are not switched on for you yet." A Done or Cancelled task is refused 422 "This task is closed."; a submitted one, 422 "Send this task back before changing its outcome." Removing the outcome removes its criteria, and the requester MAY remove it without level 5, so lowering a person's level never strands a task. |
| FR-AGT-OUT-03 | A CRM task carries no outcome (D7). Setting one is refused 422 "A CRM task cannot carry an outcome yet." Linking a CRM record to a task that has one is refused 422 "Remove the outcome before linking a CRM record." The database refuses it too. |
| FR-AGT-OUT-04 | Everyone who can see the task sees its outcome and criteria. Who can see a task does not change (`008` §3). |
| FR-AGT-OUT-05 | The next occurrence of a recurring task copies the outcome and criteria, and starts with nothing submitted. |
| FR-AGT-OUT-06 | Outcome and criteria are set through `PATCH /tasks/{id}` and so through the `task_update` tool. `create_task`'s payload does not change (`008` plan §9 rule 2). |

## 6. Functional requirements — S1 sign-off

A task **needs sign-off** when it has an outcome, its assignee is not its
requester, and its requester still has an active account.

| ID | Requirement |
|---|---|
| FR-AGT-REV-01 | A task that needs sign-off is marked Done only by its requester. Anyone else, through the tick, the status field or a tool, is refused 422 "This task has an outcome. Submit it for sign-off instead." |
| FR-AGT-REV-02 | **Submit.** The assignee of an Open or Waiting task that needs sign-off sends a note of 1 to 2,000 characters saying what was done and where to see it. In one write the note is kept as a comment of kind `evidence`, the task becomes Waiting on the requester, and the time is recorded. Submitting accepts a New task (`008` FR-TASK-DEL-02). |
| FR-AGT-REV-03 | Submit is refused: 403 "Only the person this task is assigned to can do that." for anyone else; 422 "This task needs no sign-off; mark it done." when it needs none; 422 "This task is already waiting for sign-off." when submitted; 422 "This task is closed." when Done or Cancelled. |
| FR-AGT-REV-04 | **Approve.** The requester marks the task Done, by the Approve button, the tick or the status field; it is the same write and is audited `task.approved`. |
| FR-AGT-REV-05 | **Send back.** The requester of a submitted task sends a note of 1 to 2,000 characters. In one write the note is kept as a comment of kind `sent_back` and the task is Open again with nothing submitted. Refused 403 "Only the person who asked for this task can do that." for anyone else, and 422 "This task is not waiting for sign-off." when nothing is submitted. |
| FR-AGT-REV-06 | A submitted task stops being submitted when its status or what it waits on changes; the assignee MAY withdraw by setting it Open. Changing its assignee or handing it back while it is submitted is refused 422 "This task is waiting for sign-off." |
| FR-AGT-REV-07 | A task whose requester no longer has an active account needs no sign-off; its assignee completes it as any task. |
| FR-AGT-REV-08 | Submit and Send back work for anyone with My Tasks (level 1): the level decides who may *ask* for an outcome, never who may answer one. |
| FR-AGT-REV-09 | The task as returned says whether it needs sign-off, whether it is submitted and since when, and what the reader may do (set the outcome, submit, approve, send back). The web shows Submit in place of the Done tick to a reader who may not approve. |
| FR-AGT-REV-10 | One task's detail carries its submit and send-back notes, oldest first, for whoever can see the task, so a person without phase 2 (where comments are read) still reads why a task came back. |
| FR-AGT-REV-11 | *(S3)* A sign-off note (a comment of kind `evidence` or `sent_back`) cannot be deleted, by its author or anyone: 422 "A sign-off note cannot be deleted." Claude's reading and the agent's approval rest on it (FR-AGT-AI-02, FR-AGT-AUTO-01). |

### 6.1 Messages — S1

| ID | Requirement |
|---|---|
| FR-AGT-MSG-01 | Submitting MUST tell the requester once; approving and sending back MUST tell the assignee once. Through the portal's existing channel (`notify.deliver`, Slack DM and email), with ids only in the queue, the text built when sent, and a sent marker, as `008` FR-TASK-DEL-07. Never to the person who acted. |
| FR-AGT-MSG-02 | These three are sent whatever the actor's level, because the task carries an outcome only when its requester switched that on. |
| FR-AGT-MSG-03 | Approving a task that needs sign-off sends the assignee "approved" and does not send the requester `008`'s "completed". |
| FR-AGT-MSG-04 | *(S2, D16)* The person a sign-off or delegation message names is fixed when the message is queued, not read from the task when it is sent: it is the person whose write caused the message. For `submitted`, the author of the evidence note; for `sent_back`, the author of the note; for `approved`, the approver ("The task agent" for an agent's approval, S4); for `completed`, the person who completed it; for `assigned`, the person who assigned it; for `handed_back`, the person who handed it back. A later write to the task never changes the name. A job queued before this change names the person S1 named (the task's last writer, or for `assigned` and `handed_back` its `assigned_by`). |

These messages are the portal's event messages. They are not agent messages
and do not count toward FR-AGT-FOL-04's limit.

### 6.2 Rollout

| ID | Requirement |
|---|---|
| FR-AGT-ROLL-01 | Outcomes are **level 5** of `profiles.tasks_level` and `tasks_default_level`. The range becomes 0 to 5. Nobody's level changes with this release, so the feature is off for everyone until an admin raises a level. |
| FR-AGT-ROLL-02 | S2, S3 and S4 are each switched by their own setting, off by default, and act only on tasks whose requester has level 5. |
| FR-AGT-ROLL-03 | The settings are portal settings (`app_settings`), changed by an admin through `PUT /admin/settings/{key}` or the `update_setting` tool (D15): `tasks_agent_followups` (S2, `false`), `tasks_ai` (S3, `false`), `tasks_ai_budget_usd` (S3, `"25.00"`), `tasks_agent_approvals` (S4, `false`). A switch takes `true` or `false` only: anything else is refused 422 "*key* must be true or false." The budget takes an amount from 0 to 10,000: anything else is refused 422 "tasks_ai_budget_usd must be an amount of US dollars from 0 to 10000." The web learns what is switched on only from what the server computes for the reader (`sign_off.may.*`, `sign_off.following`, `/me` `tasks.goals`), never from the settings themselves. |

## 7. Functional requirements — S2 the agent follows up

| ID | Requirement |
|---|---|
| FR-AGT-FOL-01 | The agent **follows** a task while all of these hold: `tasks_agent_followups` is on; the task needs sign-off; it is Open or Waiting; its requester's level is 5; and its requester has not switched "Agent follows up" off on it (D3, FR-AGT-FOL-10). It never follows a task with no outcome, a private task (one whose assignee is its creator), or a CRM task (none carries an outcome, D7). |
| FR-AGT-FOL-02 | An hourly job decides, by fixed rules counted in the **assignee's** working days (FR-AGT-FOL-04), whether a followed task is due a check-in: **overdue** (due date before today); **due soon** (due today or on the assignee's next working day); or **untouched** (neither the task nor any check-in answer on it changed for three whole working days before today). No check-in is sent for a submitted task; to an assignee whose My Tasks is off (they could not answer it, FR-AGT-FOL-12); within three working days of the task's last check-in; after two unanswered check-ins (FR-AGT-FOL-05); or after a *Need more time* answer until the date asked for, unless the task changed since that answer. A check-in counts, for these rules and FR-AGT-FOL-05, only once the message carrying it was sent. |
| FR-AGT-FOL-03 | A **check-in** is part of the person's one agent message for the day (FR-AGT-FOL-04). The message goes by Slack DM when the person has a Slack account (found by their email), and by email otherwise; never both (D12). Only Slack's answer that no account has that email counts as "no Slack account": when Slack cannot be reached, limits the call or refuses the message, nothing is sent that hour and a later hour of the window tries again, never by email. When Slack's answer to the message itself is lost (a timeout after it was sent), the day counts as sent and nothing more is sent that day. On Slack each task due a check-in shows its title, outcome and why it is due, with three buttons: *On track*, *Blocked*, *Need more time*. *Blocked* opens a short Slack form asking what is in the way (1 to 500 characters, required). *Need more time* opens a form asking for the date needed (after the person's today and within 90 days, required) and an optional note (up to 500 characters). By email each task carries a link to it in the portal, which offers the same three answers (FR-AGT-FOL-11). The answer is kept as a comment of kind `checkin`, written by the person who answered; it does not change the task. |
| FR-AGT-FOL-04 | **Limits (D5).** At most one agent message per person per working day, combining the person's check-ins, their decisions as a requester (FR-AGT-FOL-06) and, from S4, the week (FR-AGT-AUTO-03). None on a weekend, on a holiday of the person's location, or on a day the person has any leave booked: half-day and pending leave included, work from home not. None outside 10:00 to 17:00 in the person's own timezone (`profiles.timezone`). A day missed in one hour is caught up in a later hour of the same window, never on another day. |
| FR-AGT-FOL-05 | When the two latest check-ins on a task since it last changed are both unanswered, the agent sends no more check-ins on it until the task changes, and tells the requester once, in their daily message from the day after the second check-in. |
| FR-AGT-FOL-06 | The requester's part of the daily message, **Your decisions**, lists: tasks waiting for their sign-off (every working day while they wait); tasks reported *Blocked*, with the note (once per answer); tasks whose assignee asked for more time, with the date and note (once per answer); and tasks that went unanswered (once, FR-AGT-FOL-05). Each names the task and the person concerned: its assignee for a task waiting, the person who answered or was asked for a check-in. Nothing is sent on a day when no part of the message has anything. |
| FR-AGT-FOL-07 | In S2 the agent writes nothing to a task or a comment. Its writes are its own records: each daily message (person, local date, channel) and each check-in (task, person, **the rule that caused it**, and the answer). These records are the trace of what it did and why (A-6). From S4 its one write to a task, an approval, is audited with the actor kind `agent` (FR-AGT-AUTO-04, FR-AGT-CHG-06). It acts on a task only as the task's requester could (A-4), and messages only the task's requester and assignee, who both can see it. |
| FR-AGT-FOL-08 | Every agent message opens with "From the portal's task agent" and ends by saying how to stop it for a task: the person who asked for the task turns off "Agent follows up" on it. Its subject never carries a task's title. |
| FR-AGT-FOL-09 | Submit and Send back are added as tools (`task_submit`, `task_send_back`) so Claude clients can do what the web does (D11). |
| FR-AGT-FOL-10 | **Agent follows up**, a switch on each task, is on by default. Only the requester changes it, at any level, on a task with no workspace: anyone else is refused 403 "Only the person who asked for this task can change whether the agent follows it."; on a CRM task, 422 "A CRM task cannot carry an outcome yet." The web shows it to the requester while `tasks_agent_followups` is on and the task needs sign-off and is open. The next occurrence of a recurring task copies it. |
| FR-AGT-FOL-11 | The person a check-in was sent to sees it on the task in the portal while it is unanswered, the task is open and they are still its assignee, with the same three answers and forms. A link `…/tasks?task=<id>` opens the task; for a CRM-only person the link is `…/crm?task=<id>`, which opens the task in My Tasks of the workspace they used last. Only that person may answer, once. On the web each reader answers only their own check-in, so anyone else, and a person no longer the task's assignee, is refused 422 "There is no check-in to answer on this task."; from Slack, a press by another Slack user is refused "This check-in was sent to someone else." (FR-AGT-FOL-12). The rules also refuse 403 "Only the person this check-in was sent to can answer it." when the actor is not the check-in's person, a guard neither path can reach. A second answer is refused 422 "This check-in has already been answered."; a closed task, 422 "This task is closed."; *Blocked* with no note, 422 "Say what is in the way."; *Need more time* with no date, 422 "Pick the date you need."; a date not after today, 422 "Pick a date after today."; one more than 90 days ahead, 422 "Pick a date within 90 days." |
| FR-AGT-FOL-12 | A Slack button press or form is accepted only from the Slack user the message was sent to, and acts as the portal person it was sent to, who must still be active with My Tasks on and still the task's assignee. It needs no Slack profile lookup, so it is answered within Slack's three seconds; a refusal on the *Blocked* or *Need more time* form is shown on the form, never as a Slack error. A CRM-only person answers as anyone else. |

## 8. Functional requirements — S3 Claude reads

| ID | Requirement |
|---|---|
| FR-AGT-AI-01 | On request, Claude drafts an outcome and up to five criteria from a task's title and notes. Only someone who may set the task's outcome (FR-AGT-OUT-02) may ask. The draft is made in the background and the web waits for it. While a draft of the task for that person is still being made, asking again returns that draft instead of queuing another. The requester edits it and saves; nothing is saved unasked. |
| FR-AGT-AI-02 | When a task is submitted and its requester is active at level 5 (FR-AGT-ROLL-02), Claude compares the evidence note with each criterion (with the outcome alone when there are none) and returns *met*, *not met* or *cannot tell*, each with one line of reason. The reading is stored with its model and time (`009` P-2) for that submission, and shown, in words, beside Approve to everyone who can see the task while it is submitted. A new submission gets a new reading. |
| FR-AGT-AI-03 | Each is one structured-output call through the tasks' own wrapper of `009`'s Claude client, run as a `crm_ai.task_*` job on `worker-crm-ai` (D14). The API never calls Claude: it queues the job, and the web asks again until the answer is there. The task's text is passed as quoted data. No tool loop. |
| FR-AGT-AI-04 | A tasks budget separate from any CRM workspace's, `tasks_ai_budget_usd` (default USD 25 a month, D8), with its own record of each call's cost. Before each call, a month's spend at or over the budget stops it. At the cap, asking for a draft is refused 422 "This month's tasks AI budget is spent; sign-off works without it." and a reading is recorded as skipped with that sentence, which the web shows. Sign-off works without either. |
| FR-AGT-AI-05 | Task text is sent to Claude only for a task that has an outcome, or, for a draft, when its requester asks while writing one. It is never sent for a private task (one whose assignee is its creator): asking is refused 422 "Claude does not read a task you keep for yourself." It is never sent for a CRM task. |
| FR-AGT-AI-06 | `tasks_ai` is off by default. While it is off nothing is sent to Claude, the web shows no draft button and no reading, and asking for a draft is refused 403 "Claude is not switched on for tasks." When Claude's prices are not configured, asking is refused 422 "Claude's prices are not set up yet."; when its key is missing on the worker, the draft or reading ends with "Claude is not set up yet."; when it fails or answers out of shape twice, with "Claude could not answer this time."; when nothing answers within 30 minutes, with "Claude did not answer in time." |
| FR-AGT-AI-07 | Phone numbers in a task's text are replaced before it is sent (as `009`). In S3 the portal adds no person's name or email to what it sends; the text people wrote (title, notes, outcome, checks, evidence note) is sent as written, with phone numbers removed. |

## 9. Functional requirements — S4 the agent decides

| ID | Requirement |
|---|---|
| FR-AGT-AUTO-01 | A requester MAY mark a task **routine** (FR-AGT-AUTO-05). When Claude's reading of a routine task's current submission has every check *met*, and `tasks_agent_approvals`, `tasks_ai` and `tasks_agent_followups` are all on (the last because the requester is told through the daily message), and the requester is active at level 5, and the task has not changed since it was read, the agent approves it. The assignee is told at once, by S1's `approved` message naming "The task agent"; the requester is told in their next daily message, under "Approved by the agent", even when that task was the only one the agent followed for them. Any *not met* or *cannot tell* waits for the requester. The reading rests on the evidence note, which the assignee writes: marking a task routine is the requester's acceptance that the assignee's own account, read by Claude, is enough (§15). |
| FR-AGT-AUTO-02 | From a goal the requester types (1 to 1,000 characters), Claude proposes at most eight tasks, each with a title, an outcome, up to five criteria and a suggested assignee from the people the requester may hand tasks to. Only a requester at level 5 may ask, and only while `tasks_ai` and `tasks_agent_approvals` are on: otherwise 403 "Outcomes are not switched on for you yet." or "Planning with the agent is not switched on.". While their last goal is still being read, another is refused 422 "Your last goal is still being read; try again in a minute.". Nothing is created until the requester confirms a proposal (D4), which they may edit first, or drops it. Each confirmed proposal becomes a task they created, with its outcome. The goal's text is cleared once every proposal is handled, and proposals are deleted after 24 hours. People's display names are sent to Claude for this; their emails are not. |
| FR-AGT-AUTO-03 | **The week.** On the first working day of the week of each requester who is active at level 5, their daily message also lists, by title: outcomes approved last week (tasks they asked someone else for, never one they keep for themselves); outcomes waiting for their sign-off; and tasks reported *Blocked* last week that are still open. A requester whose only news is the week still gets it. A week with nothing in any of the three adds nothing. It needs `tasks_agent_followups` and `tasks_agent_approvals` on. Tasks are named; people are not counted. |
| FR-AGT-AUTO-04 | The agent's approval is one write with the actor kind `agent`, acting for the requester (the requester is the audit row's actor id), audited `task.auto_approved`. The task's history shows it as "Task agent". The database refuses a write with actor kind `agent` to anything but: an update of a task with no workspace that its actor id created, changing only what an approval changes (status to Done, `completed_at`, `submitted_at`, `accepted_at`, Waiting on, `recurrence_spawned`); and, in the same call, the insert of that recurring task's next occurrence and of the next occurrence's project links. |
| FR-AGT-AUTO-05 | **Routine**, a switch on each task, is off by default. Only the requester changes it. Turning it on needs level 5, `tasks_agent_approvals` on (403 "The agent's approvals are not switched on.") and an outcome (422 "Give this task an outcome before marking it routine."), and is refused on a closed or submitted task as an outcome change is (FR-AGT-OUT-02). Turning it off is allowed at any level and any time. Removing the outcome turns it off. The next occurrence of a recurring task copies it. |

## 10. Changes to existing specs and behaviour — FR-AGT-CHG

Stated plainly. The first four were built with S1 and written into `008`. The
rest were taken on 1 December 2026 with the decisions in §12 and belong to S2
to S4.

| ID | Change | Slice |
|---|---|---|
| FR-AGT-CHG-01 | **`008` FR-TASK-ROLL-01 and TP-11 amended**: the level runs 0 to 5; level 5 switches on outcomes. | S1 |
| FR-AGT-CHG-02 | **`008` FR-TASK-LIST-05 amended**: completing is one tap except on a task that needs sign-off, which its assignee submits. | S1 |
| FR-AGT-CHG-03 | **`008` FR-TASK-DEL-05 amended**: on a task that needs sign-off the creator is told when it is submitted, and the assignee when it is approved or sent back. | S1 |
| FR-AGT-CHG-04 | **`008` "a task has no definition of done"** no longer holds for a task its requester gave an outcome. | S1 |
| FR-AGT-CHG-05 | **`008` TP-08 and FR-TASK-DEL-08 reversed** ("no new pushed message", "no new reminder is sent for other tasks"): the agent sends one daily message with check-ins and decisions, within FR-AGT-FOL-04's limits. | S2 |
| FR-AGT-CHG-06 | **`008` actors widened**: a fourth actor kind, `agent`, beside user, system and import, for the agent's approval only. Its first write is in S4, so it is added there. | S4 |
| FR-AGT-CHG-07 | **`008` T7, TP-22 and §2.2 narrowed**: quick add and voice splitting stay rule-based, but Claude reads the text of a task that has an outcome, or is getting one at its requester's request. | S3 |
| FR-AGT-CHG-08 | **`009` P-1 narrowed** ("AI suggests, a person approves"): the agent approves a task its requester marked routine. | S4 |
| FR-AGT-CHG-09 | **Constitution, the Employee's Journey** (D13): after "her day log stays the only record of her time" add: "When someone gives her a task with a stated outcome, she submits it and that person signs it off. The portal's agent may remind her of it, at most once a working day and never on a day she is away; it reads only tasks that carry an outcome, and never a task she keeps for herself." A MINOR amendment, v1.3.0 to v1.4.0, made by tasks.md T042 before S2 is released. | S2 |
| FR-AGT-CHG-10 | **`008` FR-TASK-DEL-04 narrowed** ("its author may delete a comment"): not a sign-off note (FR-AGT-REV-11). | S3 |
| FR-AGT-CHG-11 | **`008` channels widened**: an audit row's channel may also be `slack`, for a check-in answered from Slack. | S2 |

**Unchanged:** who can see a task (`008` T4, T5), "admins get no extra sight",
no hours on a task, no count of tasks per person, and `008` §16 "Not a
monitoring tool".

## 11. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-AGT-01 | S1 adds no service, queue, dependency or table. S2 to S4 add no service, queue or dependency: their jobs run on the existing `worker`, `beat` and `worker-crm-ai`. |
| NFR-AGT-02 | Logs carry ids and outcomes of jobs only, never a title, an outcome sentence, a criterion, a note, a goal or a model's answer (`008` NFR-TASK-04). An agent message's subject carries no title. |
| NFR-AGT-03 | Every new task route is in the privacy sweep (`008` FR-TASK-VIS-01): a person who cannot see a task gets 404 from it, and a person who did not ask for a draft or a goal gets 404 from it. |
| NFR-AGT-04 | The schema change of each slice is one numbered, reversible migration: `077` (S1), `078` (S2), `079` (S3), `080` (S4). |
| NFR-AGT-05 | From S3, a managed task should cost about 2 US cents in model calls. This is an estimate from published prices, not a measurement. |
| NFR-AGT-06 | Every new table has row-level security on with no policy and no grant to `anon` or `authenticated`; every new database function is revoked from `PUBLIC`, `anon` and `authenticated` and executable by `service_role` only. |
| NFR-AGT-07 | No per-person number is shown, sent, returned or logged anywhere: no count of check-ins, answers, approvals or tasks per person (D9). |
| NFR-AGT-08 | The hourly job ends within 300 seconds; people it did not reach are reached in a later hour of their window. |

## 12. Decisions

The owner answered one question (D1) and, on 1 December 2026, said: "use
recommended options for all the questions. Complete end to end." Every row
below is therefore the recommended option, taken that day while he was away.
Each is his to reverse; reversing one changes only the slice named.

| ID | Question | Taken | Status |
|---|---|---|---|
| **D1** | Who signs off finished work? | The person who asked for the task (its creator) signs it off. The owner signs off what he hands out. His answer: "Mostly I sign off the finished work". | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D2** | Who signs off a task someone else on the team handed out? | **A**: whoever handed it out (its creator). Not B (the owner signs off project and CRM tasks) or C (the owner signs off everything, which would widen his sight). | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D3** | Which tasks does the agent follow? | Every task that needs sign-off, with a per-task switch, "Agent follows up", for its requester to stop it. Never a private task. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D4** | May the agent create or assign a task alone? | No. It proposes and a person confirms each proposal. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D5** | How often may it message someone? | At most one agent message per person per working day. Never on a weekend, a holiday of the person's location, or a day with any leave booked (half-day and pending included). Only from 10:00 to 17:00 in the person's own timezone. After two unanswered check-ins on a task it tells the requester once and stops checking in until the task changes. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D6** | Does it read typed Slack or email replies? | No. Buttons and a short Slack form (modal) only; email links to the portal. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D7** | Do CRM tasks carry outcomes? | No, in any slice of this spec. CRM tasks keep the CRM's rules and write path. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D8** | Model and budget | The model is the code constant `009` uses (`ai_rules.CRM_AI_MODEL`, `claude-sonnet-5-5`), not a setting. The tasks budget is USD 25 a month. The two settings are the switch `tasks_ai` and the budget `tasks_ai_budget_usd`. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D9** | Are there per-person numbers? | None, in any slice, anywhere: page, message, tool, API answer or log. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D10** | How is S1 switched on? | Level 5 of the existing per-person level; nobody's level changes at release. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D11** | Tools for Submit and Send back | `task_submit` and `task_send_back`, in S2. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D12** | Slack, email or both for agent messages? | Slack when the person has a Slack account (found by email), else email; never both. A new send path in `services/notify`; `deliver()` is not changed. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D13** | The constitution amendment of FR-AGT-CHG-09 | Made, with FR-AGT-CHG-09's exact wording, as v1.4.0 (MINOR), following the constitution's amendment process and its Sync Impact Report convention (tasks.md T042). | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D14** | Where do S3's Claude calls run? | On `worker-crm-ai`, as Celery tasks named `crm_ai.task_*`. The API never calls Claude: a draft is queued and the web asks again. A workspace-free tasks wrapper reuses `claude.messages` and `009`'s pure `ai_rules` helpers, with its own usage table and spend function, and its budget in `app_settings`. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D15** | How are S2 to S4 switched? | Each by an `app_settings` row, off by default: `tasks_agent_followups`, `tasks_ai` (with `tasks_ai_budget_usd` = 25), `tasks_agent_approvals`. An admin sets them through the existing `update_setting` tool and route, validated in `api/admin.py`. The web learns only server-computed flags (`sign_off.may.*`, `sign_off.following`, `/me` `tasks.goals`). Level 5 is still read in one place, `domain/tasks/outcomes.py`. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |
| **D16** | Who do sign-off messages name? | The person who acted, fixed when the message is queued (FR-AGT-MSG-04), not the task's last writer when the job runs. | Recommended, taken 1 Dec 2026 while the owner was away — his to reverse |

## 13. Acceptance criteria

S1
- [x] With nobody at level 5, every existing task test passes unchanged in behaviour.
- [x] A requester at level 5 sets an outcome and up to five criteria on a task with no workspace; a sixth criterion, a criterion without an outcome, and an outcome on a CRM task are refused.
- [x] The assignee, an admin and a person at level 4 cannot set an outcome.
- [x] The assignee of a task that needs sign-off cannot mark it Done by the tick, the status field or `task_complete`; the task is unchanged.
- [x] Submitting moves the task to Waiting on the requester, keeps the note as an `evidence` comment, and sends the requester exactly one message.
- [x] Sending back reopens the task, keeps the note as a `sent_back` comment, and sends the assignee exactly one message.
- [x] The requester's Done approves: the task is Done, the audit row says `task.approved`, the assignee gets exactly one message and the requester none.
- [x] A person who cannot see the task gets 404 from Submit and Send back.
- [x] A task with an outcome that its requester does themselves is completed with one tap.
- [x] The next occurrence of a recurring task carries the outcome and criteria and is not submitted.
- [x] An admin can set a person's level to 5 and the default to 5; 6 is refused.

S2
- [ ] With `tasks_agent_followups` off (the default), the hourly job sends nothing and writes nothing, and no task shows "Agent follows up".
- [ ] With it on, a followed task due tomorrow gets its assignee exactly one message at the first hourly run inside 10:00–17:00 of the assignee's timezone, with that task and three buttons; a second run the same day sends nothing.
- [ ] Two followed tasks due a check-in for the same person, and that person's own task waiting for their sign-off, arrive in one message, not three.
- [ ] Nothing is sent to a person on a Saturday, on a holiday of their location, or on a day with half-day pending leave; at 09:59 or 17:00 local time; or for a task whose requester is below level 5, whose requester turned "Agent follows up" off, or that is private, submitted, or has no outcome.
- [ ] A person in `Australia/Sydney` is messaged inside their own 10:00–17:00, which falls on different Asia/Kolkata hours.
- [ ] A person with a Slack account gets the message on Slack only; a person with none gets it by email only; with neither configured nothing is recorded as sent and a later hour tries again.
- [ ] A Slack lookup that is rate-limited, times out or fails for any reason but "no such user" sends no email; the day is released and a later hour sends on Slack. A timeout on the message itself after it was posted sends nothing more that day.
- [ ] A day claimed but never sent (the worker stopped) is released within the hour after, and its check-ins never count as unanswered.
- [ ] A CRM-only assignee with no Slack account opens the check-in from the emailed link (`…/crm?task=<id>`), lands on the task in My Tasks and answers it.
- [ ] *On track* from Slack keeps a `checkin` comment by the assignee, audited with channel `slack`, and leaves the task unchanged; pressing it again is refused "This check-in has already been answered."; a press from another Slack user is refused and writes nothing.
- [ ] *Blocked* opens the form; submitting it with no note is refused on the form; with a note the comment says "Blocked: …"; the requester's next daily message lists the task under "Reported blocked" once, and the one after does not.
- [ ] *Need more time* with a date keeps a comment with the date; no check-in is sent on the task before that date unless the task changes.
- [ ] Two unanswered check-ins on a task stop further check-ins on it; the requester is told once, the next day; editing the task starts the rules again.
- [ ] Every agent message says it is from the portal's task agent and how to stop it, and its subject carries no title; no log line written by the job or the answer path contains a title, an outcome, a criterion or a note.
- [ ] The person a check-in was sent to answers it from the task in the portal with the same three answers; on the web anyone else who can see the task gets 422 "There is no check-in to answer on this task." and anyone who cannot gets 404; from Slack another Slack user gets "This check-in was sent to someone else.".
- [ ] After the task is reassigned, the former assignee's open check-in is gone from the task and cannot be answered from the web or Slack.
- [ ] A *Blocked* form submitted by a person whose My Tasks was switched off shows the refusal on the form.
- [ ] A person who cannot see the task gets 404 from `POST /tasks/{id}/checkin`.
- [ ] Only the requester can turn "Agent follows up" off or on; the next occurrence copies it.
- [ ] `task_submit` and `task_send_back` do what the web's Submit and Send back do, with the same refusals.
- [ ] Each sign-off and delegation message names the person who acted, even when someone else edits the task before the message is sent.
- [ ] The constitution reads v1.4.0 with FR-AGT-CHG-09's sentence in the Employee's Journey.

S3
- [ ] With `tasks_ai` off (the default), no Claude call is made, the draft button and reading are absent, and asking for a draft is refused 403.
- [ ] With it on, the requester's **Draft with Claude** returns an outcome and up to five criteria that fill the form unsaved; the task is unchanged until they save.
- [ ] Asking for a draft on a private task, a CRM task, a closed or submitted task, or as anyone but the requester at level 5, is refused before anything is queued.
- [ ] Submitting queues one reading; it shows *met*, *not met* or *cannot tell* in words with a reason per check, the model and the time, beside Approve; Approve and Send back work whatever it says.
- [ ] A second submission after a send-back gets its own reading; the first is not shown.
- [ ] No reading is queued or sent to Claude when the requester is below level 5 or inactive, at submission or when the job runs.
- [ ] Asking for a draft again while one is queued returns the same draft and queues nothing.
- [ ] With a month's spend at the budget, a draft is refused with the budget sentence and a reading is recorded as skipped with it; sign-off still works.
- [ ] Every call writes one usage row per attempt in the tasks' own usage table, never in `crm_ai_usage`; a CRM workspace's spend is unchanged.
- [ ] No API module imports the Claude client or the tasks wrapper; every Claude call runs in a `crm_ai.task_*` job routed to `crm-ai`.
- [ ] The text sent to Claude has the task's text inside quoted data blocks and no phone number.
- [ ] Deleting an `evidence` or `sent_back` comment is refused "A sign-off note cannot be deleted."
- [ ] A reading or draft that waited 30 minutes ends with "Claude did not answer in time."; drafts are deleted after 24 hours.

S4
- [ ] With `tasks_agent_approvals` off (the default), no task is approved by the agent, no routine switch shows, and `/me` says `goals: false`.
- [ ] A routine task whose reading is all *met* is Done; its audit row has actor kind `agent`, the requester as actor id, and action `task.auto_approved`; its history shows "Task agent"; the assignee gets one `approved` message naming "The task agent"; the requester sees it once in their next daily message.
- [ ] A routine task with any *not met* or *cannot tell*, or changed after it was read, or whose requester is inactive or below level 5, or with `tasks_agent_followups` off, is not approved by the agent.
- [ ] A requester whose only followed task the agent approved is told once, under "Approved by the agent", on their next working day.
- [ ] The database refuses an `agent` write to a task its actor did not create, to a CRM task, to a comment, any insert other than a recurring task's next occurrence and its links, a soft delete, and an update of any column an approval does not change (the assignee, the outcome, routine, follow).
- [ ] Approving a routine recurring task creates its next occurrence, routine too, with the task's project link.
- [ ] A goal returns at most eight proposals; none becomes a task until confirmed; a confirmed one is a task the requester created, with its outcome and criteria, assigned to the person chosen; a dropped one creates nothing; confirming one twice is refused; when creating the last proposal's task is refused, the proposal is still there to edit and confirm again.
- [ ] A person who did not type a goal gets 404 from every goal route.
- [ ] On a requester's first working day of the week their daily message lists last week's approved outcomes, those waiting, and those reported blocked, by title, with no count of any person's tasks; a task they keep for themselves is never listed; a requester below level 5 gets no week; an empty week adds nothing.
- [ ] Routine can be turned on only by the requester at level 5 with an outcome, and off by them at any time; removing the outcome turns it off.

## 14. Owner actions

1. Read §12 and reverse any decision you disagree with; each names the slice it changes.
2. ~~Free space in Docker on the development Mac.~~ Done: the database gate ran on 1 December 2026.
3. Approve `npx supabase db push` for migration `077`, then the deploy of S1.
4. Raise your own level to 5, hand out two or three tasks with outcomes, then raise the team's.
5. Tell the team before step 4 reaches them: what Submit is, who signs off, and that nothing is counted.
6. Before switching S2 on: confirm, explicitly, the wording of the constitution's v1.4.0 amendment (FR-AGT-CHG-09, made by T042 on your instruction to take the recommended options; the constitution asks for explicit agreement to an amendment), which is then recorded in its Sync Impact Report; approve `db push` for `078`; confirm the production email sender (`SMTP_FROM` is a placeholder unless set); check that Slack interactivity still points at `/api/v1/slack/interactions` (no new scope or URL is needed); then set `tasks_agent_followups` to `true`.
7. Before switching S3 on: approve `db push` for `079`; confirm the production Claude key on `worker-crm-ai` and the two price rates on `worker-crm-ai` and `api`; set `tasks_ai_budget_usd` if not 25; then set `tasks_ai` to `true`.
8. Before switching S4 on: approve `db push` for `080`; then set `tasks_agent_approvals` to `true`.

## 15. What this must not become

- **Not a monitoring tool.** The agent chases outcomes, not people. No page,
  message, tool or log counts tasks, replies or lateness per person.
- **Not a nag.** A message a person learns to ignore is worse than none. The
  limits in FR-AGT-FOL-04 are requirements, not defaults to be raised.
- **Not a judge without appeal.** A verdict from Claude is shown with its
  reason, and a person can always overrule it. Claude reads only the
  evidence note, which the person who did the work wrote: an approval by
  the agent (S4) accepts that person's own account, so it is used only on
  tasks the requester marked routine, the requester is told, and Reopen
  undoes it.
- **Not a way round privacy.** The agent sees a task only as its requester
  does. A private task is never read by a model or followed.
- **Not a timesheet.** A task still never carries hours.
