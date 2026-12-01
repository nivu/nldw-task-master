"""Check-ins from Slack — spec 012 S2: FR-AGT-FOL-03, -11, -12; contracts
§7.5; plan §12.6.

Requests are signed with `test_slack_interactions._headers` (a real v0
HMAC). The check-in's message went to Slack user `U-ARUN`; Arun (level 1)
is its assignee, Chitra (level 5) asked. `views.open` and `response_url` are
recorded, never called; `users.info` must not be called at all.

Acceptance criteria (spec §13, S2):
- "*On track* from Slack keeps a `checkin` comment by the assignee, audited
  with channel `slack`, and leaves the task unchanged; pressing it again is
  refused 'This check-in has already been answered.'; a press from another
  Slack user is refused and writes nothing" — TestOnTrack, TestWhoPressed.
- "*Blocked* opens the form; submitting it with no note is refused on the
  form; with a note the comment says 'Blocked: …'" — TestOpensForm,
  TestFormSubmitted.
- "A *Blocked* form submitted by a person whose My Tasks was switched off
  shows the refusal on the form" — TestFormSubmitted.
- "After the task is reassigned, the former assignee's open check-in ...
  cannot be answered ... from Slack" — TestFormSubmitted.
"""

from __future__ import annotations

import json
import urllib.parse
import uuid

import pytest
from pydantic import SecretStr
from tasks_fake import ID, TaskWorld
from test_slack_interactions import SECRET, URL, _headers
from test_task_signoff_routes import _asked, _ok

from app.api import slack as slack_api
from app.config import settings
from app.domain.tasks import agent, agent_text
from app.services.notify import slack as slack_adapter


@pytest.fixture
def world(monkeypatch) -> TaskWorld:
    w = TaskWorld(monkeypatch)
    w.fake.profiles[ID["creator"]]["tasks_level"] = 5
    monkeypatch.setattr(settings, "SLACK_SIGNING_SECRET", SecretStr(SECRET))
    w.views = []
    w.replies = []
    monkeypatch.setattr(
        slack_adapter, "open_view", lambda trigger, view: w.views.append((trigger, view)) or True
    )
    monkeypatch.setattr(
        slack_adapter, "respond", lambda url, text: w.replies.append((url, text)) or True
    )

    def no_lookup(user_id):
        raise AssertionError("users.info must not be called")

    monkeypatch.setattr(slack_adapter, "lookup_email", no_lookup)
    return w


def checkin(world: TaskWorld, task: dict, who: str = "assignee", slack_user: str = "U-ARUN"):
    tasks = world.fake.tasks
    claimed = tasks.claim_agent_send(
        ID[who], "2026-10-20", [{"task_id": task["id"], "rule": "due_soon"}], {"followups": []}
    )
    tasks.mark_agent_sent(claimed["send_id"], "2026-10-20T05:00:00+00:00", "slack", slack_user)
    return tasks.rows["task_followups"][claimed["followups"][0]["id"]]


def _signed(world: TaskWorld, payload: dict):
    body = urllib.parse.urlencode({"payload": json.dumps(payload)}).encode()
    return world.http.post(URL, content=body, headers=_headers(body))


def press(world: TaskWorld, action_id: str, value: str, user: str = "U-ARUN"):
    return _signed(
        world,
        {
            "type": "block_actions",
            "user": {"id": user},
            "trigger_id": "trig-1",
            "response_url": "https://hooks.slack.com/actions/T/1/x",
            "actions": [{"action_id": action_id, "value": value}],
        },
    )


def submit(
    world: TaskWorld,
    followup_id: str,
    answer: str,
    *,
    note: str | None = None,
    due_on: str | None = None,
    user: str = "U-ARUN",
    callback_id: str = "task_checkin_form",
):
    values: dict = {"note": {"note_input": {"type": "plain_text_input", "value": note}}}
    if answer == "more_time":
        values["due_on"] = {"due_on_input": {"type": "datepicker", "selected_date": due_on}}
    return _signed(
        world,
        {
            "type": "view_submission",
            "user": {"id": user},
            "view": {
                "callback_id": callback_id,
                "private_metadata": json.dumps({"followup_id": followup_id, "answer": answer}),
                "state": {"values": values},
            },
        },
    )


def _comments(world: TaskWorld, task: dict) -> list[dict]:
    return [c for c in world.fake.rows["task_comments"].values() if c["task_id"] == task["id"]]


class TestOnTrack:
    def test_answers_and_confirms_to_response_url(self, world):
        task = _asked(world)
        f = checkin(world, task)
        before = dict(world.tasks[task["id"]])
        r = press(world, "task_checkin_on_track", f["id"])
        assert (r.status_code, r.json()) == (200, {})
        assert world.replies == [
            ("https://hooks.slack.com/actions/T/1/x", "Noted: on track. Thank you.")
        ]
        assert world.tasks[task["id"]] == before
        [comment] = _comments(world, task)
        assert (comment["kind"], comment["body"], comment["author_id"]) == (
            "checkin",
            "On track.",
            ID["assignee"],
        )
        [row] = [a for a in world.fake.audit if a["target_id"] == comment["id"]]
        assert (row["actor_id"], row["actor_label"], row["channel"]) == (
            ID["assignee"],
            "user",
            "slack",
        )

    def test_again_is_refused(self, world):
        task = _asked(world)
        f = checkin(world, task)
        press(world, "task_checkin_on_track", f["id"])
        r = press(world, "task_checkin_on_track", f["id"])
        assert (r.status_code, r.json()) == (200, {})
        assert world.replies[-1][1] == agent.ANSWERED
        assert len(_comments(world, task)) == 1


