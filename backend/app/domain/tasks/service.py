"""The task service and the 008/009 interface — spec 008 §14, contracts §4;
FR-TASK-DATA-05 to -09, -13, -15, FR-TASK-ROLL-04, FR-TASK-DEL-01 to -06;
plan §9 rule 2, §4 CT-2.

`create_task(actor, payload)` is the one way a task is created: `POST /tasks`
calls it, quick add and the Life OS import call it, and `009`'s Review Queue
calls it, so every task gets the same validation, visibility and audit. Its
shape (`TaskActor`, `TaskCreate`) is fixed in slice S1a and pinned by
`tests/test_task_create_interface.py`; nobody changes it after S1a.

The one `domain/tasks` module that does IO (CT-2): it reads through
`app.services.tasks.store`, decides with the pure modules beside it, writes
through `task_apply` in one call and returns the task as `TaskOut`.

Delegation (phase 2, contracts §2): every write records who set the
assignee (`assigned_by`) and when the assignee took it up (`accepted_at`),
and, when the actor has phase 2 switched on, enqueues the messages of
FR-TASK-DEL-01 and -05 (`services/tasks/notices`); an import sends none.

Recurrence (phase 3, FR-TASK-RRULE-01 to -04): completing or cancelling a
recurring task inserts its next occurrence in the same `task_apply` call
that closes it and sets its `recurrence_spawned`, so reopening and closing
it again creates no other; removing the recurrence ends the series.

Outcomes and sign-off (spec 012 S1, FR-AGT-OUT-01 to -06, FR-AGT-REV-01 to
-08): a task with no workspace may carry an outcome its requester set; when
someone else is doing it, they submit it (`submit_task`) and only the
requester marks it Done or sends it back (`send_back`). The rules are
`domain/tasks/outcomes`; the three messages go whatever the actor's phase
(FR-AGT-MSG-02), each naming the person who acted (FR-AGT-MSG-04). S2: the
requester turns "Agent follows up" on or off (FR-AGT-FOL-10), and the
person a check-in was sent to answers it (`answer_checkin`), kept as a
`checkin` comment by them; the task itself is unchanged (FR-AGT-FOL-03, -11).
S3: a person who may set the outcome asks Claude for a draft
(`request_draft`, queued for `worker-crm-ai`, read back with `read_draft`);
a submission whose requester is at level 5 queues Claude's reading of the
evidence note (FR-AGT-AI-01, -02); a sign-off note cannot be deleted
(FR-AGT-REV-11). This module imports the budget gate only, never the Claude
wrapper (S3-R5). S4: the requester marks a task routine (FR-AGT-AUTO-05),
and the agent approves one as its requester with the actor kind `agent`
(`approve_as_agent`, FR-AGT-AUTO-01, -04).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, Literal
from uuid import UUID, uuid4

from app.api.deps import CurrentUser
from app.domain.tasks import (
    agent,
    ai_rules,
    delegation,
    outcomes,
    recurrence,
    rollout,
    rules,
    visibility,
)
from app.domain.tasks.errors import TaskRefused
from app.schemas.tasks import TaskCreate, TaskLinkIn, TaskPatch
from app.services.crm import notifications
from app.services.crm import records as crm_records
from app.services.crm import store as crm_store
from app.services.tasks import ai_budget, notices, present, store, viewer

logger = logging.getLogger("nldw-task-master")

#: A CRM link's record type, as a person says it.
_NOUNS = {"company": "company", "person": "person", "opportunity": "deal", "campaign": "campaign"}

NEEDS_LINK = "A CRM task needs at least one linked record."
TWO_WORKSPACES = "A task cannot link records of two workspaces."
LINKED_TWICE = "The same record is linked twice."
ONE_PROJECT = "A task can link only one TVA project."
ARCHIVED = "That project is archived."
LABS_ONLY = "Only Nunnari Labs tasks can link a TVA project."
NO_SUBTASKS = "A subtask cannot have subtasks."
NO_SUCH_TASK = "No such task."
NO_SUCH_PROJECT = "No such project."
CATEGORY_CRM_ONLY = "A category is only for CRM tasks."
NOT_A_CATEGORY = "That is not a task category in this workspace."
INACTIVE = "The assignee must be an active account."
NOT_A_MEMBER = "The assignee must be a member of this workspace."
CRM_ONLY_PROJECT = "A CRM-only account cannot be given a project task."
WAITING = "Waiting needs who or what you are waiting on."
NEW_IS_OPEN = "A new task is open or waiting."
COMPLETED_AT = "Only an imported Done task can carry a completed time."
READ_ONLY = "You can read this task but not change it."
VIEWER_STATUS = "Viewers may change only the status of a task assigned to them."
LAST_LINK = crm_records.LAST_LINK
NO_LINK_LEFT = crm_records.NO_LINK_LEFT
NO_SUCH_LINK = "No such link."
NOT_IN_TRASH = "No such task in the Trash."
DELETE_CRM = "Only a workspace admin or the task's creator can delete this task."
DELETE_OWN = "Only the task's creator can delete it."
RESTORE_CRM = "Only a workspace admin can restore this task."
RESTORE_OWN = "Only the task's creator can restore it."
NO_SUCH_COMMENT = "No such comment."
NO_SUCH_DRAFT = "No such draft."
COMMENT_AUTHOR = "Only its author can delete a comment."
#: 012 — the audit labels of the three sign-off steps (data-model §5).
SUBMITTED = "task.submitted"
APPROVED = "task.approved"
SENT_BACK = "task.sent_back"
#: 012 S4 — the agent's approval (FR-AGT-AUTO-04).
AUTO_APPROVED = "task.auto_approved"


@dataclass(frozen=True)
class TaskActor:
    user: CurrentUser  # app.api.deps.CurrentUser (staff or crm_only)
    kind: Literal["user", "system", "import", "agent"] = "user"
    channel: Literal["web", "mcp", "slack"] | None = None
    suggestion_id: UUID | None = None  # set only by 009's Review Queue approval

    def as_rpc(self) -> dict:
        """{"user_id", "kind", "channel"} plus "suggestion_id" when set; no workspace_id."""
        out: dict[str, Any] = {"user_id": self.user.id, "kind": self.kind, "channel": self.channel}
        if self.suggestion_id is not None:
            out["suggestion_id"] = str(self.suggestion_id)
        return out


def _now() -> datetime:
    """The clock; tests fix it."""
    return datetime.now(UTC)


def _workspace_of_links(viewer: visibility.Viewer, links: list[Any]) -> str | None:
    """Contracts §4 steps 1-2: the one workspace of the CRM links, each a live
    record the actor may link as an Admin or Member there (else 404)."""
    found: set[str] = set()
    for link in links:
        record = store.record_workspace(link.record_type, str(link.record_id))
        noun = _NOUNS[link.record_type]
        if record is None or record.get("deleted_at"):
            raise TaskRefused(404, f"No such {noun}.")
        if viewer.memberships.get(record["workspace_id"]) not in ("admin", "member"):
            raise TaskRefused(404, f"No such {noun}.")
        found.add(record["workspace_id"])
    if len(found) > 1:
        raise TaskRefused(422, TWO_WORKSPACES)
    return next(iter(found), None)


def _check_person(
    person_id: str, actor_id: str, *, workspace_id: str | None, has_project: bool, default: int
) -> dict[str, Any]:
    """Contracts §4 step 3 (FR-TASK-DATA-07, FR-TASK-ROLL-04): someone the
    task may go to, or wait on. The actor's own level is not checked here:
    routes and tools check it."""
    found = next(iter(store.get_profiles([person_id])), None)
    if found is None or not found.get("is_active"):
        raise TaskRefused(422, INACTIVE)
    if workspace_id is not None:
        if person_id not in store.member_ids(workspace_id):
            raise TaskRefused(422, NOT_A_MEMBER)
        return found
    if has_project and (found.get("account_type") or "staff") == "crm_only":
        raise TaskRefused(422, CRM_ONLY_PROJECT)
    why = person_id != actor_id and rollout.assignee_refusal(
        found.get("display_name") or "That person", rollout.level_for(found, default)
    )
    if why:
        raise TaskRefused(422, why)
    return found


def _check_parent(me: visibility.Viewer, parent_id: str, task_id: str | None = None) -> None:
    """FR-TASK-DATA-09 — a live parent the person may see (404 otherwise)
    with no parent of its own; a task with subtasks takes no parent."""
    parent = store.get_task(parent_id)
    if parent is None or parent.get("deleted_at"):
        raise TaskRefused(404, NO_SUCH_TASK)
    if visibility.sight(me, present.facts(parent, store.list_links([parent_id]))) == "none":
        raise TaskRefused(404, NO_SUCH_TASK)
    if parent.get("parent_id") or parent_id == task_id:
        raise TaskRefused(422, NO_SUBTASKS)
    if task_id is not None and store.subtask_counts([task_id]).get(task_id):
        raise TaskRefused(422, NO_SUBTASKS)


def _check_category(ws_id: str | None, category_id: str) -> None:
    """A category is only for a CRM task, from its workspace's active list."""
    if ws_id is None:
        raise TaskRefused(422, CATEGORY_CRM_ONLY)
    if not any(
        o["id"] == category_id and o["list_key"] == "task.category" and o["is_active"]
        for o in crm_store.list_options(ws_id)
    ):
        raise TaskRefused(422, NOT_A_CATEGORY)


