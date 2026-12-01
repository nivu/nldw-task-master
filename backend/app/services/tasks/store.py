"""Task data access — spec 008 plan §5.2, §5.3; data-model §5.2, §5.3.

Thin named functions over the same service-role client as
`services/supabase.py` (read from that module at call time, so whatever
points it at a database points this store there too), so every query here
bypasses RLS. The CRM store's
invariant is that every read takes a workspace first; this one's is the
opposite: its reads cross workspaces and people, and none of them reaches a
route without passing `domain/tasks/visibility` (FR-TASK-VIS-01).

Writes go only through `apply()` (`task_apply`, 049) and `purge_expired()`
(`task_purge_expired`), which set the actor in the same transaction so the
audit trigger records every change (FR-TASK-DATA-10). `rpc()` maps the
database's refusals exactly as the CRM's does.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from postgrest.exceptions import APIError

from app.domain.tasks import ai_rules, outcomes
from app.services import settings_store
from app.services import supabase as db
from app.services.crm import CrmRefused
from app.services.crm.store import _literal, refusal_for

logger = logging.getLogger("nldw-task-master")

#: A CRM link's record type → its table.
RECORD_TABLES = {
    "company": "crm_companies",
    "person": "crm_people",
    "opportunity": "crm_opportunities",
    "campaign": "crm_campaigns",
}
_PROFILE_COLUMNS = "id, email, display_name, role, is_active, account_type, tasks_level, timezone"
_ID_BATCH = 100
#: A Life OS key is 71 characters, quoted and percent-encoded in the URL: 100
#: of them pass the gateway's 8 KB request line (414), 40 stay well inside it.
_KEY_BATCH = 40
_PAGE = 1000
#: The audit's names of a task's rows, before and after the rename (FR-TASK-CHG-07).
_TASK_TABLES = ("tasks", "crm_tasks")
_LINK_TABLES = ("task_links", "crm_task_links")
#: Plan §12.3 — what the hourly job reads of a followed task.
_FOLLOWED_COLUMNS = (
    "id, title, outcome, criteria, due_on, status, created_by, assignee_id, "
    "updated_at, submitted_at, follow, routine, workspace_id"
)
#: A check-in with whether its message was sent (078 `task_followups.send_id`).
_FOLLOWUP_COLUMNS = "*, send:task_agent_sends!task_followups_send_id_fkey(sent_at)"


#: 053 (data-model §2.8): a second next occurrence of one due date, in a race.
SERIES_TAKEN = "This recurring task already has its next occurrence."
#: 053: an edit or restore onto the due date of another live occurrence.
SERIES_DATE_TAKEN = "Another occurrence of this recurring task is already due on that date."


def _refusal(code: str | None, message: str | None) -> CrmRefused | None:
    """The refusal a database error stands for, as the CRM maps it, with
    053's `tasks_series_due` as 409 (FR-TASK-RRULE-03); None for a fault."""
    if code == "23505" and "tasks_series_due" in (message or ""):
        return CrmRefused(409, SERIES_DATE_TAKEN)
    return refusal_for(code, message)


def _apply_closing(
    actor: dict[str, Any],
    ops: list[dict[str, Any]],
    following: list[dict[str, Any]],
    *,
    moves_due: bool = False,
) -> list[dict[str, Any]]:
    """`apply()` for a write that may close a recurring task and insert its
    next occurrence (`following`, FR-TASK-RRULE-02). A `tasks_series_due`
    clash the closing write's own due date did not cause is a next
    occurrence made meanwhile (FR-TASK-RRULE-03)."""
    try:
        return apply(actor, [*ops, *following])
    except CrmRefused as exc:
        if following and not moves_due and exc.detail == SERIES_DATE_TAKEN:
            raise CrmRefused(409, SERIES_TAKEN) from None
        raise


def rpc(fn: str, params: dict[str, Any]) -> Any:
    """Call a task database function, mapping its refusals (`_refusal`)."""
    try:
        return db.supabase.rpc(fn, params).execute().data
    except APIError as exc:
        refused = _refusal(exc.code, exc.message)
        if refused is not None:
            raise refused from None
        logger.error('{"event": "task_rpc_failed", "fn": "%s", "code": "%s"}', fn, exc.code)
        raise