class TestWhoPressed:
    def test_another_slack_user(self, world):
        task = _asked(world)
        f = checkin(world, task)
        press(world, "task_checkin_on_track", f["id"], user="U-SOMEONE")
        assert world.replies[-1][1] == slack_api.SOMEONE_ELSE
        assert _comments(world, task) == []

    def test_an_inactive_person(self, world):
        task = _asked(world)
        f = checkin(world, task)
        world.fake.profiles[ID["assignee"]]["is_active"] = False
        press(world, "task_checkin_on_track", f["id"])
        assert world.replies[-1][1] == slack_api.NOT_LINKED
        assert _comments(world, task) == []

    def test_my_tasks_off(self, world):
        task = _asked(world)
        f = checkin(world, task)
        world.fake.profiles[ID["assignee"]]["tasks_level"] = 0
        press(world, "task_checkin_on_track", f["id"])
        assert world.replies[-1][1] == "Tasks are not switched on for you yet."
        assert _comments(world, task) == []

    def test_a_crm_only_person_answers(self, world):
        task = _asked(world, assignee_id="seller")
        f = checkin(world, task, "seller", "U-TAMIL")
        press(world, "task_checkin_on_track", f["id"], user="U-TAMIL")
        assert world.replies[-1][1] == "Noted: on track. Thank you."
        [comment] = _comments(world, task)
        assert comment["author_id"] == ID["seller"]

    def test_a_checkin_that_is_gone(self, world):
        press(world, "task_checkin_on_track", str(uuid.uuid4()))
        assert world.replies[-1][1] == slack_api.GONE

    def test_a_value_that_is_not_a_uuid(self, world):
        r = press(world, "task_checkin_on_track", "nope")
        assert r.status_code == 400


class TestOpensForm:
    @pytest.mark.parametrize(
        ("action_id", "answer"),
        [("task_checkin_blocked", "blocked"), ("task_checkin_more_time", "more_time")],
    )
    def test_views_open_with_the_trigger(self, world, action_id, answer):
        task = _asked(world)
        f = checkin(world, task)
        r = press(world, action_id, f["id"])
        assert (r.status_code, r.json()) == (200, {})
        assert world.views == [("trig-1", agent_text.form(f["id"], answer))]
        assert _comments(world, task) == []


class TestFormSubmitted:
    def test_blocked_with_a_note(self, world):
        task = _asked(world)
        f = checkin(world, task)
        r = submit(world, f["id"], "blocked", note="No access to the DNS")
        assert r.json() == {"response_action": "clear"}
        [comment] = _comments(world, task)
        assert comment["body"] == "Blocked: No access to the DNS"

    def test_blocked_with_no_note(self, world):
        task = _asked(world)
        f = checkin(world, task)
        r = submit(world, f["id"], "blocked", note=None)
        assert r.json() == {"response_action": "errors", "errors": {"note": agent.SAY_WHAT}}

    def test_more_time(self, world):
        task = _asked(world)
        f = checkin(world, task)
        r = submit(world, f["id"], "more_time", due_on="2026-11-02")
        assert r.json() == {"response_action": "clear"}
        [comment] = _comments(world, task)
        assert comment["body"] == "Needs more time, until 2 Nov 2026."

    @pytest.mark.parametrize(
        ("due_on", "sentence"),
        [
            (None, agent.PICK_DATE),
            ("not a date", agent.PICK_DATE),
            ("2026-10-20", agent.AFTER_TODAY),
            ("2027-02-01", agent.WITHIN),
        ],
    )
    def test_a_date_refusal_is_on_the_date(self, world, due_on, sentence):
        task = _asked(world)
        f = checkin(world, task)
        r = submit(world, f["id"], "more_time", due_on=due_on)
        assert r.json() == {"response_action": "errors", "errors": {"due_on": sentence}}

    @pytest.mark.parametrize(
        ("change", "sentence"),
        [
            ("someone_else", slack_api.SOMEONE_ELSE),
            ("inactive", slack_api.NOT_LINKED),
            ("level_0", "Tasks are not switched on for you yet."),
            ("gone", slack_api.GONE),
        ],
    )
    def test_who_pressed_comes_back_on_the_form(self, world, change, sentence):
        task = _asked(world)
        f = checkin(world, task)
        user, followup_id = "U-ARUN", f["id"]
        if change == "someone_else":
            user = "U-SOMEONE"
        elif change == "inactive":
            world.fake.profiles[ID["assignee"]]["is_active"] = False
        elif change == "level_0":
            world.fake.profiles[ID["assignee"]]["tasks_level"] = 0
        else:
            followup_id = str(uuid.uuid4())
        r = submit(world, followup_id, "blocked", note="x", user=user)
        assert (r.status_code, r.json()) == (
            200,
            {"response_action": "errors", "errors": {"note": sentence}},
        )
        assert _comments(world, task) == []

    def test_a_reassigned_task_is_refused_on_the_form(self, world):
        task = _asked(world)
        f = checkin(world, task)
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"assignee_id": ID["member"]}))
        r = submit(world, f["id"], "blocked", note="x")
        assert r.json()["response_action"] == "errors"
        assert _comments(world, task) == []

    def test_an_unknown_form_is_400(self, world):
        r = submit(world, str(uuid.uuid4()), "blocked", note="x", callback_id="other")
        assert r.status_code == 400


class TestUnknown:
    def test_an_unknown_action_is_400(self, world):
        r = press(world, "task_checkin_maybe", str(uuid.uuid4()))
        assert (r.status_code, r.json()["detail"]) == (400, "Unrecognised Slack action.")