def _assignable(actor: TaskActor, ws_id: str | None, project_id: str | None) -> set[str]:
    """The people the actor may assign for this task (FR-TASK-DEL-06: Waiting
    on names one of them), as `GET /tasks/people` offers them."""
    from app.services.tasks import people

    try:
        offered = people.people(
            actor, workspace_id=ws_id, project_id=project_id if ws_id is None else None
        )
    except TaskRefused:
        return set()
    return {p["id"] for p in offered}


def _check_waiting_on(
    actor: TaskActor, person_id: str, ws_id: str | None, project_id: str | None
) -> None:
    why = delegation.waiting_on_refusal(person_id, _assignable(actor, ws_id, project_id))
    if why:
        raise TaskRefused(422, why)


def _notices(
    actor: TaskActor,
    me: visibility.Viewer,
    before: dict[str, Any] | None,
    after: dict[str, Any],
    *,
    handed_back: bool = False,
) -> None:
    """FR-TASK-DEL-01, -05 — one job per message this write sends, when the
    actor has phase 2 switched on; an import sends none (FR-TASK-IMP-06), nor
    does the agent, whose approval sends its own (012 FR-AGT-AUTO-01)."""
    if actor.kind in ("import", "agent"):
        return
    notices.after_write(me.tasks_level, actor.user.id, before, after, handed_back=handed_back)


def create_task(actor: TaskActor, payload: TaskCreate) -> dict:
    """Contracts §4 — creates one task and its links in one `task_apply` call,
    audited with the actor's kind and channel, and returns it as `TaskOut`
    presented for the actor. Refuses with `TaskRefused`: 422 for a rule, 404
    for a record, project or parent the actor cannot reach; never 403."""
    return create_task_with(actor, payload, [])


