"""Who a message names — spec 012 S2: FR-AGT-MSG-04, D16; contracts §7.7;
plan §12.4.4.

Each sign-off and delegation message names the person who acted, fixed when
the job is queued (`by`), not whoever wrote the task last when the job runs.
A job queued before S2 carries no `by` and names whom S1 named.

Jobs are held here (`notices.enqueue` recorded) and run later through the
real `notices.send`, with `notify.deliver` recorded by `TaskWorld`.

Acceptance criteria (spec §13, S2):
- "Each sign-off and delegation message names the person who acted, even
  when someone else edits the task before the message is sent" —
  TestFixedAtEnqueue.
"""

from __future__ import annotations

import pytest
from tasks_fake import ID, TaskWorld
from test_task_signoff_routes import NOTE, _asked, _ok

from app.domain.tasks import agent
from app.services.tasks import notices


@pytest.fixture
def world(monkeypatch) -> TaskWorld:
    w = TaskWorld(monkeypatch)
    w.fake.profiles[ID["creator"]]["tasks_level"] = 5
    w.fake.profiles[ID["owner"]]["tasks_level"] = 5
    w.jobs = []
    monkeypatch.setattr(notices, "enqueue", lambda *args, **kwargs: w.jobs.append((args, kwargs)))
    return w


def _run(world: TaskWorld, event: str) -> list[str]:
    for args, kwargs in [j for j in world.jobs if j[0][1] == event]:
        notices.send(*args, **kwargs)
    return [m.subject for m in world.messages]


class TestFixedAtEnqueue:
    def test_an_edit_by_someone_else_still_names_the_submitter(self, world):
        task = _asked(world)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        # Chitra edits the task before the job runs: she is now its last writer.
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"priority": "high"}))
        assert world.tasks[task["id"]]["updated_by"] == ID["creator"]
        assert _run(world, "submitted") == ["Arun Assignee submitted your task for sign-off"]

    def test_a_reassignment_still_names_the_assigner(self, world):
        task = world.add("creator", assignee_id="assignee")
        [first] = [j for j in world.jobs if j[0][1] == "assigned"]
        # Before Arun's job runs, he passes the task to Deepika and she passes
        # it back: Arun is its assignee again, and Deepika its assigner now.
        _ok(world.call("assignee", "PATCH", f"/{task['id']}", json={"assignee_id": ID["member"]}))
        _ok(world.call("member", "PATCH", f"/{task['id']}", json={"assignee_id": ID["assignee"]}))
        assert world.tasks[task["id"]]["assigned_by"] == ID["member"]
        notices.send(*first[0], **first[1])
        assert [m.subject for m in world.messages] == ["Chitra Creator assigned you a task"]

    def test_approved_and_sent_back_name_the_requester(self, world):
        task = _asked(world)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        _ok(world.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "Again"}))
        world.tasks[task["id"]]["updated_by"] = ID["assignee"]
        assert _run(world, "sent_back") == ["Chitra Creator sent your task back"]

    def test_every_job_carries_an_id(self, world):
        task = _asked(world)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        by = {args[1]: kwargs.get("by") for args, kwargs in world.jobs}
        assert by == {
            "assigned": ID["creator"],
            "submitted": ID["assignee"],
            "approved": ID["creator"],
        }

    def test_the_agent_is_named_as_the_task_agent(self, world):
        task = _asked(world)
        notices.send(
            task["id"], "approved", ID["assignee"], "2026-10-20T06:30:00+00:00", agent.AGENT
        )
        assert [m.subject for m in world.messages] == ["The task agent approved your task"]


class TestOldJobs:
    """A job queued before S2 has no `by`."""

    def test_submitted_names_the_last_writer(self, world):
        task = _asked(world)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        [(args, _)] = [j for j in world.jobs if j[0][1] == "submitted"]
        notices.send(*args)
        assert [m.subject for m in world.messages] == [
            "Arun Assignee submitted your task for sign-off"
        ]

    def test_assigned_names_the_assigner(self, world):
        task = world.add("creator", assignee_id="assignee")
        [(args, _)] = [j for j in world.jobs if j[0][1] == "assigned"]
        notices.send(*args)
        assert [m.subject for m in world.messages] == ["Chitra Creator assigned you a task"]
        assert task["id"] == args[0]

    def test_the_job_takes_no_by(self, world):
        from app.tasks import task_jobs

        _asked(world)
        [(args, _)] = [j for j in world.jobs if j[0][1] == "assigned"]
        assert task_jobs.send_notice.run(*args)["sent"] is True
        assert [m.subject for m in world.messages] == ["Chitra Creator assigned you a task"]
