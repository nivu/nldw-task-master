"""In-memory task store — spec 008 tasks.md "How to use this file".

`FakeTaskStore` implements every public name of `app.services.tasks.store`
over the **same** in-memory tables as `tests/crm_fake.py` (`tasks`,
`task_links`, the memberships, projects and allocations), with Python fakes
of `task_apply` (049), the deferred workspace check (047) and
`task_purge_expired` (049), so route tests never touch a database. The real
functions are covered by `tests/db/`. S2a adds 052's comments (insert and
soft delete only, the workspace of their task) and the delegation messages'
sent markers. S2b reads the tasks a person created (Assigned by me, the
brief's nudges). S3b adds 053: a recurring task has a due date, a series has
one live occurrence per due date (`tasks_series_due`), and only a series'
next occurrence names its creator. S4b adds 055: inbox items, written by
their owner only, and the dismissed week of the review panel.

`FakeCrmStore.install` installs one beside itself, so a CRM route that
presents a task (its project link, FR-TASK-VIS-07) reads the same rows.

`TaskWorld` (S1b) is the cast and records the task route, tool and privacy
tests share: the TVA roles and account kinds of spec §3 and FR-TASK-VIS-06
with My Tasks switched on (uuid ids, keyed by `ID`), a Labs deal and
an Academy company made through the CRM routes, and TVA projects, at a fixed
clock (Tuesday 20 October 2026, noon IST). Its delegation messages (S2a) are
sent at once, through the real `notices.send`, and kept in `messages`.

Spec 012 S2 adds 078: the agent's day records and check-ins (`task_agent_sends`,
`task_followups`) with their checks, `task_agent_claim` and the answer
functions; the switches (`agent_switches`, off unless a test turns them on,
so no test reads `app_settings`); and, in `TaskWorld`, the days a person is
away (`away`), read by the job through `holidays.holidays_by_person` and
`timesheets.leave_days_for`.

Spec 012 S3 adds 079: the tasks budget's usage log (`task_ai_usage`, with its
checks, and `task_ai_spend`), drafts (one queued per task and requester) and
readings (one per submission), each with its checks; rows are stamped by
`ai_jobs._now`, which tests fix.

Spec 012 S4 adds 080: the actor kind `agent`, confined as 080's `task_apply`
confines it (an approval's columns, the series' next occurrence, links to a
`$ref:` task); `tasks.routine` and its check; a reading's `approved_at` and
`told_send_id`; and goals (one queued per person) with `task_goal_mark` and
`task_goal_finish`.
"""

from __future__ import annotations

import inspect
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from crm_fake import (
    DEFAULTS,
    PEOPLE,
    CheckViolation,
    FakeCrmStore,
    _at,
    _now,
    as_,
    client,
    touched_tasks,
)

from app.domain.tasks import ai_rules, outcomes, service
from app.services import holidays, notify, timesheets
from app.services.tasks import agent as agent_jobs
from app.services.tasks import ai_jobs, notices, store

#: 049: the tables `task_apply` writes; the later ones arrive in 051-055.
TASK_TABLES = ("tasks", "task_links", "task_import_runs", "task_comments", "inbox_items")
#: 077 `task_notice_sends_event_check`.
NOTICE_EVENTS = ("assigned", "completed", "handed_back", "submitted", "approved", "sent_back")
#: 078 `task_comments_kind_check`.
COMMENT_KINDS = ("comment", "hand_back", "evidence", "sent_back", "checkin")
#: 078 `task_followups` checks.
FOLLOWUP_RULES = ("overdue", "due_soon", "untouched")
FOLLOWUP_ANSWERS = ("on_track", "blocked", "more_time")
#: 079 `task_ai_usage` checks (`ai_rules.JOBS` mirrors the jobs).
AI_JOBS = ("task_draft", "task_verdict", "task_goal")
AI_OUTCOMES = ("ok", "invalid_output", "failed", "timed_out")
#: 079 `task_drafts` and `task_verdicts` status checks.
AI_STATUSES = ("queued", "done", "failed", "skipped")
#: 080 `task_apply`: the columns an `agent` approval may write.
AGENT_APPROVAL_COLUMNS = frozenset(
    {
        "status",
        "completed_at",
        "submitted_at",
        "accepted_at",
        "waiting_on_id",
        "waiting_on_text",
        "recurrence_spawned",
    }
)
#: 080 `task_goals` status check.
GOAL_STATUSES = ("queued", "ready", "closed", "failed", "skipped")


def public_task_store_names() -> list[str]:
    """Every function the real task store exports — what the fake replaces."""
    return [
        name
        for name, value in vars(store).items()
        if inspect.isfunction(value) and value.__module__ == store.__name__ and name[0] != "_"
    ]


def _refuse(code: str, message: str) -> Exception:
    return store._refusal(code, message)