def create_task_with(actor: TaskActor, payload: TaskCreate, also: list[dict[str, Any]]) -> dict:
    """`create_task`, with `also` written in the same `task_apply` call after
    the task and its links (they may name it as "$ref:task"): Make it a task
    records the item's link this way (FR-TASK-INBOX-02)."""
    me = viewer.load(actor.user)
    now = _now()
    today = rules.day_of(now, actor.user.profile.get("timezone"))
    default = store.default_level()

    # 2. Repeated links, before anything is read or written.
    pairs = [(link.record_type, str(link.record_id)) for link in payload.links]
    if len(set(pairs)) != len(pairs):
        raise TaskRefused(422, LINKED_TWICE)
    crm_links = [link for link in payload.links if link.record_type != "tva_project"]
    project_links = [link for link in payload.links if link.record_type == "tva_project"]

    # 1. Workspace, from the CRM links.
    ws_id = _workspace_of_links(me, crm_links)
    if payload.workspace_id is not None:
        if ws_id is None:
            raise TaskRefused(422, NEEDS_LINK)
        if str(payload.workspace_id) != ws_id:
            raise TaskRefused(422, TWO_WORKSPACES)

    # 2. The project link.
    project_id: str | None = None
    if len(project_links) > 1:
        raise TaskRefused(422, ONE_PROJECT)
    if project_links:
        project_id = str(project_links[0].record_id)
        project = next(iter(store.get_projects([project_id])), None)
        if project is None or not visibility.can_see_project(me, project_id):
            raise TaskRefused(404, NO_SUCH_PROJECT)
        if project.get("is_archived"):
            raise TaskRefused(422, ARCHIVED)
        if ws_id is not None:
            workspace = next(iter(store.get_workspaces([ws_id])), None)
            if not (workspace or {}).get("tva_linked"):
                raise TaskRefused(422, LABS_ONLY)

    # 2. The parent.
    parent_id = str(payload.parent_id) if payload.parent_id else None
    if parent_id is not None:
        _check_parent(me, parent_id)

    # 2. The category, CRM tasks only.
    category_id = str(payload.category_id) if payload.category_id else None
    if category_id is not None:
        _check_category(ws_id, category_id)

    # 2. Tags (TP-14).
    try:
        tags = rules.normalise_tags(payload.tags)
    except ValueError as exc:
        raise TaskRefused(422, str(exc)) from None

    # 3. The assignee, by default the actor.
    assignee_id = str(payload.assignee_id) if payload.assignee_id else actor.user.id
    _check_person(
        assignee_id,
        actor.user.id,
        workspace_id=ws_id,
        has_project=project_id is not None,
        default=default,
    )

    # 4. Status, completed at and bucket.
    if payload.status in ("done", "cancelled") and actor.kind != "import":
        raise TaskRefused(422, NEW_IS_OPEN)
    if payload.completed_at is not None and not (
        actor.kind == "import" and payload.status == "done"
    ):
        raise TaskRefused(422, COMPLETED_AT)
    waiting_on_id = str(payload.waiting_on_id) if payload.waiting_on_id else None
    waiting_on_text = payload.waiting_on_text or None
    if waiting_on_id is not None:
        person = _check_person(
            waiting_on_id,
            actor.user.id,
            workspace_id=ws_id,
            has_project=project_id is not None,
            default=default,
        )
        _check_waiting_on(actor, waiting_on_id, ws_id, project_id)
        waiting_on_text = person.get("display_name") or waiting_on_text
    if payload.status == "waiting" and not (waiting_on_text or "").strip():
        raise TaskRefused(422, WAITING)
    bucket = payload.bucket
    if bucket is None and payload.status in rules.OPEN:
        bucket = rules.default_bucket(payload.due_on, today)

    values: dict[str, Any] = {
        "title": payload.title,
        "body": payload.notes,
        "status": payload.status,
        "due_on": payload.due_on.isoformat() if payload.due_on else None,
        "bucket": bucket,
        "priority": payload.priority,
        "assignee_id": assignee_id,
        "tags": tags,
        "parent_id": parent_id,
        "waiting_on_id": waiting_on_id,
        "waiting_on_text": waiting_on_text,
        "category_id": category_id,
        "source": payload.source,
        "source_ref": payload.source_ref,
        "completed_at": (
            (payload.completed_at or now).isoformat() if payload.status == "done" else None
        ),
    }
    # Who set the assignee (FR-TASK-DEL-02); an imported row is nobody's
    # assignment.
    if actor.kind != "import":
        values["assigned_by"] = delegation.assignment(assignee_id, actor.user.id)["assigned_by"]
    if ws_id is not None:
        values["workspace_id"] = ws_id

    # 5. One write: the task, then its links.
    ops: list[dict[str, Any]] = [
        {"op": "insert", "table": "tasks", "ref": "task", "values": values}
    ]
    ops += [
        {
            "op": "insert",
            "table": "task_links",
            "values": {
                "task_id": "$ref:task",
                "workspace_id": ws_id,
                "record_type": link.record_type,
                "record_id": str(link.record_id),
            },
        }
        for link in crm_links
    ]
    if project_id is not None:
        ops.append(
            {
                "op": "insert",
                "table": "task_links",
                "values": {
                    "task_id": "$ref:task",
                    "record_type": "tva_project",
                    "record_id": project_id,
                    "project_id": project_id,
                },
            }
        )
    ops += also
    row = store.apply(actor.as_rpc(), ops)[0]["row"]
    _notices(actor, me, None, row)

    # 6. A CRM task keeps the CRM's flags and its bell notice (as today).
    if ws_id is not None:
        targets = [{"record_type": t, "record_id": i} for t, i in pairs if t != "tva_project"]
        crm_records.reflag(ws_id, "task", [row], links=targets)
        notifications.quietly(
            notifications.assigned(
                SimpleNamespace(user=actor.user, workspace_id=ws_id),
                "task",
                row["id"],
                row["title"],
                assignee_id,
            )
        )

    # 7. The task as the actor sees it.
    return present.present(me, [row], today=today)[0]


# ---------------------------------------------------------------------------
# Changing a task — contracts §1; spec §3.3; FR-TASK-DATA-05, -06, -09, -11,
# -13; TP-02
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Loaded:
    me: visibility.Viewer
    row: dict[str, Any]
    links: list[dict[str, Any]]
    facts: visibility.TaskFacts

    @property
    def crm_links(self) -> list[dict[str, Any]]:
        return [lk for lk in self.links if lk["record_type"] != "tva_project"]


def _load(actor: TaskActor, task_id: str, *, deleted: bool = False) -> _Loaded:
    """The task as the actor may see it: 404 "No such task." for one that
    does not exist, is (or, for a restore, is not) in the Trash, or that the
    actor may not see (FR-TASK-VIS-02)."""
    me = viewer.load(actor.user)
    row = store.get_task(task_id)
    if row is None or bool(row.get("deleted_at")) != deleted:
        raise TaskRefused(404, NOT_IN_TRASH if deleted else NO_SUCH_TASK)
    links = store.list_links([task_id])
    facts = present.facts(row, links)
    if visibility.sight(me, facts) == "none":
        raise TaskRefused(404, NOT_IN_TRASH if deleted else NO_SUCH_TASK)
    return _Loaded(me, row, links, facts)


def _may_change(task: _Loaded, fields: set[str]) -> None:
    """Spec §3.3: full sight changes anything; a Viewer assigned a CRM task
    changes its status only (`007` Q-57); read-only sight changes nothing
    (TP-02)."""
    seen = visibility.sight(task.me, task.facts)
    if seen == "edit":
        return
    if seen == "status_only":
        if fields - {"status"}:
            raise TaskRefused(403, VIEWER_STATUS)
        return
    raise TaskRefused(403, READ_ONLY)


def _today(actor: TaskActor) -> Any:
    return rules.day_of(_now(), actor.user.profile.get("timezone"))


def _after_write(
    actor: TaskActor,
    task: _Loaded,
    row: dict[str, Any],
    *,
    links: list[dict[str, Any]] | None = None,
    assigned: str | None = None,
    spawned: dict[str, Any] | None = None,
) -> dict:
    """A CRM task keeps the CRM's flags and its bell notice (as today), and so
    does the next occurrence a write `spawned`; the task is returned as the
    actor now sees it."""
    ws_id = row.get("workspace_id")
    if ws_id is not None:
        targets = [
            {"record_type": lk["record_type"], "record_id": lk["record_id"]}
            for lk in (task.crm_links if links is None else links)
            if lk["record_type"] != "tva_project"
        ]
        crm_records.reflag(ws_id, "task", [row, *([spawned] if spawned else [])], links=targets)
        if assigned is not None:
            notifications.quietly(
                notifications.assigned(
                    SimpleNamespace(user=actor.user, workspace_id=ws_id),
                    "task",
                    row["id"],
                    row["title"],
                    assigned,
                )
            )
    return present.present(viewer.load(actor.user), [row], today=_today(actor))[0]


def _write(actor: TaskActor, op: dict[str, Any]) -> dict[str, Any]:
    return store.apply(actor.as_rpc(), [op])[0]["row"]


