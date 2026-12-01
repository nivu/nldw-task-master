"""The agent decides, in the real database — spec 012 S4: FR-AGT-AUTO-01,
-02, -04, -05, FR-AGT-CHG-06, FR-AGT-ROLL-03, NFR-AGT-06; data-model §10;
plan §14.1, §14.5, risks S4-R6, S4-R7; migration 080.

What only Postgres can prove: the audit takes the actor kind `agent`;
080's `task_apply` lets an `agent` write exactly an approval of a task its
requester created (status to done, and only the columns `complete_task`
writes), a series' next occurrence and that occurrence's links by `$ref:`,
and nothing else; the approval written by the real service
(`service.approve_as_agent`) fits that, linked and recurring included;
`tasks.routine` needs an outcome; a goal's proposals are marked one by one
and the goal closes only once every one is handled, one queued per person;
`task_agent_claim` marks the verdicts it reports; `task_goals` and the two
goal functions are closed to the browser; the setting is off. The store's
S4 requests run here too, so their PostgREST syntax is proved.
"""

from __future__ import annotations

import json
import uuid

import pytest
from supabase import create_client

from app.api.deps import CurrentUser
from app.domain.tasks import service
from app.domain.tasks.service import TaskActor
from app.services import supabase as db
from app.services.tasks import notices, store

pytestmark = pytest.mark.db

OUTCOME = "The bank feed is reconciled"
AT = "2026-10-20T06:30:00+00:00"
SYSTEM = {"kind": "system", "user_id": None, "channel": None, "workspace_id": None}
FUNCTIONS = (
    "task_goal_mark(uuid, integer, boolean)",
    "task_goal_finish(uuid)",
    "task_apply(jsonb, jsonb)",
    "task_agent_claim(uuid, date, jsonb, jsonb)",
)
#: What an approval writes (`complete_task`'s values, plan §14.5).
APPROVAL = {
    "status": "done",
    "completed_at": AT,
    "submitted_at": None,
    "waiting_on_id": None,
    "waiting_on_text": None,
}


def _j(stack, value) -> str:
    return f"{stack.q(json.dumps(value))}::jsonb"


def _apply_sql(stack, user: str | None, ops: list[dict], kind: str = "user") -> str:
    actor = {"user_id": user, "kind": kind, "channel": "web" if kind == "user" else None}
    return f"SELECT task_apply({_j(stack, actor)}, {_j(stack, ops)}) AS r"


def _apply(stack, user: str | None, ops: list[dict], kind: str = "user") -> list[dict]:
    return stack.sql(_apply_sql(stack, user, ops, kind))[0]["r"]


def _as_agent(stack, user: str, ops: list[dict]) -> list[dict]:
    return _apply(stack, user, ops, "agent")


def _refused(stack, query: str, code: str) -> str:
    with pytest.raises(stack.SqlError) as raised:
        stack.sql(query)
    assert raised.value.code == code, raised.value.message
    return raised.value.message


def _agent_refused(stack, user: str, ops: list[dict]) -> None:
    assert _refused(stack, _apply_sql(stack, user, ops, "agent"), "CRM04") == "No such task."


def _row(stack, table: str, row_id: str) -> dict | None:
    rows = stack.sql(f"SELECT * FROM {table} WHERE id = {stack.q(row_id)}")
    return rows[0] if rows else None


def _update(task: str, values: dict, action: str | None = None) -> dict:
    op = {"op": "update", "table": "tasks", "id": task, "values": values}
    if action:
        op["action"] = action
    return op


def _submitted(stack, creator: str, assignee: str, **values) -> str:
    """The creator's task for the assignee with an outcome, submitted."""
    row = {
        "title": "Reconcile the bank feed",
        "assignee_id": assignee,
        "bucket": "later",
        "outcome": OUTCOME,
        **values,
    }
    task = _apply(stack, creator, [{"op": "insert", "table": "tasks", "values": row}])[0]["id"]
    _apply(
        stack,
        assignee,
        [
            _update(
                task,
                {
                    "status": "waiting",
                    "waiting_on_id": creator,
                    "waiting_on_text": "Creator",
                    "submitted_at": AT,
                    "accepted_at": AT,
                },
            )
        ],
    )
    return task


def _project(stack) -> str:
    name = f"Agent db {uuid.uuid4().hex[:8]}"
    return stack.sql(f"INSERT INTO projects (name) VALUES ({stack.q(name)}) RETURNING id")[0]["id"]