def apply(actor: dict[str, Any], ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Data-model §5.2 — every task write, in one transaction. Returns one
    `{ref, id, row}` per op, in order."""
    return rpc("task_apply", {"p_actor": actor, "p_ops": ops}) or []


def purge_expired(actor: dict[str, Any], before: str) -> int:
    """Data-model §5.3 — purges tasks with no workspace deleted before
    `before`; returns how many."""
    return int(rpc("task_purge_expired", {"p_actor": actor, "p_before": before}) or 0)


def _in_batches(
    query_for, column: str, values: list[str], batch: int = _ID_BATCH
) -> list[dict[str, Any]]:
    wanted = sorted(set(values))
    rows: list[dict[str, Any]] = []
    for i in range(0, len(wanted), batch):
        rows += query_for().in_(column, wanted[i : i + batch]).execute().data or []
    return rows


# ---------------------------------------------------------------------------
# Tasks and their links
# ---------------------------------------------------------------------------


def get_task(task_id: str) -> dict[str, Any] | None:
    """One task, in the Trash or not; the caller decides."""
    rows = db.supabase.table("tasks").select("*").eq("id", task_id).execute().data
    return rows[0] if rows else None


def get_tasks(task_ids: list[str]) -> list[dict[str, Any]]:
    """These tasks, in the Trash or not."""
    if not task_ids:
        return []
    return _in_batches(lambda: db.supabase.table("tasks").select("*"), "id", task_ids)


def list_links(task_ids: list[str]) -> list[dict[str, Any]]:
    """Every link of these tasks, CRM and project alike, oldest first."""
    if not task_ids:
        return []
    rows = _in_batches(lambda: db.supabase.table("task_links").select("*"), "task_id", task_ids)
    return sorted(rows, key=lambda r: (r["created_at"], r["id"]))


def subtask_counts(task_ids: list[str]) -> dict[str, int]:
    """How many live subtasks each of these tasks has."""
    if not task_ids:
        return {}
    rows = _in_batches(
        lambda: db.supabase.table("tasks").select("parent_id").is_("deleted_at", "null"),
        "parent_id",
        task_ids,
    )
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["parent_id"]] = counts.get(row["parent_id"], 0) + 1
    return counts


def _array_literal(value: str) -> str:
    """One text as a Postgres array literal, quoted, so a comma, brace or
    quote in it stays part of the value."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'{{"{escaped}"}}'


def assigned_tasks(
    user_id: str,
    statuses: tuple[str, ...],
    *,
    tag: str | None = None,
    priority: str | None = None,
    ids: list[str] | None = None,
    q: str | None = None,
    before: tuple[str, str] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Contracts §1 `GET /tasks` — the live tasks assigned to the person with
    one of `statuses`, narrowed by a tag, a priority, a set of ids (a link
    filter, read `_ID_BATCH` ids per request) and text in the title or notes,
    matched literally. With `limit`, one page, most recently changed first
    (then by id), after the `(updated_at, id)` cursor `before`; without, every
    row, page by page."""
    if ids is not None and not ids:
        return []
    wanted = sorted(set(ids)) if ids is not None else None
    chunks = (
        [wanted[i : i + _ID_BATCH] for i in range(0, len(wanted), _ID_BATCH)]
        if wanted is not None
        else [None]
    )

    def query_for(chunk: list[str] | None):
        query = (
            db.supabase.table("tasks")
            .select("*")
            .eq("assignee_id", user_id)
            .in_("status", list(statuses))
            .is_("deleted_at", "null")
        )
        if tag:
            query = query.contains("tags", _array_literal(tag))
        if priority:
            query = query.eq("priority", priority)
        if chunk is not None:
            query = query.in_("id", chunk)
        term = _literal(q or "")
        if term:
            query = query.or_(f"title.ilike.%{term}%,body.ilike.%{term}%")
        if before:
            at, last_id = before
            query = query.or_(f'updated_at.lt."{at}",and(updated_at.eq."{at}",id.gt.{last_id})')
        return query

    rows: list[dict[str, Any]] = []
    for chunk in chunks:
        if limit is not None:
            rows += (
                query_for(chunk)
                .order("updated_at", desc=True)
                .order("id")
                .limit(limit)
                .execute()
                .data
                or []
            )
            continue
        offset = 0
        while True:
            page = (
                query_for(chunk).order("id").range(offset, offset + _PAGE - 1).execute().data or []
            )
            rows += page
            if len(page) < _PAGE:
                break
            offset += _PAGE
    if limit is None:
        return sorted(rows, key=lambda r: r["id"])
    rows.sort(key=lambda r: r["id"])
    rows.sort(key=lambda r: datetime.fromisoformat(str(r["updated_at"])), reverse=True)
    return rows[:limit]


def created_tasks(
    user_id: str, statuses: tuple[str, ...], *, others_only: bool = False
) -> list[dict[str, Any]]:
    """Contracts §2 — the live tasks the person created with one of
    `statuses` (`tasks_created_by`), every row, page by page; with
    `others_only`, only those assigned to someone else (Assigned by me,
    FR-TASK-VIEW-02)."""

    def query_for():
        query = (
            db.supabase.table("tasks")
            .select("*")
            .eq("created_by", user_id)
            .in_("status", list(statuses))
            .is_("deleted_at", "null")
        )
        return query.neq("assignee_id", user_id) if others_only else query

    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = query_for().order("id").range(offset, offset + _PAGE - 1).execute().data or []
        rows += page
        if len(page) < _PAGE:
            break
        offset += _PAGE
    return rows


def done_between(user_id: str, start: str, end: str) -> list[dict[str, Any]]:
    """Plan §5.9 — the live Done tasks assigned to the person, completed in
    `[start, end)` (`tasks_done_on`, 047), oldest first."""
    return (
        db.supabase.table("tasks")
        .select("*")
        .eq("assignee_id", user_id)
        .eq("status", "done")
        .is_("deleted_at", "null")
        .gte("completed_at", start)
        .lt("completed_at", end)
        .order("completed_at")
        .order("id")
        .execute()
        .data
        or []
    )


def linked_task_ids(record_type: str, record_id: str) -> list[str]:
    """The tasks linking this record or project (contracts §1 `link_type`)."""
    rows = (
        db.supabase.table("task_links")
        .select("task_id")
        .eq("record_type", record_type)
        .eq("record_id", record_id)
        .execute()
        .data
        or []
    )
    return sorted({r["task_id"] for r in rows})


def subtasks(parent_ids: list[str]) -> list[dict[str, Any]]:
    """The live tasks whose parent is one of these, oldest first."""
    if not parent_ids:
        return []
    rows = _in_batches(
        lambda: db.supabase.table("tasks").select("*").is_("deleted_at", "null"),
        "parent_id",
        parent_ids,
    )
    return sorted(rows, key=lambda r: (r["created_at"], r["id"]))


def task_history(task_id: str) -> list[dict[str, Any]]:
    """FR-TASK-LIST-06, FR-TASK-CHG-07 — the task's audit rows and its
    links', under the old and new table names, oldest first."""
    parts = [f"and(target_table.eq.{t},target_id.eq.{task_id})" for t in _TASK_TABLES] + [
        f"and(target_table.eq.{t},or(after->>task_id.eq.{task_id},before->>task_id.eq.{task_id}))"
        for t in _LINK_TABLES
    ]
    rows = (
        db.supabase.table("audit_log").select("*").or_(",".join(parts)).order("id").execute().data
        or []
    )
    return sorted(rows, key=lambda r: r["id"])


def deleted_personal_tasks(user_id: str) -> list[dict[str, Any]]:
    """FR-TASK-DATA-11 — the person's own deleted tasks with no workspace,
    newest deleted first."""
    rows = (
        db.supabase.table("tasks")
        .select("*")
        .eq("created_by", user_id)
        .is_("workspace_id", "null")
        .not_.is_("deleted_at", "null")
        .execute()
        .data
        or []
    )
    return sorted(rows, key=lambda r: (r["deleted_at"], r["id"]), reverse=True)


def existing_import_keys(keys: list[str]) -> set[str]:
    """FR-TASK-IMP-05 — which of these Life OS keys a task already carries,
    in the Trash or not (`tasks_lifeos_key` covers both)."""
    if not keys:
        return set()
    rows = _in_batches(
        lambda: db.supabase.table("tasks").select("source_ref").eq("source", "import"),
        "source_ref",
        keys,
        _KEY_BATCH,
    )
    return {r["source_ref"] for r in rows}


def get_import_run(run_id: str) -> dict[str, Any] | None:
    """One Life OS import run (051); the caller checks its uploader."""
    rows = db.supabase.table("task_import_runs").select("*").eq("id", run_id).execute().data
    return rows[0] if rows else None


def latest_import_run_id(uploader_id: str) -> str | None:
    """The uploader's last dry run (051 `task_import_runs_recent`), which is
    the only run the real run may use (FR-TASK-IMP-04)."""
    rows = (
        db.supabase.table("task_import_runs")
        .select("id")
        .eq("uploader_id", uploader_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
        .data
    )
    return rows[0]["id"] if rows else None


# ---------------------------------------------------------------------------
# Comments and messages — FR-TASK-DEL-04, -07 (052)
# ---------------------------------------------------------------------------


def list_comments(task_id: str) -> list[dict[str, Any]]:
    """The task's comments that are not deleted, oldest first."""
    rows = (
        db.supabase.table("task_comments")
        .select("*")
        .eq("task_id", task_id)
        .is_("deleted_at", "null")
        .execute()
        .data
        or []
    )
    return sorted(rows, key=lambda r: (r["created_at"], r["id"]))


def get_comment(comment_id: str) -> dict[str, Any] | None:
    """One comment, deleted or not; the caller decides."""
    rows = db.supabase.table("task_comments").select("*").eq("id", comment_id).execute().data
    return rows[0] if rows else None


def claim_notice(task_id: str, event: str, recipient_id: str, occurred_at: str) -> str | None:
    """Data-model §2.6 — the sent marker's id when this message was not sent
    yet (INSERT ... ON CONFLICT DO NOTHING RETURNING id), else None."""
    rows = (
        db.supabase.table("task_notice_sends")
        .upsert(
            {
                "task_id": task_id,
                "event": event,
                "recipient_id": recipient_id,
                "occurred_at": occurred_at,
            },
            on_conflict="task_id,event,recipient_id,occurred_at",
            ignore_duplicates=True,
        )
        .execute()
        .data
        or []
    )
    return rows[0]["id"] if rows else None


def mark_notice_sent(notice_id: str, sent_at: str, channels: list[str]) -> None:
    """Records when a claimed message went, and through which channels."""
    db.supabase.table("task_notice_sends").update({"sent_at": sent_at, "channels": channels}).eq(
        "id", notice_id
    ).execute()


def set_nudge_days(user_id: str, days: int) -> dict[str, Any]:
    """FR-TASK-DEL-06 — the person's own `profiles.task_nudge_days` (052)."""
    return (
        db.supabase.table("profiles")
        .update({"task_nudge_days": days})
        .eq("id", user_id)
        .execute()
        .data[0]
    )


# ---------------------------------------------------------------------------
# The inbox and the weekly review — FR-TASK-INBOX, FR-TASK-REVIEW (055)
# ---------------------------------------------------------------------------


def get_inbox_item(item_id: str) -> dict[str, Any] | None:
    """One inbox item, processed or not; the caller checks its owner."""
    rows = db.supabase.table("inbox_items").select("*").eq("id", item_id).execute().data
    return rows[0] if rows else None


def unprocessed_inbox(owner_id: str) -> list[dict[str, Any]]:
    """The owner's unprocessed inbox items, newest first
    (`inbox_items_unprocessed`)."""
    rows = (
        db.supabase.table("inbox_items")
        .select("*")
        .eq("owner_id", owner_id)
        .is_("processed_at", "null")
        .execute()
        .data
        or []
    )
    rows.sort(key=lambda r: r["id"])
    rows.sort(key=lambda r: datetime.fromisoformat(str(r["created_at"])), reverse=True)
    return rows


def set_review_dismissed(user_id: str, week: str) -> dict[str, Any]:
    """FR-TASK-REVIEW-01 — the person's own
    `profiles.tasks_review_dismissed_week` (055)."""
    return (
        db.supabase.table("profiles")
        .update({"tasks_review_dismissed_week": week})
        .eq("id", user_id)
        .execute()
        .data[0]
    )


# ---------------------------------------------------------------------------
# People, memberships, projects and workspaces
# ---------------------------------------------------------------------------


def active_profiles() -> list[dict[str, Any]]:
    """Every active account, staff and CRM-only, with what the task rules
    read about them."""
    return (
        db.supabase.table("profiles").select(_PROFILE_COLUMNS).eq("is_active", True).execute().data
        or []
    )


def project_people(project_id: str) -> set[str]:
    """The people who are or were allocated to a project (TP-01)."""
    rows = (
        db.supabase.table("allocations")
        .select("user_id")
        .eq("project_id", project_id)
        .execute()
        .data
        or []
    )
    return {r["user_id"] for r in rows}


def projects_named(q: str) -> list[dict[str, Any]]:
    """Unarchived TVA projects whose name holds `q`, matched literally."""
    term = _literal(q)
    if not term:
        return []
    return (
        db.supabase.table("projects")
        .select("id, name, status, is_archived")
        .eq("is_archived", False)
        .ilike("name", f"%{term}%")
        .order("name")
        .execute()
        .data
        or []
    )


def get_profiles(user_ids: list[str]) -> list[dict[str, Any]]:
    """These people, with what the task rules read about them."""
    if not user_ids:
        return []
    return _in_batches(
        lambda: db.supabase.table("profiles").select(_PROFILE_COLUMNS), "id", user_ids
    )


def memberships_of(user_id: str) -> list[dict[str, Any]]:
    """The person's CRM memberships: `{workspace_id, role}`."""
    return (
        db.supabase.table("crm_memberships")
        .select("workspace_id, role")
        .eq("user_id", user_id)
        .execute()
        .data
        or []
    )


def member_ids(workspace_id: str) -> set[str]:
    """The people who are members of a workspace."""
    rows = (
        db.supabase.table("crm_memberships")
        .select("user_id")
        .eq("workspace_id", workspace_id)
        .execute()
        .data
        or []
    )
    return {r["user_id"] for r in rows}


def allocated_project_ids(user_id: str) -> set[str]:
    """Every project the person is or was allocated to, released rows
    included (TP-01: "are or were")."""
    rows = (
        db.supabase.table("allocations").select("project_id").eq("user_id", user_id).execute().data
        or []
    )
    return {r["project_id"] for r in rows}


def get_projects(project_ids: list[str]) -> list[dict[str, Any]]:
    """These TVA projects: id, name, status and whether archived."""
    if not project_ids:
        return []
    return _in_batches(
        lambda: db.supabase.table("projects").select("id, name, status, is_archived"),
        "id",
        project_ids,
    )


def get_workspaces(workspace_ids: list[str]) -> list[dict[str, Any]]:
    """These CRM workspaces: id, key, name and whether TVA-linked."""
    if not workspace_ids:
        return []
    return _in_batches(
        lambda: db.supabase.table("crm_workspaces").select("id, key, name, tva_linked"),
        "id",
        workspace_ids,
    )


def record_workspace(record_type: str, record_id: str) -> dict[str, Any] | None:
    """A CRM record's `{id, workspace_id, deleted_at}`, in any workspace, or
    None. The caller checks the workspace against the person's."""
    table = RECORD_TABLES.get(record_type)
    if table is None:
        return None
    rows = (
        db.supabase.table(table)
        .select("id, workspace_id, deleted_at")
        .eq("id", record_id)
        .execute()
        .data
    )
    return rows[0] if rows else None


def default_level() -> int:
    """`app_settings.tasks_default_level` (050), 0 when unreadable."""
    try:
        return int(settings_store.get("tasks_default_level", 0))
    except (TypeError, ValueError):
        return 0


def switches() -> outcomes.Switches:
    """D15 — the settings of S2 to S4. Only a stored JSON `true` is on: a
    string, another value or a failed read is off."""
    try:
        return outcomes.Switches(
            followups=settings_store.get("tasks_agent_followups", False) is True,
            ai=settings_store.get("tasks_ai", False) is True,
            approvals=settings_store.get("tasks_agent_approvals", False) is True,
        )
    except Exception:
        return outcomes.OFF


# ---------------------------------------------------------------------------
# The agent's records — spec 012 FR-AGT-FOL-04, -07 (078)
# ---------------------------------------------------------------------------


def _followup(row: dict[str, Any]) -> dict[str, Any]:
    send = row.pop("send", None) or {}
    return {**row, "sent": send.get("sent_at") is not None}


def followed_tasks() -> list[dict[str, Any]]:
    """FR-AGT-FOL-01 — the live tasks with no workspace that carry an
    outcome, are Open or Waiting, keep "Agent follows up" on and are someone
    else's to do (`tasks_followed`), every row, page by page."""
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = (
            db.supabase.table("tasks")
            .select(_FOLLOWED_COLUMNS)
            .is_("workspace_id", "null")
            .is_("deleted_at", "null")
            .not_.is_("outcome", "null")
            .in_("status", ["open", "waiting"])
            .eq("follow", True)
            .order("id")
            .range(offset, offset + _PAGE - 1)
            .execute()
            .data
            or []
        )
        rows += page
        if len(page) < _PAGE:
            break
        offset += _PAGE
    return [r for r in rows if r.get("created_by") != r.get("assignee_id")]


def followups_for(task_ids: list[str]) -> list[dict[str, Any]]:
    """These tasks' check-ins, newest first, each with `sent`."""
    if not task_ids:
        return []
    rows = _in_batches(
        lambda: db.supabase.table("task_followups").select(_FOLLOWUP_COLUMNS), "task_id", task_ids
    )
    rows.sort(key=lambda r: r["id"])
    rows.sort(key=lambda r: datetime.fromisoformat(str(r["asked_at"])), reverse=True)
    return [_followup(r) for r in rows]


def get_followup(followup_id: str) -> dict[str, Any] | None:
    """One check-in, with `sent`."""
    rows = (
        db.supabase.table("task_followups")
        .select(_FOLLOWUP_COLUMNS)
        .eq("id", followup_id)
        .execute()
        .data
    )
    return _followup(rows[0]) if rows else None


def open_followup(task_id: str, person_id: str) -> dict[str, Any] | None:
    """The person's newest unanswered check-in on the task whose message was
    sent, or None (FR-AGT-FOL-11)."""
    rows = (
        db.supabase.table("task_followups")
        .select(_FOLLOWUP_COLUMNS)
        .eq("task_id", task_id)
        .eq("person_id", person_id)
        .is_("answer", "null")
        .order("asked_at", desc=True)
        .execute()
        .data
        or []
    )
    sent = [f for f in map(_followup, rows) if f["sent"]]
    return sent[0] if sent else None


def get_agent_send(send_id: str) -> dict[str, Any] | None:
    """One day's message record."""
    rows = db.supabase.table("task_agent_sends").select("*").eq("id", send_id).execute().data
    return rows[0] if rows else None


def claim_agent_send(
    person_id: str, local_date: str, followups: list[dict[str, Any]], told: dict[str, list[str]]
) -> dict[str, Any] | None:
    """Data-model §8.5 `task_agent_claim` — `{send_id, followups: [{task_id,
    id}]}`, or None when the person's day is claimed already."""
    return (
        rpc(
            "task_agent_claim",
            {
                "p_person": person_id,
                "p_local_date": local_date,
                "p_followups": followups,
                "p_told": told,
            },
        )
        or None
    )


def release_agent_send(send_id: str) -> None:
    """Frees the day: deletes the record and, by cascade, its check-ins."""
    db.supabase.table("task_agent_sends").delete().eq("id", send_id).execute()


def release_stale_agent_sends(before: str) -> int:
    """Frees each day claimed before `before` and never sent (a run that
    stopped between claim and send); how many."""
    rows = (
        db.supabase.table("task_agent_sends")
        .delete()
        .is_("sent_at", "null")
        .lt("claimed_at", before)
        .execute()
        .data
        or []
    )
    return len(rows)


def mark_agent_sent(send_id: str, sent_at: str, channel: str, slack_user_id: str | None) -> None:
    """Records when the day's message went, through which channel, and to
    which Slack user."""
    db.supabase.table("task_agent_sends").update(
        {"sent_at": sent_at, "channel": channel, "slack_user_id": slack_user_id}
    ).eq("id", send_id).execute()


def answer_followup(
    followup_id: str, person_id: str, answer: str, note: str | None, due_on: str | None
) -> bool:
    """Data-model §8.5 `task_followup_answer` — true when this call answered
    it."""
    return bool(
        rpc(
            "task_followup_answer",
            {
                "p_followup": followup_id,
                "p_person": person_id,
                "p_answer": answer,
                "p_note": note,
                "p_due_on": due_on,
            },
        )
    )


def unanswer_followup(followup_id: str) -> None:
    """Data-model §8.5 `task_followup_unanswer`."""
    rpc("task_followup_unanswer", {"p_followup": followup_id})


def set_followup_comment(followup_id: str, comment_id: str) -> None:
    """The `checkin` comment that holds the answer."""
    db.supabase.table("task_followups").update({"comment_id": comment_id}).eq(
        "id", followup_id
    ).execute()


# ---------------------------------------------------------------------------
# Claude on tasks — spec 012 FR-AGT-AI-01, -02, -04 (079)
# ---------------------------------------------------------------------------


def insert_task_ai_usage(row: dict[str, Any]) -> None:
    """One model call's record: job, model, tokens, cost, outcome, time; no
    text."""
    db.supabase.table("task_ai_usage").insert(row).execute()


def task_ai_spend(since: datetime) -> dict[str, Any]:
    """Data-model §9.2 `task_ai_spend` — `{total_usd, by_job}` since `since`,
    as decimal strings."""
    return rpc("task_ai_spend", {"p_from": since.isoformat()}) or {"total_usd": "0", "by_job": {}}


def _queued_draft(task_id: str, user_id: str) -> dict[str, Any] | None:
    rows = (
        db.supabase.table("task_drafts")
        .select("*")
        .eq("task_id", task_id)
        .eq("requested_by", user_id)
        .eq("status", "queued")
        .execute()
        .data
        or []
    )
    return rows[0] if rows else None


def create_draft(task_id: str, user_id: str) -> tuple[dict[str, Any], bool]:
    """A new queued draft and True, or, while one of this task for this
    person is queued (`task_drafts_one_queued`), that one and False."""
    try:
        rows = (
            db.supabase.table("task_drafts")
            .insert({"task_id": task_id, "requested_by": user_id})
            .execute()
            .data
        )
        return rows[0], True
    except APIError as exc:
        if exc.code != "23505":
            raise
    queued = _queued_draft(task_id, user_id)
    if queued is None:
        # Finished between the clash and the read: ask once more.
        return create_draft(task_id, user_id)
    return queued, False


def get_draft(draft_id: str) -> dict[str, Any] | None:
    """One draft; the caller checks its task and requester."""
    rows = db.supabase.table("task_drafts").select("*").eq("id", draft_id).execute().data
    return rows[0] if rows else None


def finish_draft(draft_id: str, values: dict[str, Any]) -> None:
    """Ends a draft that is still queued; one already ended stays as it is."""
    db.supabase.table("task_drafts").update(values).eq("id", draft_id).eq(
        "status", "queued"
    ).execute()


def claim_verdict(
    task_id: str, submitted_at: str, evidence_id: str, task_updated_at: str
) -> dict[str, Any] | None:
    """A new queued reading of this submission, or None when it has one
    (`task_verdicts_once`)."""
    rows = (
        db.supabase.table("task_verdicts")
        .upsert(
            {
                "task_id": task_id,
                "submitted_at": submitted_at,
                "evidence_id": evidence_id,
                "task_updated_at": task_updated_at,
            },
            on_conflict="task_id,submitted_at",
            ignore_duplicates=True,
        )
        .execute()
        .data
        or []
    )
    return rows[0] if rows else None


def get_verdict(task_id: str, submitted_at: str) -> dict[str, Any] | None:
    """The reading of this submission of the task, or None."""
    rows = (
        db.supabase.table("task_verdicts")
        .select("*")
        .eq("task_id", task_id)
        .eq("submitted_at", submitted_at)
        .execute()
        .data
    )
    return rows[0] if rows else None


def get_verdict_by_id(verdict_id: str) -> dict[str, Any] | None:
    """One reading."""
    rows = db.supabase.table("task_verdicts").select("*").eq("id", verdict_id).execute().data
    return rows[0] if rows else None


def finish_verdict(verdict_id: str, values: dict[str, Any]) -> None:
    """Ends a reading that is still queued; one already ended stays as it is."""
    db.supabase.table("task_verdicts").update(values).eq("id", verdict_id).eq(
        "status", "queued"
    ).execute()


def expire_queued(before: str) -> dict[str, int]:
    """FR-AGT-AI-06 — every draft and reading queued since before `before`
    ends `failed`, "Claude did not answer in time."; how many of each."""
    now = datetime.now(UTC).isoformat()
    drafts = (
        db.supabase.table("task_drafts")
        .update({"status": "failed", "error_public": ai_rules.LATE, "finished_at": now})
        .eq("status", "queued")
        .lt("created_at", before)
        .execute()
        .data
        or []
    )
    verdicts = (
        db.supabase.table("task_verdicts")
        .update({"status": "failed", "error_public": ai_rules.LATE})
        .eq("status", "queued")
        .lt("created_at", before)
        .execute()
        .data
        or []
    )
    goals = (
        db.supabase.table("task_goals")
        .update({"status": "failed", "error_public": ai_rules.LATE, "finished_at": now})
        .eq("status", "queued")
        .lt("created_at", before)
        .execute()
        .data
        or []
    )
    return {"drafts": len(drafts), "verdicts": len(verdicts), "goals": len(goals)}


def delete_drafts_before(before: str) -> int:
    """Deletes every draft asked for before `before`; how many."""
    rows = db.supabase.table("task_drafts").delete().lt("created_at", before).execute().data or []
    return len(rows)


# ---------------------------------------------------------------------------
# The agent decides — spec 012 FR-AGT-AUTO-01 to -03 (080)
# ---------------------------------------------------------------------------


def approved_since(since: str) -> list[dict[str, Any]]:
    """FR-AGT-AUTO-03 — the live tasks with no workspace that carry an
    outcome and were marked Done since `since`, never one kept for oneself;
    every row, page by page."""
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = (
            db.supabase.table("tasks")
            .select("id, title, created_by, assignee_id, completed_at")
            .is_("workspace_id", "null")
            .is_("deleted_at", "null")
            .not_.is_("outcome", "null")
            .eq("status", "done")
            .gte("completed_at", since)
            .order("id")
            .range(offset, offset + _PAGE - 1)
            .execute()
            .data
            or []
        )
        rows += page
        if len(page) < _PAGE:
            break
        offset += _PAGE
    return [r for r in rows if r.get("created_by") != r.get("assignee_id")]


def untold_agent_approvals() -> list[dict[str, Any]]:
    """FR-AGT-AUTO-01 — the readings the agent approved on and no daily
    message has reported yet, each with its task's `id`, `title`,
    `created_by` and `assignee_id`; never one whose task is in the Trash."""
    rows = (
        db.supabase.table("task_verdicts")
        .select(
            "id, approved_at, "
            "task:tasks!task_verdicts_task_id_fkey(id, title, created_by, assignee_id, deleted_at)"
        )
        .not_.is_("approved_at", "null")
        .is_("told_send_id", "null")
        .order("id")
        .execute()
        .data
        or []
    )
    return [r for r in rows if r.get("task") and not r["task"].get("deleted_at")]


def mark_verdict_approved(verdict_id: str, at: str) -> None:
    """The agent approved the task on this reading."""
    db.supabase.table("task_verdicts").update({"approved_at": at}).eq("id", verdict_id).is_(
        "approved_at", "null"
    ).execute()


def create_goal(user_id: str, goal: str) -> dict[str, Any] | None:
    """A new queued goal, or None while the person has one queued
    (`task_goals_one_queued`)."""
    try:
        rows = (
            db.supabase.table("task_goals")
            .insert({"user_id": user_id, "goal": goal})
            .execute()
            .data
        )
    except APIError as exc:
        if exc.code != "23505":
            raise
        return None
    return rows[0]


def get_goal(goal_id: str) -> dict[str, Any] | None:
    """One goal; the caller checks its author."""
    rows = db.supabase.table("task_goals").select("*").eq("id", goal_id).execute().data
    return rows[0] if rows else None


def finish_goal(goal_id: str, values: dict[str, Any]) -> None:
    """Claude's answer (or its failure) on a goal still queued; one already
    ended stays as it is."""
    db.supabase.table("task_goals").update(values).eq("id", goal_id).eq(
        "status", "queued"
    ).execute()


def mark_goal_candidate(goal_id: str, index: int, handled: bool) -> bool:
    """Data-model §10.4 `task_goal_mark` — true when this call changed it."""
    return bool(rpc("task_goal_mark", {"p_goal": goal_id, "p_index": index, "p_handled": handled}))


def close_goal(goal_id: str) -> bool:
    """Data-model §10.4 `task_goal_finish` — true when every proposal was
    handled and the goal closed now."""
    return bool(rpc("task_goal_finish", {"p_goal": goal_id}))


def delete_goals_before(before: str) -> int:
    """Deletes every goal typed before `before`; how many."""
    rows = db.supabase.table("task_goals").delete().lt("created_at", before).execute().data or []
    return len(rows)