def _next_occurrence(
    actor: TaskActor, task: _Loaded, after: dict[str, Any]
) -> list[dict[str, Any]]:
    """FR-TASK-RRULE-02, -03; TP-18 — the ops that insert the next occurrence
    of a recurring task this write closes (`recurrence.next_occurrence_ops`);
    422 when its rule has no next date."""
    try:
        return recurrence.next_occurrence_ops(task.row, after, task.links, _today(actor))
    except ValueError as exc:
        raise TaskRefused(422, str(exc)) from None


def _accepting_ops(actor: TaskActor, task: _Loaded) -> list[dict[str, Any]]:
    """FR-TASK-DEL-02 — the write that accepts a New task when its assignee
    acts on it some other way (a link, a comment); none otherwise."""
    values = delegation.accepting(task.row, actor.user.id, _now().isoformat())
    if not values:
        return []
    return [{"op": "update", "table": "tasks", "id": task.row["id"], "values": values}]


def _requester(row: dict[str, Any]) -> dict[str, Any] | None:
    """012 FR-AGT-REV-07 — the task's requester when the sign-off would be
    theirs and their account is still active; read only for such a task."""
    if not outcomes.requester_matters(row):
        return None
    found = next(iter(store.get_profiles([row["created_by"]])), None)
    return found if found and found.get("is_active") else None


def _check_done(actor: TaskActor, row: dict[str, Any]) -> None:
    """012 FR-AGT-REV-01 — only its requester marks Done a task that needs
    sign-off, on every path that sets Done."""
    why = outcomes.done_refusal(row, actor.user.id, _requester(row) is not None)
    if why:
        raise TaskRefused(*why)


#: Fields a change may not clear.
_REQUIRED = ("title", "status", "priority", "tags", "assignee_id")


def update_task(actor: TaskActor, task_id: str, patch: TaskPatch) -> dict:
    """Contracts §1 `PATCH /tasks/{id}` — only the fields sent change. Status
    sets or clears `completed_at` (FR-TASK-DATA-03); an open or waiting task
    left with no bucket gets the default (FR-TASK-DATA-08); changing the
    bucket never changes the due date (FR-TASK-LIST-04)."""
    sent = set(patch.model_fields_set) - {"expect_updated_at"}
    task = _load(actor, task_id)
    _may_change(task, sent)
    if "recurrence" in sent:
        why = rollout.refusal(task.me.tasks_level, 3)
        if why:
            raise TaskRefused(403, why)
    data = patch.model_dump(include=sent)
    cleared = [name for name in _REQUIRED if name in data and data[name] is None]
    if cleared:
        raise TaskRefused(422, rules.missing_sentence(cleared))
    row, ws_id = task.row, task.row.get("workspace_id")
    default = store.default_level()
    values: dict[str, Any] = {}
    for name, value in data.items():
        if isinstance(value, UUID):
            value = str(value)
        elif isinstance(value, date):
            value = value.isoformat()
        values["body" if name == "notes" else name] = value
    # 012 FR-AGT-FOL-10, FR-AGT-AUTO-05: `follow: null` and `routine: null`
    # change nothing.
    for name in ("follow", "routine"):
        if name in values and values[name] is None:
            del values[name]

    if "tags" in values:
        try:
            values["tags"] = rules.normalise_tags(values["tags"])
        except ValueError as exc:
            raise TaskRefused(422, str(exc)) from None
    if values.get("recurrence") is not None:
        try:
            values["recurrence"] = recurrence.normalise(values["recurrence"])
        except ValueError as exc:
            raise TaskRefused(422, str(exc)) from None
    # Waiting on is one label (data-model §2): a person picked names it, free
    # text replaces the person, and removing the person removes their name.
    if "waiting_on_id" in values:
        if values["waiting_on_id"] is None:
            values.setdefault("waiting_on_text", None)
        elif values["waiting_on_id"] == row.get("waiting_on_id"):
            values["waiting_on_text"] = row.get("waiting_on_text")
    elif "waiting_on_text" in values:
        values["waiting_on_id"] = None
    # 012 FR-AGT-OUT-01: the outcome and its criteria as this change leaves
    # them; removing the outcome removes its criteria.
    if {"outcome", "criteria"} & set(values):
        try:
            values.update(
                outcomes.merged(row, {k: values[k] for k in ("outcome", "criteria") if k in values})
            )
        except ValueError as exc:
            raise TaskRefused(422, str(exc)) from None
        if not values["criteria"] and not row.get("criteria"):
            del values["criteria"]
    # Only what changes is checked: a field sent as it is stored (a full-form
    # save) is not refused for a rule that has since changed around it.
    values = {k: v for k, v in values.items() if row.get(k) != v}
    if {"outcome", "criteria"} & set(values):
        # 012 FR-AGT-OUT-02, -03: the requester only, with outcomes switched on.
        why = outcomes.change_refusal(
            row,
            actor.user.id,
            task.me.tasks_level,
            removing="outcome" in values and values["outcome"] is None,
        )
        if why:
            raise TaskRefused(*why)
    if "follow" in values:
        # 012 FR-AGT-FOL-10: the requester only, at any level.
        why = outcomes.follow_refusal(row, actor.user.id)
        if why:
            raise TaskRefused(*why)
    if "routine" in values:
        # 012 FR-AGT-AUTO-05: the requester only; turning it on needs level 5,
        # the agent's approvals and an outcome as this change leaves it.
        why = outcomes.routine_refusal(
            row,
            actor.user.id,
            task.me.tasks_level,
            store.switches(),
            turning_on=values["routine"] is True,
            outcome_after=values["outcome"] if "outcome" in values else row.get("outcome"),
        )
        if why:
            raise TaskRefused(*why)
    if "outcome" in values and values["outcome"] is None and row.get("routine"):
        # Removing the outcome turns "Routine" off.
        values["routine"] = False
    if "assignee_id" in values and row.get("submitted_at"):
        # 012 FR-AGT-REV-06.
        raise TaskRefused(422, outcomes.WAITING_SIGN_OFF)
    if values.get("status") == "done":
        _check_done(actor, row)
    if "assignee_id" in values:
        _check_person(
            values["assignee_id"],
            actor.user.id,
            workspace_id=ws_id,
            has_project=task.facts.project_id is not None,
            default=default,
        )
    if values.get("parent_id"):
        _check_parent(task.me, values["parent_id"], task_id)
    if values.get("category_id"):
        _check_category(ws_id, values["category_id"])
    if values.get("waiting_on_id"):
        person = _check_person(
            values["waiting_on_id"],
            actor.user.id,
            workspace_id=ws_id,
            has_project=task.facts.project_id is not None,
            default=default,
        )
        _check_waiting_on(actor, values["waiting_on_id"], ws_id, task.facts.project_id)
        values["waiting_on_text"] = person.get("display_name") or values.get("waiting_on_text")
    if "status" in values:
        values.update(rules.status_values(values["status"], row["status"], _now()))
    after = {**row, **values}
    if after.get("status") == "waiting" and not (after.get("waiting_on_text") or "").strip():
        raise TaskRefused(422, WAITING)
    if after.get("status") in rules.OPEN and not after.get("bucket"):
        values["bucket"] = rules.default_bucket(after.get("due_on"), _today(actor))
    # FR-TASK-RRULE-01: a recurring task has a due date the rule has a next
    # date after; the first occurrence names the series.
    if "recurrence" in values or "due_on" in values:
        try:
            recurrence.check(after.get("recurrence"), after.get("due_on"))
        except ValueError as exc:
            raise TaskRefused(422, str(exc)) from None
    if values.get("recurrence") and not row.get("series_id"):
        values["series_id"] = task_id

    changes = {k: v for k, v in values.items() if row.get(k) != v}
    # 012 FR-AGT-REV-06: a submitted task whose status or Waiting on changes
    # is submitted no longer.
    changes.update(outcomes.withdrawn(row, changes))
    if not changes:
        return present.present(task.me, [row], today=_today(actor))[0]
    # FR-TASK-DEL-02: a new assignee has not accepted yet; any other change
    # by the assignee accepts.
    if "assignee_id" in changes:
        changes.update(delegation.assignment(changes["assignee_id"], actor.user.id))
    else:
        changes.update(delegation.accepting(row, actor.user.id, _now().isoformat()))
    following = _next_occurrence(actor, task, {**row, **changes})
    if following:
        changes["recurrence_spawned"] = True
    op: dict[str, Any] = {"op": "update", "table": "tasks", "id": task_id, "values": changes}
    if patch.expect_updated_at is not None:
        op["expect_updated_at"] = patch.expect_updated_at.isoformat()
    # 012 FR-AGT-REV-04: Done by the requester of a task someone else did is
    # the sign-off.
    approved = changes.get("status") == "done" and outcomes.is_approval(
        {**row, **changes}, actor.user.id
    )
    if approved:
        op["action"] = APPROVED
    result = store._apply_closing(actor.as_rpc(), [op], following, moves_due="due_on" in changes)
    written = result[0]["row"]
    _notices(actor, task.me, row, written)
    if approved:
        _tell(written, "approved", written["assignee_id"], actor.user.id)
    assigned = changes.get("assignee_id")
    spawned = result[1]["row"] if following else None
    return _after_write(actor, task, written, assigned=assigned, spawned=spawned)


