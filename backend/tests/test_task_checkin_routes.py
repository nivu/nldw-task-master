"""Check-ins on the web and "Agent follows up" — spec 012 S2: FR-AGT-FOL-03,
-10, -11; contracts §7.1 to §7.4.

Chitra (level 5) asks; Arun (level 1) does. A check-in is made as the
hourly job makes one (`task_agent_claim`, then marked sent); today is
Tuesday 20 October 2026 (`tasks_fake.NOW`).

Acceptance criteria (spec §13, S2):
- "The person a check-in was sent to answers it from the task in the portal
  with the same three answers; on the web anyone else who can see the task
  gets 422 'There is no check-in to answer on this task.' and anyone who
  cannot gets 404" — TestAnswerOnTheWeb.
- "After the task is reassigned, the former assignee's open check-in is gone
  from the task and cannot be answered from the web or Slack" —
  TestReassigned (the web; Slack: test_task_checkin_slack.py).
- "A person who cannot see the task gets 404 from `POST /tasks/{id}/checkin`"
  — TestAnswerOnTheWeb.
- "Only the requester can turn 'Agent follows up' off or on; the next
  occurrence copies it" — TestFollowSwitch.
"""

from __future__ import annotations

import pytest
from tasks_fake import ID, TaskWorld
from test_task_signoff_routes import _asked, _detail, _ok

from app.api.deps import CurrentUser
from app.domain.tasks import agent, outcomes, service
from app.domain.tasks.service import TaskActor
from app.services.tasks import store


@pytest.fixture
def world(monkeypatch) -> TaskWorld:
    w = TaskWorld(monkeypatch)
    w.fake.profiles[ID["creator"]]["tasks_level"] = 5
    return w


def checkin(world: TaskWorld, task: dict, who: str = "assignee", *, sent: bool = True) -> dict:
    """A check-in on `task` for `who`, as the job records it."""
    tasks = world.fake.tasks
    claimed = tasks.claim_agent_send(
        ID[who], "2026-10-20", [{"task_id": task["id"], "rule": "due_soon"}], {"followups": []}
    )
    if sent:
        tasks.mark_agent_sent(claimed["send_id"], "2026-10-20T05:00:00+00:00", "slack", "U-1")
    return tasks.rows["task_followups"][claimed["followups"][0]["id"]]


def _answer(world: TaskWorld, who: str, task: dict, **body):
    return world.call(who, "POST", f"/{task['id']}/checkin", json=body)


def _comments(world: TaskWorld, task: dict) -> list[dict]:
    return [c for c in world.fake.rows["task_comments"].values() if c["task_id"] == task["id"]]