class FakeTaskStore:
    def __init__(self, crm: FakeCrmStore) -> None:
        self.crm = crm
        # `app_settings.tasks_default_level` (050).
        self.default = 0
        # Every task_apply call: (actor, ops).
        self.applied: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        # Every task_purge_expired call: (actor, before).
        self.purges: list[tuple[dict[str, Any], str]] = []
        # 051: the Life OS import's run records, beside the CRM's tables.
        self.rows.setdefault("task_import_runs", {})
        # 052: comments (audited) and the messages' sent markers (a log).
        self.rows.setdefault("task_comments", {})
        self.rows.setdefault("task_notice_sends", {})
        # 055: the inbox (audited).
        self.rows.setdefault("inbox_items", {})
        # 078: the agent's records (logs).
        self.rows.setdefault("task_agent_sends", {})
        self.rows.setdefault("task_followups", {})
        # 079: Claude on tasks (a log and two work tables).
        self.rows.setdefault("task_ai_usage", {})
        self.rows.setdefault("task_drafts", {})
        self.rows.setdefault("task_verdicts", {})
        # 080: goals (a work table).
        self.rows.setdefault("task_goals", {})
        # D15: the switches, off unless a test turns them on.
        self.agent_switches = outcomes.OFF

    @property
    def rows(self) -> dict[str, dict[str, dict[str, Any]]]:
        return self.crm.rows

    def install(self, monkeypatch) -> FakeTaskStore:
        for name in public_task_store_names():
            monkeypatch.setattr(store, name, getattr(self, name))
        return self

    # -- set-up helpers (not store names) -----------------------------------

    def add_task(self, **values: Any) -> dict[str, Any]:
        """A task as the database would hold it, written with no audit row."""
        row = {
            "id": str(uuid.uuid4()),
            "workspace_id": None,
            "created_at": _now(),
            "updated_at": _now(),
            "updated_by": values.get("created_by"),
            "bucket": "later",
            **DEFAULTS["tasks"],
            **values,
        }
        if row["status"] in ("open", "waiting") and not row.get("bucket"):
            row["bucket"] = "later"
        self.rows["tasks"][row["id"]] = row
        return row

    def add_link(self, task: dict[str, Any], record_type: str, record_id: str) -> dict[str, Any]:
        row = {
            "id": str(uuid.uuid4()),
            "workspace_id": None if record_type == "tva_project" else task["workspace_id"],
            "task_id": task["id"],
            "record_type": record_type,
            "record_id": record_id,
            "project_id": record_id if record_type == "tva_project" else None,
            "created_at": _now(),
            "created_by": task.get("created_by"),
        }
        self.rows["task_links"][row["id"]] = row
        return row

    # -- store ---------------------------------------------------------------

    def rpc(self, fn: str, params: dict[str, Any]) -> Any:
        raise AssertionError(f"FakeTaskStore has no fake for {fn}; call a named store function.")

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        row = self.rows["tasks"].get(task_id)
        return dict(row) if row else None

    def get_tasks(self, task_ids: list[str]) -> list[dict[str, Any]]:
        return [dict(self.rows["tasks"][t]) for t in task_ids if t in self.rows["tasks"]]

    def list_links(self, task_ids: list[str]) -> list[dict[str, Any]]:
        rows = [dict(r) for r in self.rows["task_links"].values() if r["task_id"] in task_ids]
        return sorted(rows, key=lambda r: (r["created_at"], r["id"]))

    def subtask_counts(self, task_ids: list[str]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.rows["tasks"].values():
            if row.get("parent_id") in task_ids and not row.get("deleted_at"):
                counts[row["parent_id"]] = counts.get(row["parent_id"], 0) + 1
        return counts

    def assigned_tasks(
        self,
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
        term = (q or "").strip().lower()
        rows = [
            dict(t)
            for t in self.rows["tasks"].values()
            if t.get("assignee_id") == user_id
            and t["status"] in statuses
            and not t.get("deleted_at")
            and (not tag or tag in (t.get("tags") or []))
            and (not priority or t.get("priority") == priority)
            and (ids is None or t["id"] in ids)
            and (
                not term
                or term in (t.get("title") or "").lower()
                or term in (t.get("body") or "").lower()
            )
            and (
                not before
                or _at(t["updated_at"]) < _at(before[0])
                or (_at(t["updated_at"]) == _at(before[0]) and t["id"] > before[1])
            )
        ]
        if limit is None:
            return sorted(rows, key=lambda r: r["id"])
        rows.sort(key=lambda r: r["id"])
        rows.sort(key=lambda r: _at(r["updated_at"]), reverse=True)
        return rows[:limit]

    def created_tasks(
        self, user_id: str, statuses: tuple[str, ...], *, others_only: bool = False
    ) -> list[dict[str, Any]]:
        rows = [
            dict(t)
            for t in self.rows["tasks"].values()
            if t.get("created_by") == user_id
            and t["status"] in statuses
            and not t.get("deleted_at")
            # SQL's `<>`: a task with no assignee is not someone else's.
            and (not others_only or t.get("assignee_id") not in (None, user_id))
        ]
        return sorted(rows, key=lambda r: r["id"])

    def done_between(self, user_id: str, start: str, end: str) -> list[dict[str, Any]]:
        rows = [
            dict(t)
            for t in self.rows["tasks"].values()
            if t.get("assignee_id") == user_id
            and t["status"] == "done"
            and not t.get("deleted_at")
            and t.get("completed_at")
            and _at(start) <= _at(t["completed_at"]) < _at(end)
        ]
        return sorted(rows, key=lambda r: (_at(r["completed_at"]), r["id"]))

    def linked_task_ids(self, record_type: str, record_id: str) -> list[str]:
        return sorted(
            {
                lk["task_id"]
                for lk in self.rows["task_links"].values()
                if lk["record_type"] == record_type and lk["record_id"] == record_id
            }
        )

    def subtasks(self, parent_ids: list[str]) -> list[dict[str, Any]]:
        rows = [
            dict(t)
            for t in self.rows["tasks"].values()
            if t.get("parent_id") in parent_ids and not t.get("deleted_at")
        ]
        return sorted(rows, key=lambda r: (r["created_at"], r["id"]))

    def task_history(self, task_id: str) -> list[dict[str, Any]]:
        def about(r: dict[str, Any]) -> bool:
            if r["target_table"] in ("tasks", "crm_tasks"):
                return r["target_id"] == task_id
            if r["target_table"] in ("task_links", "crm_task_links"):
                return any((x or {}).get("task_id") == task_id for x in (r["after"], r["before"]))
            return False

        return [dict(r) for r in sorted(self.crm.audit, key=lambda r: r["id"]) if about(r)]

    def deleted_personal_tasks(self, user_id: str) -> list[dict[str, Any]]:
        rows = [
            dict(t)
            for t in self.rows["tasks"].values()
            if t.get("created_by") == user_id
            and t.get("workspace_id") is None
            and t.get("deleted_at")
        ]
        return sorted(rows, key=lambda r: (r["deleted_at"], r["id"]), reverse=True)

    def existing_import_keys(self, keys: list[str]) -> set[str]:
        wanted = set(keys)
        return {
            t["source_ref"]
            for t in self.rows["tasks"].values()
            if t.get("source") == "import" and t.get("source_ref") in wanted
        }

    def get_import_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.rows["task_import_runs"].get(run_id)
        return dict(row) if row else None

    def latest_import_run_id(self, uploader_id: str) -> str | None:
        """The newest is the last inserted: the tests' clock is fixed, so
        every run's `created_at` is the same."""
        runs = self.rows["task_import_runs"].values()
        mine = [r["id"] for r in runs if r["uploader_id"] == uploader_id]
        return mine[-1] if mine else None

    def list_comments(self, task_id: str) -> list[dict[str, Any]]:
        rows = [
            dict(c)
            for c in self.rows["task_comments"].values()
            if c["task_id"] == task_id and not c.get("deleted_at")
        ]
        return sorted(rows, key=lambda r: (r["created_at"], r["id"]))

    def get_comment(self, comment_id: str) -> dict[str, Any] | None:
        row = self.rows["task_comments"].get(comment_id)
        return dict(row) if row else None

    def claim_notice(
        self, task_id: str, event: str, recipient_id: str, occurred_at: str
    ) -> str | None:
        """052 `task_notice_sends_once`: a new marker's id, else None."""
        if event not in NOTICE_EVENTS:
            raise CheckViolation(f"task_notice_sends violates event_check: {event}")
        key = (task_id, event, recipient_id, _at(occurred_at))
        for row in self.rows["task_notice_sends"].values():
            if (row["task_id"], row["event"], row["recipient_id"], _at(row["occurred_at"])) == key:
                return None
        row = {
            "id": str(uuid.uuid4()),
            "task_id": task_id,
            "event": event,
            "recipient_id": recipient_id,
            "occurred_at": occurred_at,
            "sent_at": None,
            "channels": None,
        }
        self.rows["task_notice_sends"][row["id"]] = row
        return row["id"]

    def mark_notice_sent(self, notice_id: str, sent_at: str, channels: list[str]) -> None:
        self.rows["task_notice_sends"][notice_id].update(sent_at=sent_at, channels=channels)

    def get_inbox_item(self, item_id: str) -> dict[str, Any] | None:
        row = self.rows["inbox_items"].get(item_id)
        return dict(row) if row else None

    def unprocessed_inbox(self, owner_id: str) -> list[dict[str, Any]]:
        rows = [
            dict(r)
            for r in self.rows["inbox_items"].values()
            if r["owner_id"] == owner_id and r.get("processed_at") is None
        ]
        rows.sort(key=lambda r: r["id"])
        rows.sort(key=lambda r: _at(r["created_at"]), reverse=True)
        return rows

    def set_review_dismissed(self, user_id: str, week: str) -> dict[str, Any]:
        """055 `profiles.tasks_review_dismissed_week`, on the profiles the
        client signs in."""
        self.crm.profiles[user_id]["tasks_review_dismissed_week"] = week
        return dict(self.crm.profiles[user_id])

    def set_nudge_days(self, user_id: str, days: int) -> dict[str, Any]:
        """052 `profiles.task_nudge_days`, on the profiles the client signs in."""
        if not 1 <= days <= 30:
            raise _refuse("23514", "violates check constraint")
        self.crm.profiles[user_id]["task_nudge_days"] = days
        return dict(self.crm.profiles[user_id])

    def active_profiles(self) -> list[dict[str, Any]]:
        ids = list(self.crm.profiles) or list(PEOPLE)
        return [p for p in self.get_profiles(ids) if p["is_active"]]

    def project_people(self, project_id: str) -> set[str]:
        return {
            a["user_id"] for a in self.rows["allocations"].values() if a["project_id"] == project_id
        }

    def projects_named(self, q: str) -> list[dict[str, Any]]:
        term = q.strip().lower()
        if not term:
            return []
        return sorted(
            (
                {k: p.get(k) for k in ("id", "name", "status", "is_archived")}
                for p in self.rows["projects"].values()
                if not p.get("is_archived") and term in p["name"].lower()
            ),
            key=lambda p: p["name"],
        )

    def _profile(self, user_id: str) -> dict[str, Any] | None:
        return self.crm.profiles.get(user_id) or PEOPLE.get(user_id)

    def get_profiles(self, user_ids: list[str]) -> list[dict[str, Any]]:
        out = []
        for user_id in user_ids:
            p = self._profile(user_id)
            if p is not None:
                out.append(
                    {
                        "id": p["id"],
                        "email": p["email"],
                        "display_name": p["display_name"],
                        "role": p.get("role"),
                        "is_active": p.get("is_active", True),
                        "account_type": p.get("account_type") or "staff",
                        "tasks_level": p.get("tasks_level"),
                        "timezone": p.get("timezone"),
                    }
                )
        return out

    def memberships_of(self, user_id: str) -> list[dict[str, Any]]:
        return [
            {"workspace_id": m["workspace_id"], "role": m["role"]}
            for m in self.rows["crm_memberships"].values()
            if m["user_id"] == user_id
        ]

    def member_ids(self, workspace_id: str) -> set[str]:
        return {
            m["user_id"]
            for m in self.rows["crm_memberships"].values()
            if m["workspace_id"] == workspace_id
        }

    def allocated_project_ids(self, user_id: str) -> set[str]:
        return {
            a["project_id"] for a in self.rows["allocations"].values() if a["user_id"] == user_id
        }

    def get_projects(self, project_ids: list[str]) -> list[dict[str, Any]]:
        return [
            {k: p.get(k) for k in ("id", "name", "status", "is_archived")}
            for pid, p in self.rows["projects"].items()
            if pid in project_ids
        ]

    def get_workspaces(self, workspace_ids: list[str]) -> list[dict[str, Any]]:
        return [
            {k: w.get(k) for k in ("id", "key", "name", "tva_linked")}
            for wid, w in self.rows["crm_workspaces"].items()
            if wid in workspace_ids
        ]

    def record_workspace(self, record_type: str, record_id: str) -> dict[str, Any] | None:
        table = store.RECORD_TABLES.get(record_type)
        row = self.rows[table].get(record_id) if table else None
        return {k: row.get(k) for k in ("id", "workspace_id", "deleted_at")} if row else None

    def default_level(self) -> int:
        return self.default

    def switches(self) -> outcomes.Switches:
        return self.agent_switches

    # -- the agent's records (078) -------------------------------------------

    def _with_sent(self, row: dict[str, Any]) -> dict[str, Any]:
        send = self.rows["task_agent_sends"].get(row["send_id"]) or {}
        return {**row, "sent": send.get("sent_at") is not None}

    def followed_tasks(self) -> list[dict[str, Any]]:
        rows = [
            dict(t)
            for t in self.rows["tasks"].values()
            if t.get("workspace_id") is None
            and not t.get("deleted_at")
            and t.get("outcome") is not None
            and t["status"] in ("open", "waiting")
            and t.get("follow") is True
            and t.get("created_by") != t.get("assignee_id")
        ]
        return sorted(rows, key=lambda r: r["id"])

    def followups_for(self, task_ids: list[str]) -> list[dict[str, Any]]:
        rows = [
            self._with_sent(f)
            for f in self.rows["task_followups"].values()
            if f["task_id"] in task_ids
        ]
        rows.sort(key=lambda r: r["id"])
        rows.sort(key=lambda r: _at(r["asked_at"]), reverse=True)
        return rows

    def get_followup(self, followup_id: str) -> dict[str, Any] | None:
        row = self.rows["task_followups"].get(followup_id)
        return self._with_sent(row) if row else None

    def open_followup(self, task_id: str, person_id: str) -> dict[str, Any] | None:
        rows = [
            f
            for f in self.followups_for([task_id])
            if f["person_id"] == person_id and f["answer"] is None and f["sent"]
        ]
        return rows[0] if rows else None

    def get_agent_send(self, send_id: str) -> dict[str, Any] | None:
        row = self.rows["task_agent_sends"].get(send_id)
        return dict(row) if row else None

    def claim_agent_send(
        self,
        person_id: str,
        local_date: str,
        followups: list[dict[str, Any]],
        told: dict[str, list[str]],
    ) -> dict[str, Any] | None:
        """078 `task_agent_claim`: `task_agent_sends_once`, one check-in per
        element, `told_send_id` set where it is null; all or nothing."""
        sends = self.rows["task_agent_sends"]
        if any(
            r["person_id"] == person_id and r["local_date"] == local_date for r in sends.values()
        ):
            return None
        now = agent_jobs._now().isoformat()
        send = {
            "id": str(uuid.uuid4()),
            "person_id": person_id,
            "local_date": local_date,
            "claimed_at": now,
            "sent_at": None,
            "channel": None,
            "slack_user_id": None,
        }
        added = []
        for f in followups:
            if f["rule"] not in FOLLOWUP_RULES:
                raise CheckViolation(f"task_followups violates rule_check: {f}")
            if f["task_id"] not in self.rows["tasks"]:
                raise _refuse("23503", "violates foreign key constraint")
            if any(a["task_id"] == f["task_id"] for a in added):
                raise _refuse("23505", "task_followups_once")
            added.append(
                {
                    "id": str(uuid.uuid4()),
                    "task_id": f["task_id"],
                    "person_id": person_id,
                    "send_id": send["id"],
                    "rule": f["rule"],
                    "asked_at": now,
                    "asked_on": local_date,
                    "answer": None,
                    "answer_note": None,
                    "answer_due_on": None,
                    "answered_at": None,
                    "comment_id": None,
                    "told_send_id": None,
                }
            )
        sends[send["id"]] = send
        for f in added:
            self.rows["task_followups"][f["id"]] = f
        for followup_id in told.get("followups", []):
            row = self.rows["task_followups"].get(followup_id)
            if row is not None and row["told_send_id"] is None:
                row["told_send_id"] = send["id"]
        for verdict_id in told.get("verdicts", []):
            row = self.rows["task_verdicts"].get(verdict_id)
            if row is not None and row.get("told_send_id") is None:
                row["told_send_id"] = send["id"]
        return {
            "send_id": send["id"],
            "followups": [{"task_id": f["task_id"], "id": f["id"]} for f in added],
        }

    def release_agent_send(self, send_id: str) -> None:
        """The record goes; its check-ins by cascade; `told_send_id` set null."""
        self.rows["task_agent_sends"].pop(send_id, None)
        followups = self.rows["task_followups"]
        for fid in [f["id"] for f in followups.values() if f["send_id"] == send_id]:
            del followups[fid]
        for f in followups.values():
            if f["told_send_id"] == send_id:
                f["told_send_id"] = None
        for v in self.rows["task_verdicts"].values():
            if v.get("told_send_id") == send_id:
                v["told_send_id"] = None

    def release_stale_agent_sends(self, before: str) -> int:
        stale = [
            r["id"]
            for r in self.rows["task_agent_sends"].values()
            if r["sent_at"] is None and _at(r["claimed_at"]) < _at(before)
        ]
        for send_id in stale:
            self.release_agent_send(send_id)
        return len(stale)

    def mark_agent_sent(
        self, send_id: str, sent_at: str, channel: str, slack_user_id: str | None
    ) -> None:
        if channel not in ("slack", "email") or (slack_user_id and channel != "slack"):
            raise CheckViolation(f"task_agent_sends violates a check: {channel}")
        self.rows["task_agent_sends"][send_id].update(
            sent_at=sent_at, channel=channel, slack_user_id=slack_user_id
        )

    def answer_followup(
        self, followup_id: str, person_id: str, answer: str, note: str | None, due_on: str | None
    ) -> bool:
        """078 `task_followup_answer`, with `task_followups`' checks."""
        row = self.rows["task_followups"].get(followup_id)
        if row is None or row["person_id"] != person_id or row["answer"] is not None:
            return False
        note = (note or "").strip() or None
        if (
            answer not in FOLLOWUP_ANSWERS
            or (note is not None and len(note) > 500)
            or (answer == "blocked" and note is None)
            or ((answer == "more_time") != (due_on is not None))
        ):
            raise CheckViolation(f"task_followups violates a check: {answer}")
        row.update(
            answer=answer,
            answer_note=note,
            answer_due_on=due_on,
            answered_at=agent_jobs._now().isoformat(),
        )
        return True

    def unanswer_followup(self, followup_id: str) -> None:
        row = self.rows["task_followups"].get(followup_id)
        if row is not None and row["comment_id"] is None:
            row.update(answer=None, answer_note=None, answer_due_on=None, answered_at=None)

    def set_followup_comment(self, followup_id: str, comment_id: str) -> None:
        self.rows["task_followups"][followup_id]["comment_id"] = comment_id

    # -- Claude on tasks (079) ------------------------------------------------

    def insert_task_ai_usage(self, row: dict[str, Any]) -> None:
        """079 `task_ai_usage`'s checks."""
        assert row["job"] in AI_JOBS, row["job"]
        assert row["outcome"] in AI_OUTCOMES, row["outcome"]
        assert row["input_tokens"] >= 0 and row["output_tokens"] >= 0
        assert Decimal(str(row["cost_usd"])) >= 0
        assert len(row["model"]) <= 100
        assert set(row) <= {
            "job",
            "model",
            "input_tokens",
            "output_tokens",
            "cost_usd",
            "outcome",
            "at",
        }, sorted(row)
        out = {"id": str(uuid.uuid4()), "at": ai_jobs._now().isoformat(), **row}
        self.rows["task_ai_usage"][out["id"]] = out

    def task_ai_spend(self, since: datetime) -> dict[str, Any]:
        """079 `task_ai_spend`: the sums since `since`, as decimal strings."""
        by_job: dict[str, Decimal] = {}
        for r in self.rows["task_ai_usage"].values():
            if _at(r["at"]) >= since:
                by_job[r["job"]] = by_job.get(r["job"], Decimal(0)) + Decimal(str(r["cost_usd"]))
        return {
            "total_usd": str(sum(by_job.values(), Decimal(0))),
            "by_job": {job: str(usd) for job, usd in by_job.items()},
        }

    @staticmethod
    def _draft_check(row: dict[str, Any]) -> None:
        outcome = row.get("outcome")
        criteria = row.get("criteria") or []
        if (
            row["status"] not in AI_STATUSES
            or (outcome is not None and not 1 <= len(outcome.strip()) <= 500)
            or len(criteria) > 5
            or any(not 1 <= len(c.strip()) <= 200 for c in criteria)
            or len(row.get("error_public") or "") > 500
            or (row["status"] == "queued") != (row.get("finished_at") is None)
            or (row["status"] == "done" and outcome is None)
        ):
            raise CheckViolation(f"task_drafts violates a check: {row['status']}")

    def create_draft(self, task_id: str, user_id: str) -> tuple[dict[str, Any], bool]:
        """079 `task_drafts_one_queued`: the queued one, else a new one."""
        if task_id not in self.rows["tasks"]:
            raise _refuse("23503", "violates foreign key constraint")
        for row in self.rows["task_drafts"].values():
            if (row["task_id"], row["requested_by"], row["status"]) == (
                task_id,
                user_id,
                "queued",
            ):
                return dict(row), False
        row = {
            "id": str(uuid.uuid4()),
            "task_id": task_id,
            "requested_by": user_id,
            "status": "queued",
            "outcome": None,
            "criteria": [],
            "error_public": None,
            "created_at": ai_jobs._now().isoformat(),
            "finished_at": None,
        }
        self.rows["task_drafts"][row["id"]] = row
        return dict(row), True

    def get_draft(self, draft_id: str) -> dict[str, Any] | None:
        row = self.rows["task_drafts"].get(draft_id)
        return dict(row) if row else None

    def finish_draft(self, draft_id: str, values: dict[str, Any]) -> None:
        row = self.rows["task_drafts"].get(draft_id)
        if row is None or row["status"] != "queued":
            return
        changed = {**row, **values}
        self._draft_check(changed)
        row.update(values)

    @staticmethod
    def _verdict_check(row: dict[str, Any]) -> None:
        results = row.get("results")
        done = row["status"] == "done"
        if (
            row["status"] not in AI_STATUSES
            or (results is not None and not (isinstance(results, list) and 1 <= len(results) <= 5))
            or len(row.get("model") or "") > 100
            or len(row.get("error_public") or "") > 500
            or done
            != (
                results is not None
                and row.get("model") is not None
                and row.get("generated_at") is not None
            )
        ):
            raise CheckViolation(f"task_verdicts violates a check: {row['status']}")

    def claim_verdict(
        self, task_id: str, submitted_at: str, evidence_id: str, task_updated_at: str
    ) -> dict[str, Any] | None:
        """079 `task_verdicts_once`: a new queued reading, else None."""
        if task_id not in self.rows["tasks"]:
            raise _refuse("23503", "violates foreign key constraint")
        for row in self.rows["task_verdicts"].values():
            if row["task_id"] == task_id and _at(row["submitted_at"]) == _at(submitted_at):
                return None
        row = {
            "id": str(uuid.uuid4()),
            "task_id": task_id,
            "submitted_at": submitted_at,
            "evidence_id": evidence_id,
            "task_updated_at": task_updated_at,
            "status": "queued",
            "results": None,
            "model": None,
            "generated_at": None,
            "error_public": None,
            "created_at": ai_jobs._now().isoformat(),
            "approved_at": None,
            "told_send_id": None,
        }
        self.rows["task_verdicts"][row["id"]] = row
        return dict(row)

    def get_verdict(self, task_id: str, submitted_at: str) -> dict[str, Any] | None:
        for row in self.rows["task_verdicts"].values():
            if row["task_id"] == task_id and _at(row["submitted_at"]) == _at(submitted_at):
                return dict(row)
        return None

    def get_verdict_by_id(self, verdict_id: str) -> dict[str, Any] | None:
        row = self.rows["task_verdicts"].get(verdict_id)
        return dict(row) if row else None

    def finish_verdict(self, verdict_id: str, values: dict[str, Any]) -> None:
        row = self.rows["task_verdicts"].get(verdict_id)
        if row is None or row["status"] != "queued":
            return
        changed = {**row, **values}
        self._verdict_check(changed)
        row.update(values)

    def expire_queued(self, before: str) -> dict[str, int]:
        now = ai_jobs._now().isoformat()
        counts = {"drafts": 0, "verdicts": 0}
        for row in self.rows["task_drafts"].values():
            if row["status"] == "queued" and _at(row["created_at"]) < _at(before):
                row.update(status="failed", error_public=ai_rules.LATE, finished_at=now)
                counts["drafts"] += 1
        for row in self.rows["task_verdicts"].values():
            if row["status"] == "queued" and _at(row["created_at"]) < _at(before):
                row.update(status="failed", error_public=ai_rules.LATE)
                counts["verdicts"] += 1
        counts["goals"] = 0
        for row in self.rows["task_goals"].values():
            if row["status"] == "queued" and _at(row["created_at"]) < _at(before):
                row.update(status="failed", error_public=ai_rules.LATE, finished_at=now)
                counts["goals"] += 1
        return counts

    def delete_drafts_before(self, before: str) -> int:
        old = [k for k, r in self.rows["task_drafts"].items() if _at(r["created_at"]) < _at(before)]
        for k in old:
            del self.rows["task_drafts"][k]
        return len(old)

    # -- the agent decides (080) ----------------------------------------------

    def approved_since(self, since: str) -> list[dict[str, Any]]:
        rows = [
            {k: t.get(k) for k in ("id", "title", "created_by", "assignee_id", "completed_at")}
            for t in self.rows["tasks"].values()
            if t.get("workspace_id") is None
            and not t.get("deleted_at")
            and t.get("outcome") is not None
            and t["status"] == "done"
            and t.get("completed_at")
            and _at(t["completed_at"]) >= _at(since)
            and t.get("created_by") != t.get("assignee_id")
        ]
        return sorted(rows, key=lambda r: r["id"])

    def untold_agent_approvals(self) -> list[dict[str, Any]]:
        rows = []
        for v in self.rows["task_verdicts"].values():
            if v.get("approved_at") and v.get("told_send_id") is None:
                t = self.rows["tasks"].get(v["task_id"])
                if not t or t.get("deleted_at"):
                    continue
                task = {
                    k: t.get(k) for k in ("id", "title", "created_by", "assignee_id", "deleted_at")
                }
                rows.append({"id": v["id"], "approved_at": v["approved_at"], "task": task})
        return sorted(rows, key=lambda r: r["id"])

    def mark_verdict_approved(self, verdict_id: str, at: str) -> None:
        row = self.rows["task_verdicts"].get(verdict_id)
        if row is not None and row.get("approved_at") is None:
            row["approved_at"] = at

    @staticmethod
    def _goal_check(row: dict[str, Any]) -> None:
        """080 `task_goals`' checks."""
        goal, candidates = row.get("goal"), row.get("candidates")
        if (
            row["status"] not in GOAL_STATUSES
            or (goal is not None and not 1 <= len(goal.strip()) <= 1000)
            or (
                candidates is not None
                and not (isinstance(candidates, list) and len(candidates) <= 8)
            )
            or len(row.get("error_public") or "") > 500
        ):
            raise CheckViolation(f"task_goals violates a check: {row['status']}")

    def create_goal(self, user_id: str, goal: str) -> dict[str, Any] | None:
        """080 `task_goals_one_queued`: None while the person has one queued."""
        if any(
            g["user_id"] == user_id and g["status"] == "queued"
            for g in self.rows["task_goals"].values()
        ):
            return None
        row = {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "status": "queued",
            "goal": goal,
            "candidates": None,
            "error_public": None,
            "created_at": ai_jobs._now().isoformat(),
            "finished_at": None,
        }
        self._goal_check(row)
        self.rows["task_goals"][row["id"]] = row
        return dict(row)

    def get_goal(self, goal_id: str) -> dict[str, Any] | None:
        row = self.rows["task_goals"].get(goal_id)
        return (
            {
                **row,
                "candidates": [dict(c) for c in row["candidates"]]
                if row["candidates"]
                else row["candidates"],
            }
            if row
            else None
        )

    def finish_goal(self, goal_id: str, values: dict[str, Any]) -> None:
        row = self.rows["task_goals"].get(goal_id)
        if row is None or row["status"] != "queued":
            return
        self._goal_check({**row, **values})
        row.update(values)

    def mark_goal_candidate(self, goal_id: str, index: int, handled: bool) -> bool:
        """080 `task_goal_mark`."""
        row = self.rows["task_goals"].get(goal_id)
        if row is None or row["status"] != "ready":
            return False
        for c in row["candidates"] or []:
            if c["index"] == index and c["handled"] is (not handled):
                c["handled"] = handled
                return True
        return False

    def close_goal(self, goal_id: str) -> bool:
        """080 `task_goal_finish`."""
        row = self.rows["task_goals"].get(goal_id)
        if row is None or row["status"] != "ready":
            return False
        if any(not c["handled"] for c in row["candidates"] or []):
            return False
        row.update(status="closed", goal=None, candidates=None)
        return True

    def delete_goals_before(self, before: str) -> int:
        old = [k for k, r in self.rows["task_goals"].items() if _at(r["created_at"]) < _at(before)]
        for k in old:
            del self.rows["task_goals"][k]
        return len(old)

    # -- task_apply (049), with 047's checks ---------------------------------

    def apply(self, actor: dict[str, Any], ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """task_apply (data-model §5.2): all ops or none."""
        self.applied.append((actor, ops))
        who = actor.get("user_id")
        if actor.get("kind") not in ("user", "system", "import", "agent") or (
            actor.get("kind") != "system" and not who
        ):
            raise _refuse("CRM22", "A task change needs an actor.")
        snapshot = {t: {k: dict(v) for k, v in rows.items()} for t, rows in self.rows.items()}
        audit_len = len(self.crm.audit)
        refs: dict[str, str] = {}
        try:
            done = []
            for op in ops:
                result = self._one(actor, op, refs)
                if op.get("ref"):
                    refs[op["ref"]] = result["id"]
                done.append(result)
            for op, result in zip(ops, done, strict=True):
                row = self.rows[op["table"]].get(result["id"])
                if row is not None:
                    self.crm._check_rows(op["table"], row)
                    if op["table"] == "tasks":
                        self._recurrence_check(row)
                    result["row"] = dict(row)
            self.crm.workspace_check(touched_tasks(ops, done))
            return done
        except Exception:
            self.crm.rows, self.crm.audit[audit_len:] = snapshot, []
            raise

    def _allowed(
        self, actor: dict[str, Any], table: str, subject: dict[str, Any], op: dict[str, Any]
    ) -> bool:
        if table == "task_import_runs":
            # 049: the actor is the run's uploader.
            return subject.get("uploader_id") == actor.get("user_id")
        if table == "inbox_items":
            # 049: the actor is the item's owner.
            return subject.get("owner_id") == actor.get("user_id")
        task = subject if table == "tasks" else self.rows["tasks"].get(subject.get("task_id"))
        if task is None:
            return False
        who = actor.get("user_id")
        if actor["kind"] == "agent":
            # 080: the requester's approval, its series' next occurrence and
            # that occurrence's links (a `$ref:` task), as sent.
            sent = op.get("values") or {}
            return (
                task.get("workspace_id") is None
                and task.get("created_by") == who
                and (
                    (
                        table == "tasks"
                        and op["op"] == "update"
                        and sent.get("status") == "done"
                        and set(sent) <= AGENT_APPROVAL_COLUMNS
                    )
                    or (
                        table == "tasks"
                        and op["op"] == "insert"
                        and "series_id" in sent
                        and "created_by" in sent
                    )
                    or (
                        table == "task_links"
                        and op["op"] == "insert"
                        and str(sent.get("task_id") or "").startswith("$ref:")
                    )
                )
            )
        if task.get("workspace_id") is not None:
            return any(
                m["workspace_id"] == task["workspace_id"] and m["user_id"] == who
                for m in self.rows["crm_memberships"].values()
            )
        return actor["kind"] in ("system", "import") or who in (
            task.get("created_by"),
            task.get("assignee_id"),
        )

    def _parent_check(self, row: dict[str, Any]) -> None:
        """047 `tasks_parent_check` and the parent foreign key."""
        parent_id = row.get("parent_id")
        if not parent_id:
            return
        parent = self.rows["tasks"].get(parent_id)
        if parent is None:
            raise _refuse("23503", "violates foreign key constraint")
        if parent.get("parent_id") or any(
            t.get("parent_id") == row["id"] for t in self.rows["tasks"].values()
        ):
            raise _refuse("CRM22", "A subtask cannot have subtasks.")

    def _recurrence_check(self, row: dict[str, Any]) -> None:
        """053 `tasks_recurrence_due` and `tasks_series_due`."""
        if row.get("recurrence") and not row.get("due_on"):
            raise CheckViolation(f"tasks violates tasks_recurrence_due: {row}")
        series = row.get("series_id")
        if series and not row.get("deleted_at"):
            if any(
                t["id"] != row["id"]
                and t.get("series_id") == series
                and str(t.get("due_on")) == str(row.get("due_on"))
                and not t.get("deleted_at")
                for t in self.rows["tasks"].values()
            ):
                raise _refuse(
                    "23505", 'duplicate key value violates unique constraint "tasks_series_due"'
                )

    @staticmethod
    def _import_run_defaults() -> dict[str, Any]:
        """051's column defaults; `now()` is the service's clock, which the
        tests fix."""
        return {
            "status": "dry_run",
            "report": {},
            "dry_run_at": service._now().isoformat(),
            "applied_at": None,
        }

    @staticmethod
    def _inbox_defaults() -> dict[str, Any]:
        """055's column defaults."""
        return {
            "url": None,
            "notes": None,
            "tags": [],
            "processed_at": None,
            "archived": False,
            "task_id": None,
        }

    def _lifeos_key_check(self, row: dict[str, Any]) -> None:
        """047 `tasks_lifeos_key`: a Life OS key is unique, in the Trash or not."""
        ref = row.get("source_ref") or ""
        if row.get("source") == "import" and ref.startswith("lifeos:"):
            if any(
                t["id"] != row["id"] and t.get("source") == "import" and t.get("source_ref") == ref
                for t in self.rows["tasks"].values()
            ):
                raise _refuse(
                    "23505", 'duplicate key value violates unique constraint "tasks_lifeos_key"'
                )

    def _one(self, actor: dict[str, Any], op: dict[str, Any], refs: dict[str, str]) -> dict:
        table = op.get("table")
        if table not in TASK_TABLES:
            raise _refuse("CRM22", "That is not a task table.")
        if op.get("op") not in ("insert", "update", "soft_delete", "restore", "delete"):
            raise _refuse("CRM22", "Unknown task operation.")
        if table == "task_comments" and op["op"] not in ("insert", "soft_delete"):
            raise _refuse("CRM22", "A comment cannot be changed.")
        values = {
            k: refs[v[5:]] if isinstance(v, str) and v.startswith("$ref:") else v
            for k, v in (op.get("values") or {}).items()
        }
        for k in ("id", "created_at", "created_by"):
            # 053: a tasks insert may name its series' creator (checked below).
            if k in values and not (
                k == "created_by" and table == "tasks" and op["op"] == "insert"
            ):
                raise _refuse("CRM22", f"{k} cannot be set here.")
        who = actor.get("user_id")
        rows = self.rows[table]
        if op["op"] == "insert":
            series = values.get("series_id")
            if "created_by" in values and not any(
                series is not None
                and t.get("series_id") == series
                and t.get("created_by") == values["created_by"]
                for t in self.rows["tasks"].values()
            ):
                raise _refuse("CRM22", "created_by cannot be set here.")
            row = {
                "id": str(uuid.uuid4()),
                "workspace_id": None,
                "created_at": _now(),
                "created_by": who,
                "updated_at": _now(),
                **({"updated_by": who} if table == "tasks" else {}),
                **DEFAULTS.get(table, {}),
                **(self._import_run_defaults() if table == "task_import_runs" else {}),
                **(
                    {"kind": "comment", "deleted_at": None, "deleted_by": None}
                    if table == "task_comments"
                    else {}
                ),
                **(self._inbox_defaults() if table == "inbox_items" else {}),
                **values,
            }
            if table == "inbox_items":
                # 055: no creator column; the owner is the item's.
                del row["created_by"]
            if not self._allowed(actor, table, row, op):
                raise _refuse("CRM04", "No such task.")
            if table == "tasks":
                self._parent_check(row)
                self._lifeos_key_check(row)
            if table == "task_comments" and row["kind"] not in COMMENT_KINDS:
                # 078 `task_comments_kind_check`.
                raise CheckViolation(f"task_comments violates task_comments_kind_check: {row}")
            if table == "task_comments":
                # 052 `task_comments_workspace`.
                task = self.rows["tasks"].get(row["task_id"]) or {}
                if row.get("workspace_id") != task.get("workspace_id"):
                    raise _refuse("CRM22", "A comment belongs to its task's workspace.")
            self.crm._check_refs(table, row)
            self.crm._check_unique(table, row)
            rows[row["id"]] = row
            self.crm._audit(actor, {**op, "op": "insert"}, row, None, dict(row))
            return {"ref": op.get("ref"), "id": row["id"], "row": dict(row)}

        row = rows.get(op.get("id"))
        if row is None or not self._allowed(actor, table, row, op):
            raise _refuse("CRM04", "No such task.")
        if op.get("expect_updated_at") and _at(op["expect_updated_at"]) != _at(row["updated_at"]):
            raise _refuse(
                "CRM09", "This task changed while you were editing it; reload and try again."
            )
        if op["op"] == "delete":
            self.crm._cascade(actor, table, row["id"])
            self.crm._delete(actor, table, row, op.get("action"))
            return {"ref": op.get("ref"), "id": row["id"], "row": dict(row)}
        if op["op"] in ("soft_delete", "restore"):
            if table not in ("tasks", "task_comments"):
                raise _refuse("CRM22", "This kind of row cannot be deleted.")
            deleting = op["op"] == "soft_delete"
            values = {
                "deleted_at": _now() if deleting else None,
                "deleted_by": who if deleting else None,
            }
            if table == "tasks":
                values["deleted_group"] = op.get("deleted_group") if deleting else None
        elif not values:
            raise _refuse("CRM22", "Nothing to change.")
        if table == "tasks":
            if (
                "workspace_id" in values
                and row.get("workspace_id") is not None
                and values["workspace_id"] != row["workspace_id"]
            ):
                raise _refuse("CRM22", "A CRM task cannot leave its workspace.")
            if "parent_id" in values:
                self._parent_check({**row, **values})
        self.crm._update(actor, op, row, values)
        return {"ref": op.get("ref"), "id": row["id"], "row": dict(row)}

    def purge_expired(self, actor: dict[str, Any], before: str) -> int:
        """task_purge_expired (data-model §5.3), as the system."""
        self.purges.append((actor, before))
        if actor.get("kind") != "system":
            raise _refuse("CRM22", "A task change needs an actor.")
        cutoff = _at(before)
        gone = [
            t
            for t in self.rows["tasks"].values()
            if t.get("workspace_id") is None
            and t.get("deleted_at")
            and _at(t["deleted_at"]) < cutoff
        ]
        for task in gone:
            self.crm._cascade(actor, "tasks", task["id"])
            self.crm._delete(actor, "tasks", task)
        return len(gone)


# ---------------------------------------------------------------------------
# The shared world of the S1b route, tool and privacy tests
# ---------------------------------------------------------------------------

#: Tuesday 20 October 2026, noon IST (spec §12's fixed clock).
NOW = datetime(2026, 10, 20, 6, 30, tzinfo=UTC)


def _person(key: str, n: int, name: str, role: str = "user", **values: Any) -> dict[str, Any]:
    return {
        "id": f"00000000-0000-4000-8000-{n:012d}",
        "key": key,
        "email": f"{name.split()[0].lower()}@nunnarilabs.com",
        "display_name": name,
        "role": role,
        "lead_id": None,
        "is_active": True,
        "account_type": "staff",
        "timezone": "Asia/Kolkata",
        "tasks_level": 1,
        "is_owner": False,
        **values,
    }


#: Spec §3 and FR-TASK-VIS-06's account kinds, by a short key, with uuid ids
#: (the task routes take uuids). Phase 1 is on for all but Omar.
_CAST = (
    _person("owner", 1, "Navaneeth", "admin", is_owner=True),
    _person("member", 2, "Deepika"),
    _person("viewer", 3, "Devansh", "lead"),
    _person(
        "seller", 4, "Tamil", account_type="crm_only", logs_time=False, timezone="Australia/Sydney"
    ),
    _person("outsider", 5, "Vinita", "admin"),
    _person("manager", 6, "Mona Manager", "manager"),
    _person("lead", 7, "Lakshmi Lead", "lead"),
    _person("creator", 8, "Chitra Creator", lead_id="00000000-0000-4000-8000-000000000007"),
    _person("assignee", 9, "Arun Assignee"),
    _person("former", 10, "Farah Former"),
    _person("waiting", 11, "Wasim Waiting"),
    _person("removed", 12, "Ravi Removed"),
    _person("labsadmin", 13, "Leela Labsadmin"),
    _person("user", 14, "Uma User"),
    _person("off", 15, "Omar Off", tasks_level=None),
    _person("gone", 16, "Gita Gone", is_active=False),
)
#: Short key → id.
ID: dict[str, str] = {p["key"]: p["id"] for p in _CAST}
TASK_PEOPLE: dict[str, dict[str, Any]] = {p["id"]: p for p in _CAST}


class TaskWorld:
    """Labs (Navaneeth and Leela Admins; Deepika, Tamil, Chitra and Ravi
    Members; Devansh a Viewer) and Academy (Navaneeth); Acme, Deepa and the
    Acme deal in Labs and College in Academy, made through the CRM routes;
    Lumen (confirmed, Deepika allocated), Orbit (tentative) and Old
    (archived) TVA projects."""

    def __init__(self, monkeypatch) -> None:
        # The whole portal in memory: the CRM dashboard's capacity panel and
        # the TVA audit read TVA tables too (`crm_fake.TVA_WORLD`).
        self.fake = FakeCrmStore().install(monkeypatch).install_tva(monkeypatch)
        self.labs = self.fake.add_workspace("labs", "Nunnari Labs", tva_linked=True)
        self.academy = self.fake.add_workspace("academy", "Nunnari Academy B2B")
        self.fake.add_deal_lists(self.labs)
        self.fake.add_member(self.labs, ID["owner"], "admin", last_used_at=_now())
        self.fake.add_member(self.academy, ID["owner"], "admin")
        self.fake.add_member(self.labs, ID["labsadmin"], "admin")
        for key in ("member", "seller", "creator"):
            self.fake.add_member(self.labs, ID[key], "member")
        # Ravi is removed from Labs by the tests that need it (FR-TASK-VIS-06).
        self.removed = self.fake.add_member(self.labs, ID["removed"], "member")
        self.fake.add_member(self.labs, ID["viewer"], "viewer")
        self.http = client(monkeypatch, TASK_PEOPLE, fake=self.fake)
        monkeypatch.setattr(service, "_now", lambda: NOW)
        # S2a: each delegation message is sent at once, through the real
        # sender, and kept here instead of going to Slack or email.
        self.messages: list[notify.Message] = []
        monkeypatch.setattr(notices, "enqueue", notices.send)
        monkeypatch.setattr(notify, "deliver", self._deliver)
        # 012 S2: the days each person is away, as the job reads them.
        self.holidays: dict[str, set[date]] = {}
        self.leave: dict[str, dict[date, Decimal]] = {}
        monkeypatch.setattr(holidays, "holidays_by_person", self._holidays_by_person)
        monkeypatch.setattr(timesheets, "leave_days_for", self._leave_days_for)
        labs, me = "?workspace=labs", as_(ID["owner"])
        self.acme = self._made(f"/api/v1/crm/companies{labs}", {"name": "Acme"})
        self.deepa = self._made(f"/api/v1/crm/people{labs}", {"first_name": "Deepa"})
        self.http.patch(
            f"/api/v1/crm/companies/{self.acme['id']}{labs}",
            json={"lead_stage": "qualified"},
            headers=me,
        )
        self.deal = self._made(
            f"/api/v1/crm/opportunities{labs}",
            {
                "name": "Acme RDX",
                "company_id": self.acme["id"],
                "next_step": "Call",
                "next_step_on": "2026-10-20",
            },
        )
        self.college = self._made("/api/v1/crm/companies?workspace=academy", {"name": "College"})
        self.lumen = self.fake.add_project("Lumen", status="confirmed")
        self.orbit = self.fake.add_project("Orbit", status="tentative")
        self.old = self.fake.add_project("Old", status="confirmed", is_archived=True)
        self.fake.add_allocation(self.lumen, ID["member"])

    def _deliver(self, message: notify.Message) -> list[str]:
        self.messages.append(message)
        return ["slack"]

    def away(self, who: str, day: date, *, holiday: bool = False, leave: str = "1.0") -> None:
        """`who` (a key of `ID`) is away on `day`: a holiday of their
        location, or leave of `leave` days (pending or approved)."""
        if holiday:
            self.holidays.setdefault(ID[who], set()).add(day)
        else:
            self.leave.setdefault(ID[who], {})[day] = Decimal(leave)

    def _holidays_by_person(
        self, user_ids: list[str], start: date, end: date
    ) -> dict[str, set[date]]:
        return {u: {d for d in self.holidays.get(u, set()) if start <= d <= end} for u in user_ids}

    def _leave_days_for(
        self, user_ids: list[str], start: date, end: date, **_: Any
    ) -> dict[str, dict[date, Decimal]]:
        return {
            u: {d: f for d, f in self.leave.get(u, {}).items() if start <= d <= end}
            for u in user_ids
        }

    def _made(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(path, json=body, headers=as_(ID["owner"]))
        assert r.status_code == 201, r.text
        return r.json()

    @property
    def tasks(self) -> dict[str, dict[str, Any]]:
        return self.fake.rows["tasks"]

    def call(self, who: str, method: str, path: str, **kwargs: Any):
        """`/api/v1/tasks…` as `who`, a key of `ID`."""
        return self.http.request(method, f"/api/v1/tasks{path}", headers=as_(ID[who]), **kwargs)

    def add(self, who: str, **body: Any) -> dict[str, Any]:
        """`POST /tasks` as `who`; the task as returned. An `assignee_id` or
        `waiting_on_id` may be given by its key."""
        for name in ("assignee_id", "waiting_on_id"):
            if body.get(name) in ID:
                body[name] = ID[body[name]]
        r = self.call(who, "POST", "", json={"title": "Call Deepak", **body})
        assert r.status_code == 201, r.text
        return r.json()

    def link(self, record: dict[str, Any], record_type: str) -> dict[str, str]:
        return {"record_type": record_type, "record_id": record["id"]}