def complete_task(actor: TaskActor, task_id: str) -> dict:
    """Contracts §1 `POST /tasks/{id}/complete` — Done, with `completed_at`
    (FR-TASK-LIST-05). A parent's subtasks stay as they are (FR-TASK-DATA-09)."""
    task = _load(actor, task_id)
    _may_change(task, {"status"})
    if task.row["status"] == "done":
        return present.present(task.me, [task.row], today=_today(actor))[0]
    _check_done(actor, task.row)
    values = rules.status_values("done", task.row["status"], _now())
    values.update(delegation.accepting(task.row, actor.user.id, _now().isoformat()))
    values.update(outcomes.withdrawn(task.row, values))
    following = _next_occurrence(actor, task, {**task.row, **values})
    if following:
        values["recurrence_spawned"] = True
    op: dict[str, Any] = {"op": "update", "table": "tasks", "id": task_id, "values": values}
    # 012 FR-AGT-REV-04: the requester's Done is the sign-off.
    approved = outcomes.is_approval(task.row, actor.user.id)
    if approved:
        op["action"] = APPROVED
    result = store._apply_closing(actor.as_rpc(), [op], following)
    written = result[0]["row"]
    _notices(actor, task.me, task.row, written)
    if approved:
        _tell(written, "approved", written["assignee_id"], actor.user.id)
    return _after_write(actor, task, written, spawned=result[1]["row"] if following else None)


def approve_as_agent(actor: TaskActor, task_id: str, *, expect_updated_at: str) -> dict:
    """012 FR-AGT-AUTO-01, -04 — the agent's approval: `complete_task`'s
    write, by the requester as the actor kind `agent`, only if the task is
    as it was read (`expect_updated_at`), audited `task.auto_approved`; the
    assignee is told it was the task agent. 080 lets this write change only
    what an approval changes, and insert a recurring task's next occurrence
    and its links."""
    assert actor.kind == "agent"
    task = _load(actor, task_id)
    _may_change(task, {"status"})
    values = rules.status_values("done", task.row["status"], _now())
    values.update(delegation.accepting(task.row, actor.user.id, _now().isoformat()))
    values.update(outcomes.withdrawn(task.row, values))
    following = _next_occurrence(actor, task, {**task.row, **values})
    if following:
        values["recurrence_spawned"] = True
    op: dict[str, Any] = {
        "op": "update",
        "table": "tasks",
        "id": task_id,
        "values": values,
        "action": AUTO_APPROVED,
        "expect_updated_at": expect_updated_at,
    }
    result = store._apply_closing(actor.as_rpc(), [op], following)
    written = result[0]["row"]
    _tell(written, "approved", written["assignee_id"], agent.AGENT)
    return _after_write(actor, task, written, spawned=result[1]["row"] if following else None)


def reopen_task(actor: TaskActor, task_id: str) -> dict:
    """Contracts §1 `POST /tasks/{id}/reopen` — back to Open, `completed_at`
    cleared, a bucket by FR-TASK-DATA-08 when it has none."""
    task = _load(actor, task_id)
    _may_change(task, {"status"})
    if task.row["status"] in rules.OPEN:
        return present.present(task.me, [task.row], today=_today(actor))[0]
    values = rules.status_values("open", task.row["status"], _now())
    if not task.row.get("bucket"):
        values["bucket"] = rules.default_bucket(task.row.get("due_on"), _today(actor))
    values.update(delegation.accepting(task.row, actor.user.id, _now().isoformat()))
    written = _write(actor, {"op": "update", "table": "tasks", "id": task_id, "values": values})
    return _after_write(actor, task, written)