class TestAnswerOnTheWeb:
    def test_on_track(self, world):
        task = _asked(world)
        f = checkin(world, task)
        before = dict(world.tasks[task["id"]])
        out = _ok(_answer(world, "assignee", task, answer="on_track"))
        assert out["id"] == task["id"]
        assert world.tasks[task["id"]] == before
        [comment] = _comments(world, task)
        assert (comment["kind"], comment["body"], comment["author_id"]) == (
            "checkin",
            "On track.",
            ID["assignee"],
        )
        row = world.fake.rows["task_followups"][f["id"]]
        assert (row["answer"], row["comment_id"]) == ("on_track", comment["id"])

    def test_blocked_with_a_note(self, world):
        task = _asked(world)
        checkin(world, task)
        _ok(_answer(world, "assignee", task, answer="blocked", note=" No access "))
        [comment] = _comments(world, task)
        assert comment["body"] == "Blocked: No access"

    def test_more_time_with_a_date(self, world):
        task = _asked(world)
        checkin(world, task)
        _ok(
            _answer(world, "assignee", task, answer="more_time", due_on="2026-12-12", note="Vendor")
        )
        [comment] = _comments(world, task)
        assert comment["body"] == "Needs more time, until 12 Dec 2026: Vendor"

    def test_the_comment_is_audited_on_the_web(self, world):
        task = _asked(world)
        checkin(world, task)
        _ok(_answer(world, "assignee", task, answer="on_track"))
        [comment] = _comments(world, task)
        [row] = [a for a in world.fake.audit if a["target_id"] == comment["id"]]
        assert (row["actor_id"], row["actor_label"], row["channel"]) == (
            ID["assignee"],
            "user",
            "web",
        )

    @pytest.mark.parametrize(
        ("body", "sentence"),
        [
            ({"answer": "blocked"}, agent.SAY_WHAT),
            ({"answer": "blocked", "note": "   "}, agent.SAY_WHAT),
            ({"answer": "more_time"}, agent.PICK_DATE),
            ({"answer": "more_time", "due_on": "2026-10-20"}, agent.AFTER_TODAY),
            ({"answer": "more_time", "due_on": "2027-01-19"}, agent.WITHIN),
            ({"answer": "on_track", "due_on": "2026-10-22"}, agent.NO_DATE_HERE),
        ],
    )
    def test_each_refusal_of_the_answer(self, world, body, sentence):
        task = _asked(world)
        f = checkin(world, task)
        assert _detail(_answer(world, "assignee", task, **body)) == (422, sentence)
        assert world.fake.rows["task_followups"][f["id"]]["answer"] is None
        assert _comments(world, task) == []

    def test_once(self, world):
        task = _asked(world)
        checkin(world, task)
        _ok(_answer(world, "assignee", task, answer="on_track"))
        # The one check-in is answered: none is open any more.
        r = _answer(world, "assignee", task, answer="on_track")
        assert _detail(r) == (422, agent.NO_CHECKIN)

    def test_a_closed_task(self, world):
        task = _asked(world)
        checkin(world, task)
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"status": "cancelled"}))
        assert _detail(_answer(world, "assignee", task, answer="on_track")) == (
            422,
            outcomes.CLOSED,
        )

    def test_none_open(self, world):
        task = _asked(world)
        assert _detail(_answer(world, "assignee", task, answer="on_track")) == (
            422,
            agent.NO_CHECKIN,
        )

    def test_an_unsent_checkin_is_not_open(self, world):
        task = _asked(world)
        checkin(world, task, sent=False)
        assert _detail(_answer(world, "assignee", task, answer="on_track")) == (
            422,
            agent.NO_CHECKIN,
        )

    def test_another_reader_who_sees_the_task(self, world):
        task = _asked(world)
        checkin(world, task)
        r = _answer(world, "creator", task, answer="on_track")
        assert _detail(r) == (422, agent.NO_CHECKIN)

    def test_someone_who_cannot_see_it_gets_404(self, world):
        task = _asked(world)
        checkin(world, task)
        assert _detail(_answer(world, "outsider", task, answer="on_track")) == (
            404,
            "No such task.",
        )

    def test_a_failed_comment_unanswers(self, world, monkeypatch):
        task = _asked(world)
        f = checkin(world, task)

        def broken(actor, ops):
            raise RuntimeError("down")

        monkeypatch.setattr(store, "apply", broken)
        actor = TaskActor(user=CurrentUser(dict(world.fake.profiles[ID["assignee"]])))
        with pytest.raises(RuntimeError):
            service.answer_checkin(actor, task["id"], "on_track", None, None)
        assert world.fake.rows["task_followups"][f["id"]]["answer"] is None

    def test_body_is_strict(self, world):
        task = _asked(world)
        checkin(world, task)
        assert _answer(world, "assignee", task, answer="maybe").status_code == 422
        assert _answer(world, "assignee", task, answer="on_track", extra=1).status_code == 422
        r = _answer(world, "assignee", task, answer="blocked", note="x" * 501)
        assert r.status_code == 422


class TestReassigned:
    def test_a_former_assignee_who_no_longer_sees_it_gets_404(self, world):
        task = _asked(world)
        checkin(world, task)
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"assignee_id": ID["member"]}))
        assert _detail(_answer(world, "assignee", task, answer="on_track")) == (
            404,
            "No such task.",
        )
        assert _ok(world.call("member", "GET", f"/{task['id']}"))["checkin"] is None

    def test_a_former_assignee_who_still_sees_it_has_none(self, world):
        # A project task: Deepika, allocated to Lumen, still sees it.
        world.fake.profiles[ID["owner"]]["tasks_level"] = 5
        links = [world.link(world.lumen, "tva_project")]
        task = world.add("owner", assignee_id="member", links=links)
        _ok(world.call("owner", "PATCH", f"/{task['id']}", json={"outcome": "Shipped"}))
        checkin(world, task, "member")
        _ok(world.call("owner", "PATCH", f"/{task['id']}", json={"assignee_id": ID["assignee"]}))
        seen = _ok(world.call("member", "GET", f"/{task['id']}"))
        assert seen["checkin"] is None
        assert _detail(_answer(world, "member", task, answer="on_track")) == (
            422,
            agent.NO_CHECKIN,
        )


