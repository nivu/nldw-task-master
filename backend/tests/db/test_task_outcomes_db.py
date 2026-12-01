"""Outcomes and sign-off in the real database — spec 012 S1: FR-AGT-OUT-01,
-03, FR-AGT-REV-02, -05, FR-AGT-MSG-01, FR-AGT-ROLL-01; data-model §2, §3;
migration 077.

What only Postgres can prove: the three columns exist with their defaults
and `task_apply` (053, not replaced) writes them; an outcome is 1-500
characters, criteria at most five of 1-200 characters and only with an
outcome; a submission needs status Waiting and an outcome; a task with a
workspace carries no outcome; the two comment kinds and the three message
events are accepted and others still refused; a level runs 0 to 5; a
submit's two ops are one transaction and its audit row carries the action.
"""

from __future__ import annotations

import json
import uuid

import pytest

pytestmark = pytest.mark.db

OUTCOME = "The site serves a valid certificate"
AT = "2026-10-20T06:30:00+00:00"


def _j(stack, value) -> str:
    return f"{stack.q(json.dumps(value))}::jsonb"


SYSTEM = {"kind": "system", "user_id": None, "channel": None, "workspace_id": None}


def _as_system(stack, statement: str) -> list[dict]:
    return stack.sql(
        f"SELECT set_config('crm.actor', {_j(stack, SYSTEM)}::text, true); {statement}"
    )


def _actor(user: str) -> dict:
    return {"user_id": user, "kind": "user", "channel": "web"}


def _apply_sql(stack, user: str, ops: list[dict]) -> str:
    return f"SELECT task_apply({_j(stack, _actor(user))}, {_j(stack, ops)}) AS r"


def _apply(stack, user: str, ops: list[dict]) -> list[dict]:
    return stack.sql(_apply_sql(stack, user, ops))[0]["r"]


def _refused(stack, query: str, code: str) -> str:
    with pytest.raises(stack.SqlError) as raised:
        stack.sql(query)
    assert raised.value.code == code, raised.value.message
    return raised.value.message


def _task(stack, creator: str, assignee: str, **values) -> str:
    row = {"title": "Renew the cert", "assignee_id": assignee, "bucket": "later", **values}
    return _apply(stack, creator, [{"op": "insert", "table": "tasks", "values": row}])[0]["id"]


def _update(task: str, values: dict, **op) -> dict:
    return {"op": "update", "table": "tasks", "id": task, "values": values, **op}


def _note(task: str, author: str, kind: str) -> dict:
    values = {"task_id": task, "author_id": author, "body": "Renewed", "kind": kind}
    return {"op": "insert", "table": "task_comments", "values": values}


@pytest.fixture
def people(make_profile) -> dict[str, str]:
    return {name: make_profile(keep=True) for name in ("creator", "assignee")}