def add_link(actor: TaskActor, task_id: str, link: TaskLinkIn) -> dict:
    """Contracts §1 `POST /tasks/{id}/links`. A CRM record needs the actor to
    be an Admin or Member of its workspace (404 otherwise, FR-TASK-DATA-13);
    the first CRM link sets the task's workspace in the same write
    (FR-TASK-DATA-15). A project: one at most, one the actor can see, not
    archived, and only on a Labs task (FR-TASK-DATA-06)."""
    task = _load(actor, task_id)
    _may_change(task, {"links"})
    pair = (link.record_type, str(link.record_id))
    ws_id = task.row.get("workspace_id")
    ops: list[dict[str, Any]] = []

    if link.record_type == "tva_project":
        # The project first, then the task's own: a caller who may not see
        # the task's project learns nothing of it (FR-TASK-VIS-07).
        project = next(iter(store.get_projects([pair[1]])), None)
        if project is None or not visibility.can_see_project(task.me, pair[1]):
            raise TaskRefused(404, NO_SUCH_PROJECT)
        if task.facts.project_id is not None:
            if visibility.project_field(task.me, task.facts) == "absent":
                raise TaskRefused(404, NO_SUCH_PROJECT)
            if task.facts.project_id == pair[1]:
                raise TaskRefused(422, LINKED_TWICE)
            raise TaskRefused(422, ONE_PROJECT)
        if project.get("is_archived"):
            raise TaskRefused(422, ARCHIVED)
        if ws_id is not None:
            workspace = next(iter(store.get_workspaces([ws_id])), None)
            if not (workspace or {}).get("tva_linked"):
                raise TaskRefused(422, LABS_ONLY)
        else:
            assignee = next(iter(store.get_profiles([task.row["assignee_id"]])), None) or {}
            if (assignee.get("account_type") or "staff") == "crm_only":
                raise TaskRefused(422, CRM_ONLY_PROJECT)
        values = {"task_id": task_id, "record_type": "tva_project", "record_id": pair[1]}
        ops.append(
            {"op": "insert", "table": "task_links", "values": {**values, "project_id": pair[1]}}
        )
    else:
        if any((lk["record_type"], lk["record_id"]) == pair for lk in task.links):
            raise TaskRefused(422, LINKED_TWICE)
        found = _workspace_of_links(task.me, [link])
        if ws_id is not None and found != ws_id:
            raise TaskRefused(422, TWO_WORKSPACES)
        if ws_id is None:
            if task.row.get("outcome"):
                # 012 FR-AGT-OUT-03: a CRM task carries no outcome.
                raise TaskRefused(422, outcomes.UNLINK_FIRST)
            if task.facts.project_id is not None:
                workspace = next(iter(store.get_workspaces([found])), None)
                if not (workspace or {}).get("tva_linked"):
                    raise TaskRefused(422, LABS_ONLY)
            if task.row["assignee_id"] not in store.member_ids(found):
                raise TaskRefused(422, NOT_A_MEMBER)
            ops.append(
                {"op": "update", "table": "tasks", "id": task_id, "values": {"workspace_id": found}}
            )
        ops.append(
            {
                "op": "insert",
                "table": "task_links",
                "values": {
                    "task_id": task_id,
                    "workspace_id": found,
                    "record_type": pair[0],
                    "record_id": pair[1],
                },
            }
        )
    store.apply(actor.as_rpc(), [*_accepting_ops(actor, task), *ops])
    written = store.get_task(task_id) or task.row
    return _after_write(
        actor, task, written, links=[*task.links, {"record_type": pair[0], "record_id": pair[1]}]
    )


def remove_link(actor: TaskActor, task_id: str, link_id: str) -> dict:
    """Contracts §1 `DELETE /tasks/{id}/links/{link_id}`. A CRM task never
    loses its last CRM link (FR-TASK-DATA-05). A project link is named by
    the project's id too, the only one `TaskOut` gives; one the caller may
    not see is no link (FR-TASK-VIS-07)."""
    task = _load(actor, task_id)
    _may_change(task, {"links"})
    link = next(
        (
            lk
            for lk in task.links
            if lk["id"] == link_id
            or (lk["record_type"] == "tva_project" and lk["record_id"] == link_id)
        ),
        None,
    )
    if link is not None and (
        link["record_type"] == "tva_project"
        and visibility.project_field(task.me, task.facts) == "absent"
    ):
        link = None
    if link is None:
        raise TaskRefused(404, NO_SUCH_LINK)
    if link["record_type"] != "tva_project" and len(task.crm_links) <= 1:
        raise TaskRefused(422, LAST_LINK)
    store.apply(
        actor.as_rpc(),
        [
            *_accepting_ops(actor, task),
            {"op": "delete", "table": "task_links", "id": link["id"]},
        ],
    )
    written = store.get_task(task_id) or task.row
    return _after_write(actor, task, written)


def delete_task(actor: TaskActor, task_id: str) -> dict:
    """Contracts §1 `DELETE /tasks/{id}` — soft. A CRM task follows `007`'s
    rules and goes to the workspace Trash; any other task is deleted by its
    creator only and kept 90 days (FR-TASK-DATA-11)."""
    task = _load(actor, task_id)
    if not visibility.may_delete(task.me, task.facts):
        raise TaskRefused(403, DELETE_CRM if task.facts.workspace_id else DELETE_OWN)
    written = _write(
        actor,
        {"op": "soft_delete", "table": "tasks", "id": task_id, "deleted_group": str(uuid4())},
    )
    if written.get("workspace_id") is not None:
        crm_records.reflag(
            written["workspace_id"],
            "task",
            [written],
            links=[
                {"record_type": lk["record_type"], "record_id": lk["record_id"]}
                for lk in task.crm_links
            ],
        )
    return {"deleted": True}


def restore_task(actor: TaskActor, task_id: str) -> dict:
    """Contracts §1 `POST /tasks/{id}/restore` — a task with no workspace by
    its creator only, never its assignee; a CRM task by a workspace Admin
    (`007` FR-CRM-DEL-01), and only while it has a CRM link left
    (FR-TASK-DATA-05)."""
    task = _load(actor, task_id, deleted=True)
    if not visibility.may_restore(task.me, task.facts):
        raise TaskRefused(403, RESTORE_CRM if task.facts.workspace_id else RESTORE_OWN)
    if task.facts.workspace_id is not None and not task.crm_links:
        raise TaskRefused(422, NO_LINK_LEFT)
    written = _write(actor, {"op": "restore", "table": "tasks", "id": task_id})
    return _after_write(actor, task, written)


# ---------------------------------------------------------------------------
# Delegation — contracts §2; FR-TASK-DEL-02 to -05
# ---------------------------------------------------------------------------


def accept_task(actor: TaskActor, task_id: str) -> dict:
    """Contracts §2 `POST /tasks/{id}/accept` — the assignee takes up a task
    someone else gave them; it is New no longer (FR-TASK-DEL-02)."""
    task = _load(actor, task_id)
    if task.row.get("assignee_id") != actor.user.id:
        raise TaskRefused(403, delegation.NOT_ASSIGNEE)
    values = delegation.accepting(task.row, actor.user.id, _now().isoformat())
    if not values:
        return present.present(task.me, [task.row], today=_today(actor))[0]
    written = _write(actor, {"op": "update", "table": "tasks", "id": task_id, "values": values})
    return present.present(task.me, [written], today=_today(actor))[0]


