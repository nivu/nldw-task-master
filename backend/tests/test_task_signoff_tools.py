"""Submit and Send back as tools — spec 012 S2: FR-AGT-FOL-09, D11; contracts
§7.6.

`task_submit` and `task_send_back` are each one call to the S1 routes, as
the token's owner, so they do what the web's Submit and Send back do, with
the same refusals. Chitra (level 5) asks; Arun (level 1) does.

Acceptance criteria (spec §13, S2):
- "`task_submit` and `task_send_back` do what the web's Submit and Send back
  do, with the same refusals" — every test here.
"""

from __future__ import annotations

import asyncio

import pytest
from tasks_fake import ID, TaskWorld
from test_task_signoff_routes import NOTE, Ctx, _asked, _ok

from app.domain.tasks import outcomes
from app.mcp import tasks as tools
from app.mcp.server import ToolError


@pytest.fixture
def world(monkeypatch) -> TaskWorld:
    w = TaskWorld(monkeypatch)
    w.fake.profiles[ID["creator"]]["tasks_level"] = 5
    return w


def _submit(who: str, task_id: str, note: str = NOTE["note"]) -> dict:
    return asyncio.run(tools.task_submit(Ctx(who), task_id, note))


def _send_back(who: str, task_id: str, note: str = "Add the date") -> dict:
    return asyncio.run(tools.task_send_back(Ctx(who), task_id, note))


def _refused(call, sentence: str) -> None:
    with pytest.raises(ToolError, match=sentence):
        asyncio.run(call)


class TestSubmit:
    def test_submits_as_the_web_does(self, world):
        task = _asked(world)
        out = _submit("assignee", task["id"])
        assert out["status"] == "waiting"
        assert out["sign_off"]["submitted_at"] is not None
        [note] = _ok(world.call("creator", "GET", f"/{task['id']}"))["sign_off_notes"]
        assert (note["kind"], note["body"]) == ("evidence", NOTE["note"])
        assert world.fake.tasks.applied[-1][0]["channel"] == "mcp"

    def test_only_the_assignee(self, world):
        task = _asked(world)
        _refused(
            tools.task_submit(Ctx("creator"), task["id"], "x"),
            "Only the person this task is assigned to can do that.",
        )

    def test_someone_who_cannot_see_it(self, world):
        task = _asked(world)
        _refused(tools.task_submit(Ctx("outsider"), task["id"], "x"), "No such task.")

    def test_a_task_with_no_outcome(self, world):
        task = world.add("creator", assignee_id="assignee")
        _refused(tools.task_submit(Ctx("assignee"), task["id"], "x"), outcomes.NO_SIGN_OFF)

    def test_twice(self, world):
        task = _asked(world)
        _submit("assignee", task["id"])
        _refused(tools.task_submit(Ctx("assignee"), task["id"], "x"), outcomes.ALREADY)

    def test_a_closed_task(self, world):
        task = _asked(world)
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"status": "cancelled"}))
        _refused(tools.task_submit(Ctx("assignee"), task["id"], "x"), outcomes.CLOSED)

    @pytest.mark.parametrize("note", ["", "x" * 2001])
    def test_the_note_is_1_to_2000_characters(self, world, note):
        task = _asked(world)
        with pytest.raises(ToolError):
            _submit("assignee", task["id"], note)
        assert world.tasks[task["id"]]["status"] == "open"

    def test_someone_without_tasks(self, world):
        task = _asked(world)
        _refused(
            tools.task_submit(Ctx("off"), task["id"], "x"),
            "Tasks are not switched on for you yet.",
        )


class TestSendBack:
    def test_sends_back_as_the_web_does(self, world):
        task = _asked(world)
        _submit("assignee", task["id"])
        out = _send_back("creator", task["id"])
        assert (out["status"], out["sign_off"]["submitted_at"]) == ("open", None)
        notes = _ok(world.call("assignee", "GET", f"/{task['id']}"))["sign_off_notes"]
        assert [n["kind"] for n in notes] == ["evidence", "sent_back"]

    def test_only_the_requester(self, world):
        task = _asked(world)
        _submit("assignee", task["id"])
        _refused(tools.task_send_back(Ctx("assignee"), task["id"], "x"), outcomes.REQUESTER_ONLY)

    def test_nothing_to_send_back(self, world):
        task = _asked(world)
        _refused(tools.task_send_back(Ctx("creator"), task["id"], "x"), outcomes.NOT_SUBMITTED)

    def test_someone_who_cannot_see_it(self, world):
        task = _asked(world)
        _submit("assignee", task["id"])
        _refused(tools.task_send_back(Ctx("outsider"), task["id"], "x"), "No such task.")