def _project_link(task: str, project: str) -> dict:
    return {
        "op": "insert",
        "table": "task_links",
        "values": {
            "task_id": task,
            "record_type": "tva_project",
            "record_id": project,
            "project_id": project,
        },
    }


def _next(stack, task: str, creator: str, due_on: str = "2026-10-23") -> dict:
    row = _row(stack, "tasks", task)
    return {
        "op": "insert",
        "table": "tasks",
        "ref": "next",
        "values": {
            "title": row["title"],
            "assignee_id": row["assignee_id"],
            "bucket": "later",
            "due_on": due_on,
            "recurrence": "FREQ=DAILY",
            "series_id": row["series_id"],
            "outcome": row["outcome"],
            "created_by": creator,
        },
    }


def _recurring(stack, creator: str, assignee: str) -> str:
    task = _submitted(stack, creator, assignee, due_on="2026-10-22")
    _apply(stack, creator, [_update(task, {"recurrence": "FREQ=DAILY", "series_id": task})])
    return task


def _crm_task(stack, user: str) -> str:
    """A CRM task, with one company link, that `user` created."""
    key = f"t{uuid.uuid4().hex[:12]}"
    ws = stack.sql(
        f"SELECT set_config('crm.actor', {_j(stack, SYSTEM)}::text, true); "
        "INSERT INTO crm_workspaces (key, name) "
        f"VALUES ({stack.q(key)}, {stack.q('Test ' + key)}) RETURNING id"
    )[-1]["id"]
    stack.sql(
        f"SELECT set_config('crm.actor', {_j(stack, SYSTEM)}::text, true); "
        "INSERT INTO crm_memberships (workspace_id, user_id, role) "
        f"VALUES ({stack.q(ws)}, {stack.q(user)}, 'member')"
    )
    crm = {"user_id": user, "kind": "user", "channel": "web", "workspace_id": ws}
    company = stack.sql(
        f"SELECT crm_apply({_j(stack, crm)}, "
        + _j(
            stack,
            [
                {
                    "op": "insert",
                    "table": "crm_companies",
                    "values": {"name": "Acme", "owner_id": user},
                }
            ],
        )
        + ") AS r"
    )[0]["r"][0]["id"]
    ops = [
        {
            "op": "insert",
            "table": "tasks",
            "ref": "t",
            "values": {"title": "Call", "assignee_id": user, "bucket": "later"},
        },
        {
            "op": "insert",
            "table": "task_links",
            "values": {"task_id": "$ref:t", "record_type": "company", "record_id": company},
        },
    ]
    return stack.sql(f"SELECT crm_apply({_j(stack, crm)}, {_j(stack, ops)}) AS r")[0]["r"][0]["id"]


@pytest.fixture
def people(make_profile) -> dict[str, str]:
    return {name: make_profile(keep=True) for name in ("creator", "assignee", "other")}


@pytest.fixture
def local(stack, monkeypatch) -> None:
    monkeypatch.setattr(db, "supabase", create_client(stack.url, stack.service_key))


# ---------------------------------------------------------------------------
# The `agent` actor — data-model §10.2
# ---------------------------------------------------------------------------