def hand_back(actor: TaskActor, task_id: str, note: str) -> dict:
    """Contracts §2 `POST /tasks/{id}/hand-back` — the assignee gives the task
    back: the creator is its assignee again, set by the person handing back,
    the note is kept as a `hand_back` comment, and the creator is told
    (FR-TASK-DEL-03, -05). 403 unless the caller is the current assignee and
    not the creator."""
    task = _load(actor, task_id)
    _may_change(task, {"assignee_id"})
    try:
        values = delegation.hand_back_plan(task.row, actor.user.id)
    except ValueError as exc:
        raise TaskRefused(403, str(exc)) from None
    if task.row.get("submitted_at"):
        # 012 FR-AGT-REV-06.
        raise TaskRefused(422, outcomes.WAITING_SIGN_OFF)
    _check_person(
        values["assignee_id"],
        actor.user.id,
        workspace_id=task.row.get("workspace_id"),
        has_project=task.facts.project_id is not None,
        default=store.default_level(),
    )
    # The note first: once the task is the creator's again, the person
    # handing it back may no longer write to it (049's re-check).
    written = store.apply(
        actor.as_rpc(),
        [
            {
                "op": "insert",
                "table": "task_comments",
                "values": {
                    "task_id": task_id,
                    "workspace_id": task.row.get("workspace_id"),
                    "author_id": actor.user.id,
                    "body": note,
                    "kind": "hand_back",
                },
            },
            {"op": "update", "table": "tasks", "id": task_id, "values": values},
        ],
    )[1]["row"]
    _notices(actor, task.me, task.row, written, handed_back=True)
    return _after_write(actor, task, written)


# ---------------------------------------------------------------------------
# Sign-off — spec 012 contracts §3; FR-AGT-REV-02 to -05, FR-AGT-MSG-01, -02
# ---------------------------------------------------------------------------


def _tell(written: dict[str, Any], event: str, recipient_id: str | None, by: str) -> None:
    """FR-AGT-MSG-01, -02, -04 — one sign-off message, whatever the actor's
    phase (the task carries an outcome only because its requester switched
    that on), naming `by`, the person who acted."""
    if recipient_id:
        notices.enqueue(written["id"], event, recipient_id, str(written["updated_at"]), by=by)


def _note_op(actor: TaskActor, task: _Loaded, note: str, kind: str) -> dict[str, Any]:
    return {
        "op": "insert",
        "table": "task_comments",
        "values": {
            "task_id": task.row["id"],
            "workspace_id": task.row.get("workspace_id"),
            "author_id": actor.user.id,
            "body": note,
            "kind": kind,
        },
    }


def submit_task(actor: TaskActor, task_id: str, note: str) -> dict:
    """012 contracts §3 `POST /tasks/{id}/submit` — the assignee of a task
    that needs sign-off says what was done: the note is kept as an
    `evidence` comment, the task waits on its requester, and the requester
    is told (FR-AGT-REV-02, -03)."""
    task = _load(actor, task_id)
    requester = _requester(task.row)
    why = outcomes.submit_refusal(task.row, actor.user.id, requester is not None)
    if why:
        raise TaskRefused(*why)
    now = _now()
    values = {
        **rules.status_values("waiting", task.row["status"], now),
        "waiting_on_id": task.row["created_by"],
        "waiting_on_text": (requester or {}).get("display_name") or "the person who asked",
        "submitted_at": now.isoformat(),
        **delegation.accepting(task.row, actor.user.id, now.isoformat()),
    }
    result = store.apply(
        actor.as_rpc(),
        [
            _note_op(actor, task, note, "evidence"),
            {
                "op": "update",
                "table": "tasks",
                "id": task_id,
                "values": values,
                "action": SUBMITTED,
            },
        ],
    )
    evidence, written = result[0]["row"], result[1]["row"]
    _tell(written, "submitted", written["created_by"], actor.user.id)
    _queue_reading(written, evidence["id"], requester)
    return _after_write(actor, task, written)


def _queue_reading(
    written: dict[str, Any], evidence_id: str, requester: dict[str, Any] | None
) -> None:
    """012 FR-AGT-AI-02 — Claude reads a submission's evidence when it is on
    and the requester is active at level 5 (FR-AGT-ROLL-02); once per
    submission."""
    if requester is None or not store.switches().ai:
        return
    if rollout.level_for(requester, store.default_level()) < outcomes.LEVEL:
        return
    try:
        claimed = store.claim_verdict(
            written["id"], written["submitted_at"], evidence_id, str(written["updated_at"])
        )
    except Exception as exc:
        logger.warning(
            '{"event": "task_ai_verdict_not_queued", "task_id": "%s", "error": "%s", '
            '"impact": "the submission stands; Claude does not read it"}',
            written["id"],
            type(exc).__name__,
        )
        return
    if claimed is not None:
        from app.services.dispatch import fire_and_forget
        from app.tasks import task_ai

        fire_and_forget(task_ai.task_verdict, claimed["id"], label="tasks:verdict")


def send_back(actor: TaskActor, task_id: str, note: str) -> dict:
    """012 contracts §3 `POST /tasks/{id}/send-back` — the requester returns
    a submitted task: the note is kept as a `sent_back` comment, the task is
    Open again with nothing submitted, and the assignee is told
    (FR-AGT-REV-05)."""
    task = _load(actor, task_id)
    why = outcomes.send_back_refusal(task.row, actor.user.id)
    if why:
        raise TaskRefused(*why)
    values = {
        **rules.status_values("open", task.row["status"], _now()),
        "waiting_on_id": None,
        "waiting_on_text": None,
        "submitted_at": None,
    }
    written = store.apply(
        actor.as_rpc(),
        [
            _note_op(actor, task, note, "sent_back"),
            {
                "op": "update",
                "table": "tasks",
                "id": task_id,
                "values": values,
                "action": SENT_BACK,
            },
        ],
    )[1]["row"]
    _tell(written, "sent_back", written["assignee_id"], actor.user.id)
    return _after_write(actor, task, written)