class TestColumns:
    """Data-model §2."""

    def test_a_task_starts_with_no_outcome(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"])
        row = stack.sql(
            f"SELECT outcome, criteria, submitted_at FROM tasks WHERE id = {stack.q(task)}"
        )[0]
        assert row == {"outcome": None, "criteria": [], "submitted_at": None}

    def test_task_apply_writes_them(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"])
        values = {"outcome": OUTCOME, "criteria": ["No browser warning", "In the calendar"]}
        row = _apply(stack, people["creator"], [_update(task, values)])[0]["row"]
        assert (row["outcome"], row["criteria"]) == (OUTCOME, values["criteria"])

    @pytest.mark.parametrize(
        ("values", "constraint"),
        [
            ({"outcome": "   "}, "tasks_outcome"),
            ({"outcome": "x" * 501}, "tasks_outcome"),
            ({"outcome": OUTCOME, "criteria": list("abcdef")}, "tasks_criteria"),
            ({"outcome": OUTCOME, "criteria": ["a", " "]}, "tasks_criteria"),
            ({"outcome": OUTCOME, "criteria": ["x" * 201]}, "tasks_criteria"),
            ({"criteria": ["a"]}, "tasks_criteria_need_outcome"),
            ({"submitted_at": AT}, "tasks_submitted"),
            ({"outcome": OUTCOME, "submitted_at": AT}, "tasks_submitted"),
        ],
    )
    def test_the_checks(self, stack, people, values, constraint):
        task = _task(stack, people["creator"], people["assignee"])
        message = _refused(
            stack, _apply_sql(stack, people["creator"], [_update(task, values)]), "23514"
        )
        assert constraint in message

    def test_five_criteria_of_200_characters_are_allowed(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"])
        values = {"outcome": "x" * 500, "criteria": [str(n) * 200 for n in range(5)]}
        assert _apply(stack, people["creator"], [_update(task, values)])[0]["row"]["criteria"]

    def test_the_criteria_function_is_closed_to_the_browser(self, stack):
        row = stack.sql(
            "SELECT has_function_privilege('anon', 'public.task_criteria_ok(text[])', 'EXECUTE') "
            "AS anon, has_function_privilege('authenticated', "
            "'public.task_criteria_ok(text[])', 'EXECUTE') AS authed"
        )[0]
        assert row == {"anon": False, "authed": False}


class TestNoOutcomeOnACrmTask:
    """FR-AGT-OUT-03."""

    def test_a_task_with_a_workspace_carries_none(self, stack, people):
        task = _task(stack, people["creator"], people["creator"])
        _apply(stack, people["creator"], [_update(task, {"outcome": OUTCOME})])
        key = f"t{uuid.uuid4().hex[:12]}"
        ws = _as_system(
            stack,
            "INSERT INTO crm_workspaces (key, name) "
            f"VALUES ({stack.q(key)}, {stack.q('Test ' + key)}) RETURNING id",
        )[-1]["id"]
        with pytest.raises(stack.SqlError) as raised:
            _as_system(
                stack, f"UPDATE tasks SET workspace_id = {stack.q(ws)} WHERE id = {stack.q(task)}"
            )
        assert raised.value.code == "23514", raised.value.message
        assert "tasks_outcome_no_workspace" in raised.value.message


class TestSignOffInOneWrite:
    """FR-AGT-REV-02, -05; data-model §4, §5."""

    def _submit_ops(self, task: str, people: dict[str, str]) -> list[dict]:
        waiting = {
            "status": "waiting",
            "waiting_on_id": people["creator"],
            "waiting_on_text": "Chitra",
            "submitted_at": AT,
        }
        return [
            _note(task, people["assignee"], "evidence"),
            _update(task, waiting, action="task.submitted"),
        ]

    def test_submit_keeps_the_note_and_labels_the_audit_row(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"], outcome=OUTCOME)
        done = _apply(stack, people["assignee"], self._submit_ops(task, people))
        assert done[0]["row"]["kind"] == "evidence"
        assert done[1]["row"]["submitted_at"] is not None
        audited = stack.sql(
            "SELECT action, actor_id FROM audit_log WHERE target_table = 'tasks' "
            f"AND target_id = {stack.q(task)} ORDER BY id DESC LIMIT 1"
        )[0]
        assert audited == {"action": "task.submitted", "actor_id": people["assignee"]}

    def test_a_refused_task_write_keeps_no_note(self, stack, people):
        # No outcome: `tasks_submitted` refuses the second op, and the first
        # goes with it.
        task = _task(stack, people["creator"], people["assignee"])
        _refused(
            stack, _apply_sql(stack, people["assignee"], self._submit_ops(task, people)), "23514"
        )
        rows = stack.sql(f"SELECT id FROM task_comments WHERE task_id = {stack.q(task)}")
        assert rows == []

    def test_approving_must_clear_the_submission(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"], outcome=OUTCOME)
        _apply(stack, people["assignee"], self._submit_ops(task, people))
        done = {"status": "done", "completed_at": AT}
        _refused(stack, _apply_sql(stack, people["creator"], [_update(task, done)]), "23514")
        cleared = {**done, "submitted_at": None}
        row = _apply(stack, people["creator"], [_update(task, cleared, action="task.approved")])[0][
            "row"
        ]
        assert (row["status"], row["submitted_at"]) == ("done", None)

    def test_a_sent_back_note(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"], outcome=OUTCOME)
        row = _apply(stack, people["creator"], [_note(task, people["creator"], "sent_back")])[0]
        assert row["row"]["kind"] == "sent_back"

    def test_another_kind_of_comment_is_refused(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"])
        op = _note(task, people["creator"], "verdict")
        _refused(stack, _apply_sql(stack, people["creator"], [op]), "23514")


class TestWidenedLists:
    """Data-model §3."""

    @pytest.mark.parametrize("event", ["submitted", "approved", "sent_back"])
    def test_the_three_new_message_events(self, stack, people, event):
        task = _task(stack, people["creator"], people["assignee"])
        rows = stack.sql(
            "INSERT INTO task_notice_sends (task_id, event, recipient_id, occurred_at) "
            f"VALUES ({stack.q(task)}, {stack.q(event)}, {stack.q(people['creator'])}, now()) "
            "RETURNING id"
        )
        assert len(rows) == 1

    def test_an_unknown_event_is_still_refused(self, stack, people):
        task = _task(stack, people["creator"], people["assignee"])
        _refused(
            stack,
            "INSERT INTO task_notice_sends (task_id, event, recipient_id, occurred_at) "
            f"VALUES ({stack.q(task)}, 'nudged', {stack.q(people['creator'])}, now())",
            "23514",
        )

    def test_a_level_runs_0_to_5(self, stack, make_profile):
        person = make_profile()
        stack.sql(f"UPDATE profiles SET tasks_level = 5 WHERE id = {stack.q(person)}")
        _refused(
            stack, f"UPDATE profiles SET tasks_level = 6 WHERE id = {stack.q(person)}", "23514"
        )

    def test_nobody_is_at_level_5_after_the_migration(self, stack):
        """FR-AGT-ROLL-01 — the migration switches nothing on. Checked on the
        default; a profile's level is set only by an admin."""
        row = stack.sql("SELECT value FROM app_settings WHERE key = 'tasks_default_level'")[0]
        assert int(row["value"]) < 5