class TestAgentKind:
    def test_the_approval_by_the_requester_as_the_agent(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        [done] = _as_agent(
            stack, people["creator"], [_update(task, APPROVAL, "task.auto_approved")]
        )
        assert (done["row"]["status"], done["row"]["updated_by"]) == ("done", people["creator"])
        [audit] = stack.sql(
            "SELECT actor_id, actor_label, channel, action FROM audit_log "
            f"WHERE target_table = 'tasks' AND target_id = {stack.q(task)} "
            "AND action = 'task.auto_approved'"
        )
        assert audit == {
            "actor_id": people["creator"],
            "actor_label": "agent",
            "channel": None,
            "action": "task.auto_approved",
        }

    def test_the_audit_takes_agent_and_still_refuses_another_label(self, stack, people):
        check = stack.sql(
            "SELECT pg_get_constraintdef(oid) AS def FROM pg_constraint "
            "WHERE conname = 'audit_log_actor_label_check'"
        )[0]["def"]
        assert "'agent'" in check and "'robot'" not in check

    def test_an_agent_needs_a_user(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        message = _refused(
            stack, _apply_sql(stack, None, [_update(task, APPROVAL)], "agent"), "CRM22"
        )
        assert message == "A task change needs an actor."

    def test_another_persons_task(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        _agent_refused(stack, people["assignee"], [_update(task, APPROVAL)])
        _agent_refused(stack, people["other"], [_update(task, APPROVAL)])

    def test_a_crm_task(self, stack, people):
        task = _crm_task(stack, people["creator"])
        _agent_refused(stack, people["creator"], [_update(task, {"status": "done"})])

    def test_a_comment(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        values = {"task_id": task, "author_id": people["creator"], "body": "Approved."}
        _agent_refused(
            stack, people["creator"], [{"op": "insert", "table": "task_comments", "values": values}]
        )

    def test_a_plain_insert(self, stack, people):
        row = {"title": "New", "assignee_id": people["assignee"], "bucket": "later"}
        _agent_refused(
            stack, people["creator"], [{"op": "insert", "table": "tasks", "values": row}]
        )

    def test_a_soft_delete(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        _agent_refused(
            stack, people["creator"], [{"op": "soft_delete", "table": "tasks", "id": task}]
        )

    def test_an_update_that_does_not_close_it(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        _agent_refused(stack, people["creator"], [_update(task, {"status": "open"})])

    @pytest.mark.parametrize(
        "column", ["assignee_id", "outcome", "criteria", "routine", "follow", "deleted_at"]
    )
    def test_an_approval_touching_another_column(self, stack, people, column):
        task = _submitted(stack, people["creator"], people["assignee"])
        extra = {
            "assignee_id": people["other"],
            "outcome": "Something else",
            "criteria": ["A check"],
            "routine": False,
            "follow": False,
            "deleted_at": AT,
        }[column]
        _agent_refused(stack, people["creator"], [_update(task, {**APPROVAL, column: extra})])
        assert _row(stack, "tasks", task)["status"] == "waiting"

    def test_the_series_next_occurrence_and_its_project_link(self, stack, people):
        task = _recurring(stack, people["creator"], people["assignee"])
        project = _project(stack)
        _apply(stack, people["creator"], [_project_link(task, project)])
        link = _project_link("$ref:next", project)
        done = _as_agent(
            stack,
            people["creator"],
            [
                _update(task, {**APPROVAL, "recurrence_spawned": True}, "task.auto_approved"),
                _next(stack, task, people["creator"]),
                link,
            ],
        )
        following = done[1]["row"]
        assert (following["created_by"], following["series_id"]) == (people["creator"], task)
        assert done[2]["row"]["task_id"] == following["id"]

    def test_a_link_to_an_existing_task_is_refused(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        _agent_refused(stack, people["creator"], [_project_link(task, _project(stack))])

    def test_a_next_occurrence_of_another_series_creator(self, stack, people):
        task = _recurring(stack, people["other"], people["assignee"])
        _agent_refused(stack, people["creator"], [_next(stack, task, people["other"])])

    def test_a_person_still_writes_as_before(self, stack, people):
        """S4-R6: 053's permission for the kind `user` is unchanged."""
        task = _submitted(stack, people["creator"], people["assignee"])
        op = _update(task, {"priority": "high"})
        assert _apply(stack, people["assignee"], [op])[0]["row"]["priority"] == "high"
        _refused(stack, _apply_sql(stack, people["other"], [op]), "CRM04")


class TestTheServiceApproval:
    """S4-R7: what `service.approve_as_agent` writes is what 080 allows."""

    @pytest.fixture
    def told(self, monkeypatch) -> list:
        sent: list = []
        monkeypatch.setattr(notices, "enqueue", lambda *a, **k: sent.append((a, k)))
        return sent

    def _actor(self, user: str) -> TaskActor:
        return TaskActor(user=CurrentUser(db.get_profile(user)), kind="agent")

    def test_a_submitted_task(self, stack, people, local, told):
        task = _submitted(stack, people["creator"], people["assignee"])
        stored = _row(stack, "tasks", task)
        out = service.approve_as_agent(
            self._actor(people["creator"]), task, expect_updated_at=str(stored["updated_at"])
        )
        assert out["status"] == "done"
        [(args, kwargs)] = told
        assert (args[1], args[2], kwargs) == ("approved", people["assignee"], {"by": "agent"})

    def test_a_recurring_task_with_a_project_link(self, stack, people, local, told):
        task = _recurring(stack, people["creator"], people["assignee"])
        project = _project(stack)
        _apply(stack, people["creator"], [_project_link(task, project)])
        stored = _row(stack, "tasks", task)
        service.approve_as_agent(
            self._actor(people["creator"]), task, expect_updated_at=str(stored["updated_at"])
        )
        [following] = stack.sql(
            f"SELECT id, created_by, status FROM tasks WHERE series_id = {stack.q(task)} "
            f"AND id <> {stack.q(task)}"
        )
        assert (following["created_by"], following["status"]) == (people["creator"], "open")
        [link] = stack.sql(
            f"SELECT record_id FROM task_links WHERE task_id = {stack.q(following['id'])}"
        )
        assert link["record_id"] == project

    def test_a_task_changed_since_the_reading(self, stack, people, local, told):
        task = _submitted(stack, people["creator"], people["assignee"])
        with pytest.raises(Exception) as raised:
            service.approve_as_agent(
                self._actor(people["creator"]), task, expect_updated_at="2026-01-01T00:00:00+00:00"
            )
        assert getattr(raised.value, "status", None) == 409
        assert _row(stack, "tasks", task)["status"] == "waiting" and told == []


# ---------------------------------------------------------------------------
# tasks.routine — data-model §10.1
# ---------------------------------------------------------------------------


class TestRoutineCheck:
    def test_off_by_default_and_not_null(self, stack):
        row = stack.sql(
            "SELECT column_default, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'tasks' AND column_name = 'routine'"
        )[0]
        assert row == {"column_default": "false", "is_nullable": "NO"}

    def test_written_by_task_apply_on_a_task_with_an_outcome(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        op = _update(task, {"routine": True})
        assert _apply(stack, people["creator"], [op])[0]["row"]["routine"] is True

    def test_routine_needs_an_outcome(self, stack, people):
        row = {"title": "Plain", "assignee_id": people["assignee"], "bucket": "later"}
        task = _apply(stack, people["creator"], [{"op": "insert", "table": "tasks", "values": row}])
        message = _refused(
            stack,
            _apply_sql(stack, people["creator"], [_update(task[0]["id"], {"routine": True})]),
            "23514",
        )
        assert "tasks_routine_needs_outcome" in message

    def test_the_outcome_cannot_go_while_it_is_routine(self, stack, people):
        task = _submitted(stack, people["creator"], people["assignee"])
        _apply(stack, people["creator"], [_update(task, {"routine": True})])
        _refused(
            stack,
            _apply_sql(stack, people["creator"], [_update(task, {"outcome": None})]),
            "23514",
        )


# ---------------------------------------------------------------------------
# task_goals and its two functions — data-model §10.4
# ---------------------------------------------------------------------------


def _goal(stack, user: str, status: str = "queued", candidates: int = 2) -> str:
    goal = stack.sql(
        "INSERT INTO task_goals (user_id, goal) "
        f"VALUES ({stack.q(user)}, 'Launch the cohort') RETURNING id"
    )[0]["id"]
    if status != "queued":
        rows = [
            {
                "index": n,
                "title": f"Step {n}",
                "outcome": "Done",
                "criteria": [],
                "assignee_id": None,
                "handled": False,
            }
            for n in range(candidates)
        ]
        stack.sql(
            f"UPDATE task_goals SET status = {stack.q(status)}, candidates = {_j(stack, rows)}, "
            f"finished_at = now() WHERE id = {stack.q(goal)}"
        )
    return goal


def _mark(stack, goal: str, index: int, handled: bool) -> bool:
    return stack.sql(
        f"SELECT task_goal_mark({stack.q(goal)}, {index}, {str(handled).lower()}) AS r"
    )[0]["r"]


def _finish(stack, goal: str) -> bool:
    return stack.sql(f"SELECT task_goal_finish({stack.q(goal)}) AS r")[0]["r"]


class TestGoals:
    def test_a_proposal_is_marked_once(self, stack, people):
        goal = _goal(stack, people["creator"], "ready")
        assert _mark(stack, goal, 0, True) is True
        assert _mark(stack, goal, 0, True) is False
        handled = [c["handled"] for c in _row(stack, "task_goals", goal)["candidates"]]
        assert handled == [True, False]

    def test_a_mark_is_undone_after_a_refused_create_of_the_last(self, stack, people):
        goal = _goal(stack, people["creator"], "ready")
        _mark(stack, goal, 0, True)
        _finish(stack, goal)
        assert _mark(stack, goal, 1, True) is True
        assert _mark(stack, goal, 1, False) is True
        row = _row(stack, "task_goals", goal)
        assert (row["status"], row["candidates"][1]["handled"]) == ("ready", False)

    def test_not_while_queued_or_for_no_such_proposal(self, stack, people):
        assert _mark(stack, _goal(stack, people["creator"]), 0, True) is False
        assert _mark(stack, _goal(stack, people["other"], "ready"), 7, True) is False

    def test_it_closes_and_clears_only_when_all_are_handled(self, stack, people):
        goal = _goal(stack, people["creator"], "ready")
        _mark(stack, goal, 0, True)
        assert _finish(stack, goal) is False
        assert _row(stack, "task_goals", goal)["goal"] == "Launch the cohort"
        _mark(stack, goal, 1, True)
        assert _finish(stack, goal) is True
        row = _row(stack, "task_goals", goal)
        assert (row["status"], row["goal"], row["candidates"]) == ("closed", None, None)
        assert _finish(stack, goal) is False

    def test_one_queued_goal_per_person(self, stack, people):
        first = _goal(stack, people["creator"])
        message = _refused(
            stack,
            "INSERT INTO task_goals (user_id, goal) "
            f"VALUES ({stack.q(people['creator'])}, 'Another')",
            "23505",
        )
        assert "task_goals_one_queued" in message
        stack.sql(f"UPDATE task_goals SET status = 'ready' WHERE id = {stack.q(first)}")
        assert _goal(stack, people["creator"])
        assert _goal(stack, people["other"])

    @pytest.mark.parametrize(
        ("assignment", "constraint"),
        [
            ("status = 'running'", "task_goals_status_check"),
            ("goal = '   '", "task_goals_goal_check"),
            ("goal = repeat('g', 1001)", "task_goals_goal_check"),
            ("candidates = '{}'::jsonb", "task_goals_candidates_check"),
            (
                "candidates = (SELECT jsonb_agg(n) FROM generate_series(1, 9) n)",
                "task_goals_candidates_check",
            ),
            ("error_public = repeat('e', 501)", "task_goals_error_public_check"),
        ],
    )
    def test_the_checks(self, stack, people, assignment, constraint):
        goal = _goal(stack, people["creator"])
        message = _refused(
            stack, f"UPDATE task_goals SET {assignment} WHERE id = {stack.q(goal)}", "23514"
        )
        assert constraint in message

    def test_the_store(self, stack, people, local):
        made = store.create_goal(people["creator"], "Launch the cohort")
        assert made["status"] == "queued"
        assert store.create_goal(people["creator"], "Another") is None
        store.finish_goal(
            made["id"],
            {
                "status": "ready",
                "candidates": [
                    {
                        "index": 0,
                        "title": "Step",
                        "outcome": "Done",
                        "criteria": [],
                        "assignee_id": None,
                        "handled": False,
                    }
                ],
                "finished_at": AT,
            },
        )
        assert store.get_goal(made["id"])["status"] == "ready"
        assert store.mark_goal_candidate(made["id"], 0, True) is True
        assert store.close_goal(made["id"]) is True
        assert store.get_goal(made["id"])["status"] == "closed"
        assert store.delete_goals_before("2999-01-01T00:00:00+00:00") >= 1
        assert store.get_goal(made["id"]) is None

    def test_the_store_fails_a_late_goal(self, stack, people, local):
        made = store.create_goal(people["creator"], "Launch the cohort")
        assert store.expire_queued("2999-01-01T00:00:00+00:00")["goals"] >= 1
        row = store.get_goal(made["id"])
        assert (row["status"], row["error_public"]) == ("failed", "Claude did not answer in time.")


# ---------------------------------------------------------------------------
# task_verdicts and task_agent_claim — data-model §10.3, §10.5
# ---------------------------------------------------------------------------


def _verdict(stack, task: str) -> str:
    return stack.sql(
        "INSERT INTO task_verdicts (task_id, submitted_at, task_updated_at, approved_at) "
        f"VALUES ({stack.q(task)}, {stack.q(AT)}, now(), now()) RETURNING id"
    )[0]["id"]


def _claim(stack, person: str, day: str, verdicts: list[str]):
    told = {"followups": [], "verdicts": verdicts}
    return stack.sql(
        f"SELECT task_agent_claim({stack.q(person)}, {stack.q(day)}::date, "
        f"'[]'::jsonb, {_j(stack, told)}) AS r"
    )[0]["r"]


class TestClaimTellsVerdicts:
    def test_the_claim_marks_the_verdicts_it_reports_once(self, stack, people):
        verdict = _verdict(stack, _submitted(stack, people["creator"], people["assignee"]))
        first = _claim(stack, people["creator"], "2026-10-20", [verdict])
        assert _row(stack, "task_verdicts", verdict)["told_send_id"] == first["send_id"]
        _claim(stack, people["creator"], "2026-10-21", [verdict])
        assert _row(stack, "task_verdicts", verdict)["told_send_id"] == first["send_id"]

    def test_a_released_day_clears_it(self, stack, people):
        verdict = _verdict(stack, _submitted(stack, people["creator"], people["assignee"]))
        send = _claim(stack, people["creator"], "2026-10-20", [verdict])["send_id"]
        stack.sql(f"DELETE FROM task_agent_sends WHERE id = {stack.q(send)}")
        assert _row(stack, "task_verdicts", verdict)["told_send_id"] is None

    def test_the_store(self, stack, people, local):
        task = _submitted(stack, people["creator"], people["assignee"])
        verdict = stack.sql(
            "INSERT INTO task_verdicts (task_id, submitted_at, task_updated_at) "
            f"VALUES ({stack.q(task)}, {stack.q(AT)}, now()) RETURNING id"
        )[0]["id"]
        store.mark_verdict_approved(verdict, AT)
        untold = [v for v in store.untold_agent_approvals() if v["id"] == verdict]
        assert untold[0]["task"] == {
            "id": task,
            "title": "Reconcile the bank feed",
            "created_by": people["creator"],
            "assignee_id": people["assignee"],
            "deleted_at": None,
        }
        store.claim_agent_send(
            people["creator"], "2026-10-20", [], {"followups": [], "verdicts": [verdict]}
        )
        assert not [v for v in store.untold_agent_approvals() if v["id"] == verdict]

    def test_the_store_leaves_out_a_task_in_the_trash(self, stack, people, local):
        task = _submitted(stack, people["creator"], people["assignee"])
        verdict = _verdict(stack, task)
        assert [v for v in store.untold_agent_approvals() if v["id"] == verdict]
        _apply(stack, people["creator"], [{"op": "soft_delete", "table": "tasks", "id": task}])
        assert not [v for v in store.untold_agent_approvals() if v["id"] == verdict]

    def test_approved_since_lists_outcomes_never_ones_kept(self, stack, people, local):
        shared = _submitted(stack, people["creator"], people["assignee"])
        _apply(stack, people["creator"], [_update(shared, APPROVAL)])
        row = {
            "title": "Mine",
            "assignee_id": people["creator"],
            "bucket": "later",
            "outcome": OUTCOME,
            "status": "done",
            "completed_at": AT,
        }
        kept = _apply(stack, people["creator"], [{"op": "insert", "table": "tasks", "values": row}])
        ids = {r["id"] for r in store.approved_since("2026-10-01T00:00:00+00:00")}
        assert shared in ids and kept[0]["id"] not in ids
        assert shared not in {r["id"] for r in store.approved_since("2026-11-01T00:00:00+00:00")}


# ---------------------------------------------------------------------------
# NFR-AGT-06, FR-AGT-ROLL-03
# ---------------------------------------------------------------------------


class TestLockdown:
    def test_rls_on_and_no_browser_privilege(self, stack):
        row = stack.sql(
            "SELECT relrowsecurity FROM pg_class WHERE oid = 'public.task_goals'::regclass"
        )[0]
        assert row["relrowsecurity"] is True
        for role in ("anon", "authenticated"):
            privileges = " OR ".join(
                f"has_table_privilege({stack.q(role)}, 'public.task_goals', '{p}')"
                for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
            )
            assert stack.sql(f"SELECT {privileges} AS any")[0]["any"] is False, role

    @pytest.mark.parametrize("function", FUNCTIONS)
    def test_functions_for_the_service_role_only(self, stack, function):
        row = stack.sql(
            f"SELECT has_function_privilege('anon', 'public.{function}', 'EXECUTE') AS anon, "
            f"has_function_privilege('authenticated', 'public.{function}', 'EXECUTE') AS authed, "
            f"has_function_privilege('service_role', 'public.{function}', 'EXECUTE') AS service"
        )[0]
        assert row == {"anon": False, "authed": False, "service": True}


class TestSetting:
    def test_off(self, stack):
        row = stack.sql("SELECT value FROM app_settings WHERE key = 'tasks_agent_approvals'")[0]
        assert row["value"] is False