def answer_checkin(
    actor: TaskActor,
    task_id: str,
    answer: str,
    note: str | None,
    due_on: date | None,
    *,
    followup_id: str | None = None,
) -> dict:
    """012 contracts §7.4, §7.5 — the person a check-in was sent to answers
    it, once: the answer is kept as a `checkin` comment by them and the task
    is unchanged (FR-AGT-FOL-03, -11). On the web the reader's own open
    check-in is answered; from Slack, the one pressed (`followup_id`)."""
    task = _load(actor, task_id)
    if followup_id is not None:
        followup = store.get_followup(followup_id)
        if followup is None or followup["task_id"] != task_id:
            raise TaskRefused(404, NO_SUCH_TASK)
    else:
        followup = store.open_followup(task_id, actor.user.id)
        if followup is None:
            raise TaskRefused(422, agent.NO_CHECKIN)
    why = agent.answer_refusal(
        followup, task.row, actor.user.id, answer, note, due_on, _today(actor)
    )
    if why:
        raise TaskRefused(*why)
    if not store.answer_followup(
        followup["id"],
        actor.user.id,
        answer,
        note,
        due_on.isoformat() if due_on is not None else None,
    ):
        raise TaskRefused(422, agent.ANSWERED)
    try:
        written = store.apply(
            actor.as_rpc(),
            [_note_op(actor, task, agent.answer_text(answer, note, due_on), "checkin")],
        )[0]["row"]
    except Exception:
        store.unanswer_followup(followup["id"])
        raise
    store.set_followup_comment(followup["id"], written["id"])
    logger.info(
        '{"event": "task_checkin_answered", "followup_id": "%s", "task_id": "%s", '
        '"answer": "%s", "channel": "%s"}',
        followup["id"],
        task_id,
        answer,
        actor.channel,
    )
    return present.present(task.me, [task.row], today=_today(actor))[0]


def checkin_for(me: visibility.Viewer, row: dict[str, Any]) -> dict[str, Any] | None:
    """012 contracts §7.3 — the reader's open check-in on the task, while it
    is open and they are still its assignee; None otherwise."""
    if row.get("status") not in rules.OPEN or row.get("assignee_id") != me.id:
        return None
    followup = store.open_followup(row["id"], me.id)
    if followup is None:
        return None
    return {
        "id": followup["id"],
        "asked_at": followup["asked_at"],
        "rule": followup["rule"],
        "why": agent.RULE_LABEL[followup["rule"]],
    }


def request_draft(actor: TaskActor, task_id: str) -> dict[str, Any]:
    """012 contracts §8.3 `POST /tasks/{id}/draft-outcome` — queues Claude's
    draft of an outcome and criteria for someone who may set them; while one
    of this task for them is queued, that one is named and nothing more is
    queued (FR-AGT-AI-01, -05, -06)."""
    task = _load(actor, task_id)
    why = ai_rules.draft_refusal(task.row, actor.user.id, task.me.tasks_level, store.switches())
    if why:
        raise TaskRefused(*why)
    try:
        ai_budget.gate()
    except ai_budget.Skipped as exc:
        raise TaskRefused(422, exc.sentence) from None
    draft, new = store.create_draft(task_id, actor.user.id)
    if new:
        from app.services.dispatch import fire_and_forget
        from app.tasks import task_ai

        fire_and_forget(task_ai.task_draft, draft["id"], label="tasks:draft")
    return {"draft_id": draft["id"], "status": "queued"}


def read_draft(actor: TaskActor, task_id: str, draft_id: str) -> dict[str, Any]:
    """012 contracts §8.4 — the caller's own draft of this task."""
    _load(actor, task_id)
    draft = store.get_draft(draft_id)
    if draft is None or draft["task_id"] != task_id or draft["requested_by"] != actor.user.id:
        raise TaskRefused(404, NO_SUCH_DRAFT)
    return {
        "status": draft["status"],
        "outcome": draft.get("outcome"),
        "criteria": list(draft.get("criteria") or []),
        "error": draft.get("error_public"),
    }


def verdict_for(me: visibility.Viewer, row: dict[str, Any]) -> dict[str, Any] | None:
    """012 contracts §8.2 — Claude's reading of the task's current
    submission, for a reader who already may see the task; None when it is
    not submitted, has no reading, or Claude is off (FR-AGT-AI-06)."""
    if not row.get("submitted_at") or not store.switches().ai:
        return None
    found = store.get_verdict(row["id"], row["submitted_at"])
    return ai_rules.present_verdict(found, row) if found else None


def sign_off_notes(me: visibility.Viewer, row: dict[str, Any]) -> list[dict[str, Any]]:
    """012 FR-AGT-REV-10 — the submit and send-back notes of a task with an
    outcome, oldest first, for a reader who already may see the task."""
    if not row.get("outcome"):
        return []
    found = [c for c in store.list_comments(row["id"]) if c["kind"] in outcomes.NOTE_KINDS]
    return _comment_out(me, found)


def _comment_out(me: visibility.Viewer, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    names = {
        p["id"]: p["display_name"]
        for p in store.get_profiles(sorted({r["author_id"] for r in rows}))
    }
    return [
        {
            "id": r["id"],
            "author": {"id": r["author_id"], "name": names.get(r["author_id"])},
            "body": r["body"],
            "kind": r["kind"],
            "created_at": r["created_at"],
            "may_delete": r["author_id"] == me.id and r["kind"] not in outcomes.NOTE_KINDS,
        }
        for r in rows
    ]


def comments(actor: TaskActor, task_id: str) -> list[dict[str, Any]]:
    """Contracts §2 `GET /tasks/{id}/comments` — to whoever may see the task
    (FR-TASK-DEL-04), oldest first."""
    task = _load(actor, task_id)
    return _comment_out(task.me, store.list_comments(task_id))


def add_comment(actor: TaskActor, task_id: str, body: str) -> dict[str, Any]:
    """Contracts §2 `POST /tasks/{id}/comments` — by anyone who may change
    the task, or the Viewer it is assigned to; never edited afterwards. A
    comment by the assignee accepts a New task (FR-TASK-DEL-02, -04)."""
    task = _load(actor, task_id)
    if visibility.sight(task.me, task.facts) not in ("edit", "status_only"):
        raise TaskRefused(403, READ_ONLY)
    result = store.apply(
        actor.as_rpc(),
        [
            {
                "op": "insert",
                "table": "task_comments",
                "values": {
                    "task_id": task_id,
                    "workspace_id": task.row.get("workspace_id"),
                    "author_id": actor.user.id,
                    "body": body,
                    "kind": "comment",
                },
            },
            *_accepting_ops(actor, task),
        ],
    )
    return _comment_out(task.me, [result[0]["row"]])[0]


def delete_comment(actor: TaskActor, task_id: str, comment_id: str) -> dict:
    """Contracts §2 `DELETE /tasks/{id}/comments/{comment_id}` — by its
    author only (FR-TASK-DEL-04), and never a sign-off note (012
    FR-AGT-REV-11)."""
    _load(actor, task_id)
    comment = store.get_comment(comment_id)
    if comment is None or comment["task_id"] != task_id or comment.get("deleted_at"):
        raise TaskRefused(404, NO_SUCH_COMMENT)
    if comment["kind"] in outcomes.NOTE_KINDS:
        raise TaskRefused(422, ai_rules.NOTE_KEPT)
    if comment["author_id"] != actor.user.id:
        raise TaskRefused(403, COMMENT_AUTHOR)
    _write(actor, {"op": "soft_delete", "table": "task_comments", "id": comment_id})
    return {"deleted": True}