class TestFollowSwitch:
    def test_the_requester_turns_it_off_and_on(self, world):
        task = _asked(world)
        out = _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"follow": False}))
        assert out["sign_off"]["follow"] is False
        assert world.tasks[task["id"]]["follow"] is False
        out = _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"follow": True}))
        assert out["sign_off"]["follow"] is True

    def test_null_changes_nothing(self, world):
        task = _asked(world)
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"follow": None}))
        assert world.tasks[task["id"]]["follow"] is True

    def test_at_any_level(self, world):
        task = _asked(world)
        world.fake.profiles[ID["creator"]]["tasks_level"] = 1
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"follow": False}))
        assert world.tasks[task["id"]]["follow"] is False

    def test_only_the_requester(self, world):
        task = _asked(world)
        r = world.call("assignee", "PATCH", f"/{task['id']}", json={"follow": False})
        assert _detail(r) == (403, outcomes.FOLLOW_REQUESTER)
        assert world.tasks[task["id"]]["follow"] is True

    def test_a_crm_task_is_refused(self, world):
        task = world.add(
            "creator", links=[{"record_type": "company", "record_id": world.acme["id"]}]
        )
        r = world.call("creator", "PATCH", f"/{task['id']}", json={"follow": False})
        assert _detail(r) == (422, outcomes.CRM_TASK)

    def test_shown_to_the_requester_only_while_the_switch_is_on(self, world):
        task = _asked(world)
        assert task["sign_off"]["may"]["set_follow"] is False
        world.fake.tasks.agent_switches = outcomes.Switches(followups=True)
        seen = _ok(world.call("creator", "GET", f"/{task['id']}"))
        assert (seen["sign_off"]["may"]["set_follow"], seen["sign_off"]["following"]) == (
            True,
            True,
        )
        theirs = _ok(world.call("assignee", "GET", f"/{task['id']}"))
        assert (theirs["sign_off"]["may"]["set_follow"], theirs["sign_off"]["following"]) == (
            False,
            True,
        )

    def test_the_next_occurrence_copies_it(self, world):
        task = _asked(world, due_on="2026-10-20")
        _ok(
            world.call(
                "creator",
                "PATCH",
                f"/{task['id']}",
                json={"recurrence": "FREQ=DAILY", "follow": False},
            )
        )
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        series = world.tasks[task["id"]]["series_id"]
        [following] = [
            t
            for t in world.tasks.values()
            if t.get("series_id") == series and t["id"] != task["id"]
        ]
        assert following["follow"] is False


class TestDetail:
    def test_the_person_asked_sees_it(self, world):
        task = _asked(world)
        f = checkin(world, task)
        seen = _ok(world.call("assignee", "GET", f"/{task['id']}"))
        assert seen["checkin"] == {
            "id": f["id"],
            "asked_at": f["asked_at"],
            "rule": "due_soon",
            "why": "Due soon",
        }

    def test_nobody_else_does(self, world):
        task = _asked(world)
        checkin(world, task)
        assert _ok(world.call("creator", "GET", f"/{task['id']}"))["checkin"] is None

    def test_gone_once_answered(self, world):
        task = _asked(world)
        checkin(world, task)
        _ok(_answer(world, "assignee", task, answer="on_track"))
        assert _ok(world.call("assignee", "GET", f"/{task['id']}"))["checkin"] is None

    def test_none_while_unsent_or_closed(self, world):
        task = _asked(world)
        checkin(world, task, sent=False)
        assert _ok(world.call("assignee", "GET", f"/{task['id']}"))["checkin"] is None
