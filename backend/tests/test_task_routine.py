"""Routine, through the routes — spec 012 S4: FR-AGT-AUTO-05, FR-AGT-AUTO-04
(history); contracts §9.1 to §9.3; plan §14.4.

Chitra (level 5) asks; Arun (level 1) does. "Routine" is a switch on a task
with an outcome that only its requester changes: turning it on needs level
5, `tasks_agent_approvals` on and an outcome, on a task whose outcome could
change now; turning it off is allowed at any level and any time; removing the
outcome turns it off; the next occurrence of a recurring task copies it.
The history names each entry's actor kind, so the web can say "Task agent".
"""

from __future__ import annotations

import inspect

import pytest
from tasks_fake import ID, TaskWorld
from test_task_signoff_routes import CRITERIA, NOTE, OUTCOME, _asked, _detail, _ok

from app.domain.tasks import outcomes
from app.mcp import tasks as tools

APPROVING = outcomes.Switches(followups=True, ai=True, approvals=True)


@pytest.fixture
def world(monkeypatch) -> TaskWorld:
    w = TaskWorld(monkeypatch)
    w.fake.profiles[ID["creator"]]["tasks_level"] = 5
    w.fake.tasks.agent_switches = APPROVING
    return w


def _patch(world: TaskWorld, who: str, task: dict, **body):
    return world.call(who, "PATCH", f"/{task['id']}", json=body)


class TestTurningItOn:
    def test_the_requester_marks_it_routine(self, world):
        out = _ok(_patch(world, "creator", _asked(world), routine=True))
        assert out["sign_off"]["routine"] is True
        assert out["sign_off"]["may"]["set_routine"] is True
        assert world.tasks[out["id"]]["routine"] is True

    def test_with_the_outcome_in_the_same_change(self, world):
        task = world.add("creator", assignee_id="assignee")
        out = _ok(_patch(world, "creator", task, outcome=OUTCOME, routine=True))
        assert (out["outcome"], out["sign_off"]["routine"]) == (OUTCOME, True)

    def test_off_by_default_and_null_changes_nothing(self, world):
        task = _asked(world)
        assert task["sign_off"]["routine"] is False
        out = _ok(_patch(world, "creator", task, routine=None, priority="low"))
        assert world.tasks[out["id"]]["routine"] is False

    def test_the_switch_off(self, world):
        world.fake.tasks.agent_switches = outcomes.Switches(followups=True, ai=True)
        task = _asked(world)
        assert _detail(_patch(world, "creator", task, routine=True)) == (
            403,
            "The agent's approvals are not switched on.",
        )
        assert task["sign_off"]["may"]["set_routine"] is False

    def test_without_an_outcome(self, world):
        task = world.add("creator", assignee_id="assignee")
        assert _detail(_patch(world, "creator", task, routine=True)) == (
            422,
            "Give this task an outcome before marking it routine.",
        )

    def test_removing_the_outcome_while_turning_it_on(self, world):
        task = _asked(world)
        assert _detail(_patch(world, "creator", task, outcome=None, routine=True)) == (
            422,
            "Give this task an outcome before marking it routine.",
        )

    def test_below_level_5(self, world):
        task = _asked(world)
        world.fake.profiles[ID["creator"]]["tasks_level"] = 4
        assert _detail(_patch(world, "creator", task, routine=True)) == (
            403,
            "Outcomes are not switched on for you yet.",
        )

    def test_not_the_requester(self, world):
        task = _asked(world)
        assert _detail(_patch(world, "assignee", task, routine=True)) == (
            403,
            "Only the person who asked for this task can set its outcome.",
        )
        assert world.tasks[task["id"]]["routine"] is False

    def test_a_crm_task(self, world):
        task = world.add("creator", links=[world.link(world.acme, "company")])
        assert _detail(_patch(world, "creator", task, routine=True)) == (
            422,
            "A CRM task cannot carry an outcome yet.",
        )

    def test_a_submitted_task(self, world):
        task = _asked(world)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        assert _detail(_patch(world, "creator", task, routine=True)) == (
            422,
            "Send this task back before changing its outcome.",
        )

    def test_a_closed_task(self, world):
        task = _asked(world)
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        assert _detail(_patch(world, "creator", task, routine=True)) == (
            422,
            "This task is closed.",
        )


class TestTurningItOff:
    @pytest.fixture
    def routine(self, world) -> dict:
        return _ok(_patch(world, "creator", _asked(world), routine=True))

    def test_at_any_level_with_the_switch_off(self, world, routine):
        world.fake.profiles[ID["creator"]]["tasks_level"] = 1
        world.fake.tasks.agent_switches = outcomes.OFF
        out = _ok(_patch(world, "creator", routine, routine=False))
        assert out["sign_off"]["routine"] is False

    def test_while_submitted(self, world, routine):
        _ok(world.call("assignee", "POST", f"/{routine['id']}/submit", json=NOTE))
        assert world.tasks[routine["id"]]["routine"] is True
        seen = _ok(world.call("creator", "GET", f"/{routine['id']}"))
        assert seen["sign_off"]["may"]["set_routine"] is True
        _ok(_patch(world, "creator", routine, routine=False))
        assert world.tasks[routine["id"]]["routine"] is False

    def test_still_only_the_requester(self, world, routine):
        assert _detail(_patch(world, "assignee", routine, routine=False))[0] == 403
        assert world.tasks[routine["id"]]["routine"] is True

    def test_removing_the_outcome_turns_it_off(self, world, routine):
        out = _ok(_patch(world, "creator", routine, outcome=None))
        assert (out["outcome"], out["criteria"], out["sign_off"]["routine"]) == (None, [], False)
        assert world.tasks[routine["id"]]["routine"] is False

    def test_the_assignee_sees_it_but_may_not_set_it(self, world, routine):
        seen = _ok(world.call("assignee", "GET", f"/{routine['id']}"))
        assert (seen["sign_off"]["routine"], seen["sign_off"]["may"]["set_routine"]) == (
            True,
            False,
        )


class TestRecurring:
    def test_the_next_occurrence_copies_it(self, world):
        task = _asked(world, due_on="2026-10-20")
        _ok(_patch(world, "creator", task, recurrence="FREQ=DAILY", routine=True))
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        series = world.tasks[task["id"]]["series_id"]
        [following] = [
            t
            for t in world.tasks.values()
            if t.get("series_id") == series and t["id"] != task["id"]
        ]
        assert (following["outcome"], following["criteria"]) == (OUTCOME, CRITERIA)
        assert following["routine"] is True


class TestHistory:
    def test_each_entry_names_its_actor_kind(self, world):
        task = _ok(_patch(world, "creator", _asked(world), routine=True))
        history = _ok(world.call("creator", "GET", f"/{task['id']}"))["history"]
        assert history and {h["actor_kind"] for h in history} == {"user"}


class TestTool:
    def test_task_update_says_routine(self):
        doc = inspect.getdoc(tools.task_update) or ""
        assert "routine" in doc and "only the person who asked for it" in doc
