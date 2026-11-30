# Agent-Run Tasks

| | |
|---|---|
| **Feature** | `012-agent-tasks` |
| **Status** | Slice S1 specified and built on branch `012-agent-tasks` (migration `077`), not committed, not merged, not deployed. Migration `077` and its database tests have not yet run against a database. Slices S2 to S4 are specified here and **not built**: each reverses a written rule and waits for the owner's decisions in §12. |
| **Source** | [`source.md`](source.md): the owner's request of 30 November 2026. Where this file and the source disagree, this file wins. |
| **Depends on** | `008-tasks` (the task table, `create_task`, visibility, delegation, the per-person level); `009-crm-intelligence` (the AI worker, the one call wrapper, the budget) from S3; constitution v1.3.0 |

The number is `012` because `011` is taken by the branch `011-partner-by-hand`.

Today a task is finished when someone ticks it. Nothing says what "finished"
means, nobody checks, and nobody follows up unless the owner does. This
feature gives a task an **outcome** that someone signs off, and then puts an
agent in charge of the chasing: it follows up with the team on Slack and
email, reads the evidence against the outcome, and brings the owner only the
decisions that are his.

It is built in four slices, each useful alone and each behind its own switch:

| Slice | Contains | Uses Claude | Built |
|---|---|---|---|
| **S1** | Outcomes, acceptance criteria, Submit for sign-off, Approve, Send back, on the web | No | Yes |
| **S2** | The agent follows up: check-ins on Slack and email with buttons, limits, one daily decisions message to the requester | No | No |
| **S3** | Claude drafts criteria from a title and reads the evidence against them; a person still decides | Yes | No |
| **S4** | The agent approves tasks marked routine, proposes tasks from a typed goal, and sends a Monday summary | Yes | No |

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
- From S2, the following-up is done by the agent, within limits a person can
  read, and the owner hears only about decisions.
- Every step is in the audit log with who (or what) took it.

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
| A-2 | **Rules decide when, a model only reads.** What the agent does and when is fixed code. Claude drafts criteria and compares evidence; it starts nothing. |
| A-3 | **A named person owns every sign-off** until that person marks a kind of task routine (S4). |
| A-4 | **The agent sees what its requester sees.** It acts on a task for the person who asked for it and has no sight of its own. |
| A-5 | **Quiet by default.** One message per person per working day at most; silence when nothing is due. |
| A-6 | **Traceable.** Every write by the agent is audited as the agent, with the rule or the model answer that caused it. |
| A-7 | **Off until switched on**, per person for S1 and by a setting for S2 to S4. |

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

A task with an outcome is due tomorrow and has not moved for three working
days. At 10:00 the agent sends Deepika one Slack message with three buttons:
*On track*, *Blocked*, *Need more time*. She is on leave on Friday, so nothing
is sent then. After two check-ins with no answer the agent tells Navaneeth
once, in his daily decisions message.

### 4.4 The agent reads the evidence (S3)

When Deepika submits, Claude compares her note with each check and answers
*met*, *not met* or *cannot tell*, each with one line of why. Navaneeth sees
that beside the Approve button. He still decides.

### 4.5 The agent approves (S4)

Navaneeth marks the monthly "Reconcile the bank feed" task routine. When
every check comes back *met*, the agent approves it and tells both of them.
Anything else waits for him.

## 5. Functional requirements — S1 outcomes

| ID | Requirement |
|---|---|
| FR-AGT-OUT-01 | A task with no workspace MAY carry an **outcome**: one sentence of 1 to 500 characters saying what will be true when it is finished, and up to five **acceptance criteria** of 1 to 200 characters each. Criteria need an outcome. |
| FR-AGT-OUT-02 | Only the **requester** (the task's creator) MAY set, change or remove the outcome and criteria, and only with level 5 switched on (FR-AGT-ROLL-01). Anyone else is refused 403 "Only the person who asked for this task can set its outcome."; a requester below level 5, 403 "Outcomes are not switched on for you yet." A Done or Cancelled task is refused 422 "This task is closed."; a submitted one, 422 "Send this task back before changing its outcome." Removing the outcome removes its criteria, and the requester MAY remove it without level 5, so lowering a person's level never strands a task. |
| FR-AGT-OUT-03 | A CRM task carries no outcome in S1 (D7). Setting one is refused 422 "A CRM task cannot carry an outcome yet." Linking a CRM record to a task that has one is refused 422 "Remove the outcome before linking a CRM record." The database refuses it too. |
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

### 6.1 Messages — S1

| ID | Requirement |
|---|---|
| FR-AGT-MSG-01 | Submitting MUST tell the requester once; approving and sending back MUST tell the assignee once. Through the portal's existing channel (`notify.deliver`, Slack DM and email), with ids only in the queue, the text built when sent, and a sent marker, as `008` FR-TASK-DEL-07. Never to the person who acted. |
| FR-AGT-MSG-02 | These three are sent whatever the actor's level, because the task carries an outcome only when its requester switched that on. |
| FR-AGT-MSG-03 | Approving a task that needs sign-off sends the assignee "approved" and does not send the requester `008`'s "completed". |

### 6.2 Rollout — S1

| ID | Requirement |
|---|---|
| FR-AGT-ROLL-01 | Outcomes are **level 5** of `profiles.tasks_level` and `tasks_default_level`. The range becomes 0 to 5. Nobody's level changes with this release, so the feature is off for everyone until an admin raises a level. |
| FR-AGT-ROLL-02 | S2, S3 and S4 are each switched by their own setting, off by default, and act only on tasks whose requester has level 5. |

## 7. Functional requirements — S2 the agent follows up (not built)

| ID | Requirement |
|---|---|
| FR-AGT-FOL-01 | The agent **follows** a task that needs sign-off unless its requester switched following off on that task (D3). It never follows a task with no outcome. |
| FR-AGT-FOL-02 | An hourly job decides by fixed rules whether a followed task is due a check-in: due within one working day, overdue, or untouched for three working days. |
| FR-AGT-FOL-03 | A check-in is one Slack DM (and email when Slack is not linked) with the title, the outcome and three buttons: *On track*, *Blocked*, *Need more time*. *Blocked* and *Need more time* open a short form. The answer is kept as a comment. |
| FR-AGT-FOL-04 | **Limits (D5).** At most one agent message per person per working day, combining every task due one. None on a weekend, a holiday or a day the person is on leave. None outside 10:00 to 17:00 in the person's own timezone. |
| FR-AGT-FOL-05 | After two check-ins on a task with no answer, the agent tells the requester once and stops checking in on it until the task changes. |
| FR-AGT-FOL-06 | The requester receives at most one **decisions message** a working day: tasks waiting for sign-off, tasks reported blocked, and tasks that went unanswered. Nothing is sent on a day with none. |
| FR-AGT-FOL-07 | The agent is a new audit actor, `agent`, with no account. Each of its writes records the rule that caused it. It reads and writes a task only on behalf of its requester (A-4). |
| FR-AGT-FOL-08 | Every agent message says it is from the portal's task agent and says how to stop it for that task. |
| FR-AGT-FOL-09 | Submit and Send back are added as tools (`task_submit`, `task_send_back`) so Claude clients can do what the web does. |

## 8. Functional requirements — S3 Claude reads (not built)

| ID | Requirement |
|---|---|
| FR-AGT-AI-01 | On request, Claude drafts an outcome and criteria from a task's title and notes. The requester edits and saves; nothing is saved unasked. |
| FR-AGT-AI-02 | When a task is submitted, Claude compares the evidence comment with each criterion and returns *met*, *not met* or *cannot tell* with one line of reason. The verdict is shown beside Approve and stored with its model and time (`009` P-2). |
| FR-AGT-AI-03 | Each is one structured-output call through `009`'s call wrapper on `worker-crm-ai`, with the task's text passed as quoted data. No tool loop. |
| FR-AGT-AI-04 | A tasks budget separate from any CRM workspace's (default USD 25 a month, D8). At the cap, drafting and reading stop and the web says so; sign-off works without them. |
| FR-AGT-AI-05 | Task text is sent to Claude only for a task that has an outcome, and never for a private task (one with no assignee but its creator). |

## 9. Functional requirements — S4 the agent decides (not built)

| ID | Requirement |
|---|---|
| FR-AGT-AUTO-01 | A requester MAY mark a task **routine**. When every criterion of a submitted routine task is *met*, the agent approves it and tells the requester and the assignee. Any *not met* or *cannot tell* waits for the requester. |
| FR-AGT-AUTO-02 | From a goal the requester types, the agent proposes tasks with outcomes, criteria and assignees. Nothing is created until the requester confirms each (D4). |
| FR-AGT-AUTO-03 | A Monday summary to each requester: outcomes approved last week, outcomes waiting, and what is blocked. Tasks are named; people are not counted. |

## 10. Changes to existing specs and behaviour — FR-AGT-CHG

Stated plainly. The first four are built with S1 and written into `008`. The
rest are **proposed**, belong to S2 to S4, and change nothing until the owner
agrees.

| ID | Change | Slice |
|---|---|---|
| FR-AGT-CHG-01 | **`008` FR-TASK-ROLL-01 and TP-11 amended**: the level runs 0 to 5; level 5 switches on outcomes. | S1 |
| FR-AGT-CHG-02 | **`008` FR-TASK-LIST-05 amended**: completing is one tap except on a task that needs sign-off, which its assignee submits. | S1 |
| FR-AGT-CHG-03 | **`008` FR-TASK-DEL-05 amended**: on a task that needs sign-off the creator is told when it is submitted, and the assignee when it is approved or sent back. | S1 |
| FR-AGT-CHG-04 | **`008` "a task has no definition of done"** no longer holds for a task its requester gave an outcome. | S1 |
| FR-AGT-CHG-05 | **`008` TP-08 and FR-TASK-DEL-08 reversed** ("no new pushed message", "no new reminder is sent for other tasks"): the agent sends check-ins and a daily decisions message. | S2 |
| FR-AGT-CHG-06 | **`008` actors widened**: a fourth actor kind, `agent`, beside user, system and import. | S2 |
| FR-AGT-CHG-07 | **`008` T7, TP-22 and §2.2 narrowed**: quick add and voice splitting stay rule-based, but Claude reads the text of a task that has an outcome. | S3 |
| FR-AGT-CHG-08 | **`009` P-1 narrowed** ("AI suggests, a person approves"): the agent approves a task its requester marked routine. | S4 |
| FR-AGT-CHG-09 | **Constitution, the Employee's Journey**: add after "her day log stays the only record of her time": "When someone gives her a task with a stated outcome, she submits it and that person signs it off. The portal's agent may remind her of it, at most once a working day and never on a day she is away; it reads only tasks that carry an outcome, and never a task she keeps for herself." A MINOR amendment (v1.4.0) that needs the owner's explicit agreement; the constitution is not edited by this feature. | S2 |

**Unchanged:** who can see a task (`008` T4, T5), "admins get no extra sight",
no hours on a task, no count of tasks per person, and `008` §16 "Not a
monitoring tool".

## 11. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-AGT-01 | S1 adds no service, queue, dependency or table. |
| NFR-AGT-02 | Logs carry ids and outcomes of jobs only, never a title, an outcome sentence, a criterion or a note (`008` NFR-TASK-04). |
| NFR-AGT-03 | Every new task route is in the privacy sweep (`008` FR-TASK-VIS-01): a person who cannot see a task gets 404 from it. |
| NFR-AGT-04 | The schema change is one numbered, reversible migration. |
| NFR-AGT-05 | From S3, a managed task should cost about 2 US cents in model calls. This is an estimate from published prices, not a measurement. |

## 12. Decisions

The owner answered one question. Every other row is a default this spec was
built on and is **his to confirm or change**.

| ID | Question | Owner said | Built or specified as | Status |
|---|---|---|---|---|
| **D1** | Who signs off finished work? | "Mostly I sign off the finished work" | The person who asked for the task signs it off. The owner signs off what he hands out. | **Reading of his answer, not confirmed** |
| **D2** | Who signs off a task someone else on the team handed out? | Not answered | **A**: whoever handed it out. *B*: the owner signs off project and CRM tasks. *C*: the owner signs off everything, which gives him sight of tasks he cannot see today and needs a constitution amendment. His D1 answer could mean B or C. | Default |
| **D3** | Which tasks does the agent follow? | Not asked | Every task that needs sign-off, with a switch on the task to stop it. A private task never. | Default (S2) |
| **D4** | May the agent create or assign a task alone? | Not asked | No. It proposes and a person confirms. | Default (S4) |
| **D5** | How often may it message someone? | Not asked | Once per person per working day at most; never on leave, a holiday or a weekend; after two unanswered check-ins it tells the requester once. | Default (S2) |
| **D6** | Does it read typed Slack or email replies? | Not asked | No. Buttons and a short form only. | Default (S2) |
| **D7** | Do CRM tasks carry outcomes? | Not asked | Not in S1. CRM tasks keep the CRM's rules and write path; they can follow once S1 has been used. | Default (S1) |
| **D8** | Model and budget | Not asked | The model `009` uses (`claude-sonnet-5-5`), USD 25 a month for tasks, both settings. | Default (S3) |
| **D9** | Are there per-person numbers? | "tracking metrics has no point if the outcome is not achieved" | None, in any slice. | Follows the source |
| **D10** | How is S1 switched on? | Not asked | Level 5 of the existing per-person level; nobody's level changes at release. | Default (S1) |
| **D11** | Tools for Submit and Send back | Not asked | Not in S1; with S2 (FR-AGT-FOL-09). In S1 `task_update` sets an outcome and `task_complete` approves. | Default (S1) |

## 13. Acceptance criteria

S1
- [ ] With nobody at level 5, every existing task test passes unchanged in behaviour.
- [ ] A requester at level 5 sets an outcome and up to five criteria on a task with no workspace; a sixth criterion, a criterion without an outcome, and an outcome on a CRM task are refused.
- [ ] The assignee, an admin and a person at level 4 cannot set an outcome.
- [ ] The assignee of a task that needs sign-off cannot mark it Done by the tick, the status field or `task_complete`; the task is unchanged.
- [ ] Submitting moves the task to Waiting on the requester, keeps the note as an `evidence` comment, and sends the requester exactly one message.
- [ ] Sending back reopens the task, keeps the note as a `sent_back` comment, and sends the assignee exactly one message.
- [ ] The requester's Done approves: the task is Done, the audit row says `task.approved`, the assignee gets exactly one message and the requester none.
- [ ] A person who cannot see the task gets 404 from Submit and Send back.
- [ ] A task with an outcome that its requester does themselves is completed with one tap.
- [ ] The next occurrence of a recurring task carries the outcome and criteria and is not submitted.
- [ ] An admin can set a person's level to 5 and the default to 5; 6 is refused.

S2 to S4: written with each slice's plan, once §12 is settled.

## 14. Owner actions

1. Confirm or change D1 to D11, D2 first.
2. Free space in Docker on the development Mac. The local database would not
   start on 30 November 2026 ("No space left on device"), so migration `077`
   was checked for syntax only and the database tests did not run.
3. Approve `npx supabase db push` for migration `077`, then the deploy.
4. Raise your own level to 5, hand out two or three tasks with outcomes, then
   raise the team's.
5. Tell the team before step 4 reaches them: what Submit is, who signs off,
   and that nothing is counted.
6. Before S2: agree the constitution wording in FR-AGT-CHG-09; confirm the
   production email sender; add Slack's interactivity for the new buttons.
7. Before S3: confirm the production Claude key and set a tasks budget.

## 15. What this must not become

- **Not a monitoring tool.** The agent chases outcomes, not people. No page,
  message or tool counts tasks, replies or lateness per person.
- **Not a nag.** A message a person learns to ignore is worse than none. The
  limits in FR-AGT-FOL-04 are requirements, not defaults to be raised.
- **Not a judge without appeal.** A verdict from Claude is shown with its
  reason, and a person can always overrule it.
- **Not a way round privacy.** The agent sees a task only as its requester
  does. A private task is never read by a model or followed.
- **Not a timesheet.** A task still never carries hours.
