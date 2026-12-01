"""Outcomes and sign-off, through the routes — spec 012 S1: FR-AGT-OUT-01 to
-06, FR-AGT-REV-01 to -10, FR-AGT-MSG-01 to -03, FR-AGT-ROLL-01; contracts
§1 to §3.

Chitra (level 5) asks; Arun (level 1) does. The messages go through the real
sender (`services/tasks/notices.send`), run at once by `TaskWorld`, with
`notify.deliver` recorded instead of sent.

Acceptance criteria (spec §13, S1):
- "A requester at level 5 sets an outcome…; a sixth criterion, a criterion
  without an outcome, and an outcome on a CRM task are refused" and "the
  assignee, an admin and a person at level 4 cannot" — TestSettingAnOutcome.
- "The assignee … cannot mark it Done by the tick, the status field or
  `task_complete`; the task is unchanged" — TestDone.
- "Submitting moves the task to Waiting on the requester…" — TestSubmit,
  TestMessages.
- "Sending back reopens the task…" — TestSendBack, TestMessages.
- "The requester's Done approves…" — TestDone, TestMessages.
- "A task with an outcome that its requester does themselves is completed
  with one tap" — TestDone.
- "The next occurrence of a recurring task carries the outcome…" —
  TestRecurring.
"""

from __future__ import annotations

import asyncio

import pytest
from tasks_fake import ID, NOW, TASK_PEOPLE, TaskWorld

from app.domain.tasks import outcomes
from app.mcp import tasks as tools
from app.mcp.server import ToolError

OUTCOME = "The site serves a valid certificate until December 2027"
CRITERIA = ["Browser shows no warning", "Expiry date is in the ops calendar"]
NOTE = {"note": "Renewed, expires 3 Dec 2027."}


class Ctx:
    def __init__(self, who: str) -> None:
        self.headers = {"authorization": f"Bearer {ID[who]}"}


@pytest.fixture
def world(monkeypatch) -> TaskWorld:
    """The S1b world with outcomes on for Chitra alone."""
    w = TaskWorld(monkeypatch)
    w.fake.profiles[ID["creator"]]["tasks_level"] = 5
    return w


def _email(key: str) -> str:
    return TASK_PEOPLE[ID[key]]["email"]


def _detail(r) -> tuple[int, str]:
    return r.status_code, r.json().get("detail")


def _ok(r) -> dict:
    assert r.status_code in (200, 201), r.text
    return r.json()


def _asked(world: TaskWorld, **body) -> dict:
    """Chitra's task for Arun, with an outcome and two criteria."""
    task = world.add("creator", **{"assignee_id": "assignee", "title": "Renew the cert", **body})
    return _ok(
        world.call(
            "creator", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME, "criteria": CRITERIA}
        )
    )


def _submitted(world: TaskWorld) -> dict:
    task = _asked(world)
    return _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))


def _actions(world: TaskWorld, task: dict) -> list[str]:
    return [
        a["action"]
        for a in world.fake.audit
        if a["target_table"] == "tasks" and a["target_id"] == task["id"]
    ]


# ---------------------------------------------------------------------------
# FR-AGT-OUT-01 to -04, -06 — what finished means
# ---------------------------------------------------------------------------


class TestSettingAnOutcome:
    def test_the_requester_sets_an_outcome_and_criteria(self, world):
        task = _asked(world)
        assert (task["outcome"], task["criteria"]) == (OUTCOME, CRITERIA)
        assert task["sign_off"] == {
            "needed": True,
            "submitted_at": None,
            # 012 S2 (contracts §7.1): off until `tasks_agent_followups` is on.
            "follow": True,
            "following": False,
            "routine": False,
            "may": {
                "set_outcome": True,
                "submit": False,
                "approve": True,
                "send_back": False,
                "set_follow": False,
                "draft": False,
                "set_routine": False,
            },
        }

    def test_the_assignee_sees_it_and_may_submit(self, world):
        task = _asked(world)
        seen = _ok(world.call("assignee", "GET", f"/{task['id']}"))
        assert (seen["outcome"], seen["criteria"]) == (OUTCOME, CRITERIA)
        assert seen["sign_off"]["may"] == {
            "set_outcome": False,
            "submit": True,
            "approve": False,
            "send_back": False,
            "set_follow": False,
            "draft": False,
            "set_routine": False,
        }
        assert seen["sign_off_notes"] == []

    def test_a_task_without_one_says_so(self, world):
        task = world.add("assignee")
        assert (task["outcome"], task["criteria"]) == (None, [])
        assert task["sign_off"]["needed"] is False
        assert not any(task["sign_off"]["may"].values())

    def test_text_is_trimmed_and_an_exact_repeat_dropped(self, world):
        task = world.add("creator", assignee_id="assignee")
        body = {"outcome": "  Cert renewed  ", "criteria": [" a ", "a", "b"]}
        out = _ok(world.call("creator", "PATCH", f"/{task['id']}", json=body))
        assert (out["outcome"], out["criteria"]) == ("Cert renewed", ["a", "b"])

    @pytest.mark.parametrize(
        ("body", "sentence"),
        [
            ({"criteria": ["a"]}, "Criteria need an outcome."),
            ({"outcome": "x", "criteria": ["a", " "]}, "A criterion cannot be empty."),
            (
                {"outcome": "x", "criteria": ["y" * 201]},
                "A criterion can be at most 200 characters.",
            ),
        ],
    )
    def test_bad_criteria_are_refused(self, world, body, sentence):
        task = world.add("creator", assignee_id="assignee")
        r = world.call("creator", "PATCH", f"/{task['id']}", json=body)
        assert r.status_code == 422, r.text
        assert sentence in r.text
        assert world.tasks[task["id"]]["outcome"] is None

    @pytest.mark.parametrize(
        "body", [{"outcome": "x" * 501}, {"outcome": "x", "criteria": list("abcdef")}]
    )
    def test_a_long_outcome_and_a_sixth_criterion_are_refused(self, world, body):
        """By the request model, before the rules are reached."""
        task = world.add("creator", assignee_id="assignee")
        r = world.call("creator", "PATCH", f"/{task['id']}", json=body)
        assert r.status_code == 422
        assert world.tasks[task["id"]]["outcome"] is None

    def test_the_assignee_cannot_set_one(self, world):
        world.fake.profiles[ID["assignee"]]["tasks_level"] = 5
        task = world.add("creator", assignee_id="assignee")
        r = world.call("assignee", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME})
        assert _detail(r) == (403, outcomes.REQUESTER_SETS)

    def test_a_requester_below_level_5_cannot(self, world):
        world.fake.profiles[ID["creator"]]["tasks_level"] = 4
        task = world.add("creator", assignee_id="assignee")
        r = world.call("creator", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME})
        assert _detail(r) == (403, outcomes.NOT_ON)
        assert world.tasks[task["id"]]["outcome"] is None

    def test_an_admin_who_cannot_see_the_task_gets_404(self, world):
        world.fake.profiles[ID["outsider"]]["tasks_level"] = 5
        task = world.add("creator", assignee_id="assignee")
        r = world.call("outsider", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME})
        assert _detail(r) == (404, "No such task.")

    def test_a_crm_task_carries_none(self, world):
        task = world.add("creator", links=[world.link(world.acme, "company")])
        r = world.call("creator", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME})
        assert _detail(r) == (422, outcomes.CRM_TASK)

    def test_a_task_with_one_takes_no_crm_link(self, world):
        task = _asked(world, assignee_id="member")
        r = world.call(
            "creator", "POST", f"/{task['id']}/links", json=world.link(world.acme, "company")
        )
        assert _detail(r) == (422, outcomes.UNLINK_FIRST)
        assert world.tasks[task["id"]]["workspace_id"] is None

    def test_a_project_task_may_carry_one(self, world):
        world.fake.profiles[ID["owner"]]["tasks_level"] = 5
        links = [world.link(world.lumen, "tva_project")]
        task = world.add("owner", assignee_id="member", links=links)
        out = _ok(world.call("owner", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME}))
        assert out["outcome"] == OUTCOME and out["sign_off"]["needed"] is True
        # A lead sees the project's task read-only, and its outcome with it.
        seen = _ok(world.call("lead", "GET", f"/{task['id']}"))
        assert seen["outcome"] == OUTCOME
        assert not any(seen["sign_off"]["may"].values())

    def test_removing_the_outcome_removes_its_criteria(self, world):
        task = _asked(world)
        out = _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"outcome": None}))
        assert (out["outcome"], out["criteria"], out["sign_off"]["needed"]) == (None, [], False)

    def test_a_requester_whose_level_was_lowered_can_still_remove_it(self, world):
        task = _asked(world)
        world.fake.profiles[ID["creator"]]["tasks_level"] = 2
        out = _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"outcome": None}))
        assert out["outcome"] is None

    def test_a_save_that_sends_the_outcome_unchanged_is_not_refused(self, world):
        task = _asked(world)
        body = {"outcome": OUTCOME, "criteria": CRITERIA, "priority": "high"}
        out = _ok(world.call("assignee", "PATCH", f"/{task['id']}", json=body))
        assert out["priority"] == "high"

    def test_it_cannot_change_while_submitted_or_once_closed(self, world):
        task = _submitted(world)
        r = world.call("creator", "PATCH", f"/{task['id']}", json={"outcome": "Other"})
        assert _detail(r) == (422, outcomes.SEND_BACK_FIRST)
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        r = world.call("creator", "PATCH", f"/{task['id']}", json={"outcome": "Other"})
        assert _detail(r) == (422, outcomes.CLOSED)

    def test_setting_it_is_in_the_tasks_history(self, world):
        task = _asked(world)
        history = _ok(world.call("creator", "GET", f"/{task['id']}"))["history"]
        fields = {c["field"] for entry in history for c in entry["changes"]}
        assert {"outcome", "criteria"} <= fields


# ---------------------------------------------------------------------------
# FR-AGT-REV-01, -04, -07 — who marks it Done
# ---------------------------------------------------------------------------


class TestDone:
    def test_the_assignee_cannot_tick_it(self, world):
        task = _asked(world)
        r = world.call("assignee", "POST", f"/{task['id']}/complete")
        assert _detail(r) == (422, outcomes.SUBMIT_INSTEAD)
        assert world.tasks[task["id"]]["status"] == "open"

    def test_nor_through_the_status_field(self, world):
        task = _asked(world)
        r = world.call("assignee", "PATCH", f"/{task['id']}", json={"status": "done"})
        assert _detail(r) == (422, outcomes.SUBMIT_INSTEAD)
        assert world.tasks[task["id"]]["status"] == "open"

    def test_nor_through_the_tool(self, world):
        task = _asked(world)
        with pytest.raises(ToolError, match="Submit it for sign-off instead"):
            asyncio.run(tools.task_complete(Ctx("assignee"), task["id"]))
        assert world.tasks[task["id"]]["status"] == "open"

    def test_the_requester_approves_with_the_tick(self, world):
        task = _submitted(world)
        out = _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        assert (out["status"], out["waiting_on"]) == ("done", None)
        assert out["sign_off"]["submitted_at"] is None
        assert _actions(world, task)[-1] == "task.approved"
        assert world.fake.audit[-1]["actor_id"] == ID["creator"]

    def test_the_requester_approves_through_the_status_field(self, world):
        task = _submitted(world)
        out = _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"status": "done"}))
        assert out["status"] == "done"
        assert _actions(world, task)[-1] == "task.approved"

    def test_the_requester_may_approve_without_a_submission(self, world):
        task = _asked(world)
        out = _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        assert out["status"] == "done"
        assert _actions(world, task)[-1] == "task.approved"

    def test_a_task_its_requester_does_is_one_tap(self, world):
        task = world.add("creator")
        body = {"outcome": OUTCOME}
        assert (
            _ok(world.call("creator", "PATCH", f"/{task['id']}", json=body))["sign_off"]["needed"]
            is False
        )
        out = _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        assert out["status"] == "done"
        assert _actions(world, task)[-1] == "task.updated"

    def test_a_task_whose_requester_has_left_needs_no_sign_off(self, world):
        task = _asked(world)
        world.fake.profiles[ID["creator"]]["is_active"] = False
        seen = _ok(world.call("assignee", "GET", f"/{task['id']}"))
        assert seen["sign_off"]["needed"] is False
        out = _ok(world.call("assignee", "POST", f"/{task['id']}/complete"))
        assert out["status"] == "done"

    def test_a_task_with_no_outcome_is_done_as_before(self, world):
        task = world.add("creator", assignee_id="assignee")
        assert _ok(world.call("assignee", "POST", f"/{task['id']}/complete"))["status"] == "done"

    def test_an_approved_task_can_be_reopened(self, world):
        task = _submitted(world)
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        out = _ok(world.call("creator", "POST", f"/{task['id']}/reopen"))
        assert (out["status"], out["sign_off"]["may"]["submit"]) == ("open", False)
        seen = _ok(world.call("assignee", "GET", f"/{task['id']}"))
        assert seen["sign_off"]["may"]["submit"] is True


# ---------------------------------------------------------------------------
# FR-AGT-REV-02, -03, -08, -10 — submit
# ---------------------------------------------------------------------------


class TestSubmit:
    def test_the_task_waits_on_its_requester(self, world):
        out = _submitted(world)
        assert out["status"] == "waiting"
        assert out["waiting_on"] == {"id": ID["creator"], "label": "Chitra Creator"}
        assert out["sign_off"]["submitted_at"] == NOW.isoformat()
        assert out["sign_off"]["may"]["submit"] is False
        assert _actions(world, out)[-1] == "task.submitted"

    def test_the_note_is_kept_as_evidence(self, world):
        task = _submitted(world)
        [note] = _ok(world.call("creator", "GET", f"/{task['id']}"))["sign_off_notes"]
        assert (note["kind"], note["body"]) == ("evidence", NOTE["note"])
        assert note["author"] == {"id": ID["assignee"], "name": "Arun Assignee"}

    def test_it_works_at_level_1_and_accepts_a_new_task(self, world):
        assert world.fake.profiles[ID["assignee"]]["tasks_level"] == 1
        task = _submitted(world)
        assert world.tasks[task["id"]]["accepted_at"] is not None

    def test_the_requester_then_may_send_back(self, world):
        task = _submitted(world)
        seen = _ok(world.call("creator", "GET", f"/{task['id']}"))
        assert seen["sign_off"]["may"]["send_back"] is True

    def test_only_the_assignee_submits(self, world):
        task = _asked(world)
        r = world.call("creator", "POST", f"/{task['id']}/submit", json=NOTE)
        assert _detail(r) == (403, "Only the person this task is assigned to can do that.")

    def test_someone_who_cannot_see_it_gets_404(self, world):
        task = _asked(world)
        for path in ("submit", "send-back"):
            r = world.call("outsider", "POST", f"/{task['id']}/{path}", json=NOTE)
            assert _detail(r) == (404, "No such task.")

    def test_a_task_with_no_outcome_needs_none(self, world):
        task = world.add("creator", assignee_id="assignee")
        r = world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE)
        assert _detail(r) == (422, outcomes.NO_SIGN_OFF)

    def test_twice_is_refused(self, world):
        task = _submitted(world)
        r = world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE)
        assert _detail(r) == (422, outcomes.ALREADY)

    def test_a_closed_task_is_refused(self, world):
        task = _asked(world)
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"status": "cancelled"}))
        r = world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE)
        assert _detail(r) == (422, outcomes.CLOSED)

    @pytest.mark.parametrize("note", ["", "   ", "x" * 2001])
    def test_the_note_is_1_to_2000_characters(self, world, note):
        task = _asked(world)
        r = world.call("assignee", "POST", f"/{task['id']}/submit", json={"note": note})
        assert r.status_code == 422
        assert world.tasks[task["id"]]["status"] == "open"

    def test_someone_without_tasks_is_refused(self, world):
        task = _asked(world)
        r = world.call("off", "POST", f"/{task['id']}/submit", json=NOTE)
        assert _detail(r) == (403, "Tasks are not switched on for you yet.")


# ---------------------------------------------------------------------------
# FR-AGT-REV-05 — send back
# ---------------------------------------------------------------------------


class TestSendBack:
    def test_the_task_is_open_again_with_the_note(self, world):
        task = _submitted(world)
        body = {"note": "Add it to the ops calendar"}
        out = _ok(world.call("creator", "POST", f"/{task['id']}/send-back", json=body))
        assert (out["status"], out["waiting_on"]) == ("open", None)
        assert out["sign_off"]["submitted_at"] is None
        assert _actions(world, task)[-1] == "task.sent_back"
        notes = _ok(world.call("assignee", "GET", f"/{task['id']}"))["sign_off_notes"]
        assert [(n["kind"], n["body"]) for n in notes] == [
            ("evidence", NOTE["note"]),
            ("sent_back", "Add it to the ops calendar"),
        ]

    def test_the_assignee_can_submit_again(self, world):
        task = _submitted(world)
        _ok(world.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "Again"}))
        out = _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        assert out["status"] == "waiting"

    def test_only_the_requester_sends_back(self, world):
        task = _submitted(world)
        r = world.call("assignee", "POST", f"/{task['id']}/send-back", json={"note": "No"})
        assert _detail(r) == (403, outcomes.REQUESTER_ONLY)

    def test_nothing_to_send_back(self, world):
        task = _asked(world)
        r = world.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "No"})
        assert _detail(r) == (422, outcomes.NOT_SUBMITTED)


# ---------------------------------------------------------------------------
# FR-AGT-REV-06 — while it is submitted
# ---------------------------------------------------------------------------


class TestWhileSubmitted:
    def test_the_assignee_withdraws_by_setting_it_open(self, world):
        task = _submitted(world)
        out = _ok(world.call("assignee", "PATCH", f"/{task['id']}", json={"status": "open"}))
        assert (out["status"], out["waiting_on"]) == ("open", None)
        assert out["sign_off"]["submitted_at"] is None
        assert out["sign_off"]["may"]["submit"] is True

    def test_waiting_on_something_else_withdraws_it(self, world):
        task = _submitted(world)
        body = {"waiting_on_text": "the registrar"}
        out = _ok(world.call("assignee", "PATCH", f"/{task['id']}", json=body))
        assert out["waiting_on"] == {"id": None, "label": "the registrar"}
        assert out["sign_off"]["submitted_at"] is None

    def test_another_change_leaves_it_submitted(self, world):
        task = _submitted(world)
        out = _ok(world.call("assignee", "PATCH", f"/{task['id']}", json={"priority": "high"}))
        assert out["sign_off"]["submitted_at"] == NOW.isoformat()

    def test_it_cannot_be_reassigned(self, world):
        task = _submitted(world)
        r = world.call("creator", "PATCH", f"/{task['id']}", json={"assignee_id": ID["former"]})
        assert _detail(r) == (422, outcomes.WAITING_SIGN_OFF)

    def test_it_cannot_be_handed_back(self, world):
        world.fake.profiles[ID["assignee"]]["tasks_level"] = 2
        task = _submitted(world)
        r = world.call("assignee", "POST", f"/{task['id']}/hand-back", json={"note": "Yours"})
        assert _detail(r) == (422, outcomes.WAITING_SIGN_OFF)

    def test_cancelling_it_clears_the_submission(self, world):
        task = _submitted(world)
        out = _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"status": "cancelled"}))
        assert (out["status"], out["sign_off"]["submitted_at"]) == ("cancelled", None)


# ---------------------------------------------------------------------------
# FR-AGT-MSG-01 to -03 — one message per step, never to the person who acted
# ---------------------------------------------------------------------------


class TestMessages:
    def _since(self, world: TaskWorld, start: int) -> list[tuple[str, str]]:
        return [(m.recipient_email, m.subject) for m in world.messages[start:]]

    def test_submitting_tells_the_requester_once(self, world):
        task = _asked(world)
        start = len(world.messages)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        assert self._since(world, start) == [
            (_email("creator"), "Arun Assignee submitted your task for sign-off")
        ]
        assert "Renew the cert" in world.messages[-1].body

    def test_it_is_sent_though_the_assignee_has_only_phase_1(self, world):
        assert world.fake.profiles[ID["assignee"]]["tasks_level"] == 1
        task = _asked(world)
        start = len(world.messages)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        assert len(world.messages) == start + 1

    def test_sending_back_tells_the_assignee_once(self, world):
        task = _submitted(world)
        start = len(world.messages)
        _ok(world.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "Again"}))
        assert self._since(world, start) == [
            (_email("assignee"), "Chitra Creator sent your task back")
        ]

    def test_approving_tells_the_assignee_and_not_the_requester(self, world):
        task = _submitted(world)
        start = len(world.messages)
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        assert self._since(world, start) == [
            (_email("assignee"), "Chitra Creator approved your task")
        ]

    def test_approving_through_the_status_field_tells_the_assignee(self, world):
        task = _submitted(world)
        start = len(world.messages)
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"status": "done"}))
        assert self._since(world, start) == [
            (_email("assignee"), "Chitra Creator approved your task")
        ]

    def test_completing_your_own_task_with_an_outcome_tells_nobody(self, world):
        task = world.add("creator")
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME}))
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        assert world.messages == []


# ---------------------------------------------------------------------------
# FR-AGT-OUT-05 — a recurring task
# ---------------------------------------------------------------------------


class TestRecurring:
    def test_the_next_occurrence_carries_the_outcome_and_is_not_submitted(self, world):
        task = _asked(world, due_on="2026-10-20")
        _ok(world.call("creator", "PATCH", f"/{task['id']}", json={"recurrence": "FREQ=DAILY"}))
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        _ok(world.call("creator", "POST", f"/{task['id']}/complete"))
        series = world.tasks[task["id"]]["series_id"]
        [following] = [
            t
            for t in world.tasks.values()
            if t.get("series_id") == series and t["id"] != task["id"]
        ]
        assert (following["outcome"], following["criteria"]) == (OUTCOME, CRITERIA)
        assert (following["status"], following["submitted_at"]) == ("open", None)
        assert (following["waiting_on_id"], following["waiting_on_text"]) == (None, None)
        seen = _ok(world.call("assignee", "GET", f"/{following['id']}"))
        assert seen["sign_off"]["may"]["submit"] is True


# ---------------------------------------------------------------------------
# FR-AGT-REV-11 (012 S3) — a sign-off note is kept
# ---------------------------------------------------------------------------


class TestNotesKept:
    """Contracts §8.5: after the 404, before the author check. Arun has
    phase 2, which the comment routes need."""

    @pytest.fixture(autouse=True)
    def _phase_2(self, world):
        world.fake.profiles[ID["assignee"]]["tasks_level"] = 2

    def _note(self, world: TaskWorld, task: dict, kind: str) -> str:
        [note] = [c for c in world.fake.rows["task_comments"].values() if c["kind"] == kind]
        assert note["task_id"] == task["id"]
        return note["id"]

    @pytest.mark.parametrize(
        ("author", "kind"), [("assignee", "evidence"), ("creator", "sent_back")]
    )
    def test_its_author_cannot_delete_it(self, world, author, kind):
        task = _submitted(world)
        if kind == "sent_back":
            _ok(world.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "Date?"}))
        note = self._note(world, task, kind)
        r = world.call(author, "DELETE", f"/{task['id']}/comments/{note}")
        assert _detail(r) == (422, "A sign-off note cannot be deleted.")
        assert not world.fake.rows["task_comments"][note].get("deleted_at")

    def test_no_delete_is_offered_on_it(self, world):
        task = _submitted(world)
        _ok(world.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "Date?"}))
        r = world.call("assignee", "POST", f"/{task['id']}/comments", json={"body": "Also"})
        _ok(r)
        for author in ("assignee", "creator"):
            listed = _ok(world.call(author, "GET", f"/{task['id']}/comments"))
            notes = _ok(world.call(author, "GET", f"/{task['id']}"))["sign_off_notes"]
            mine = [c for c in listed + notes if c["author"]["id"] == ID[author]]
            assert {(c["kind"], c["may_delete"]) for c in mine} == (
                {("evidence", False), ("comment", True)}
                if author == "assignee"
                else {("sent_back", False)}
            )

    def test_nor_anyone_else(self, world):
        task = _submitted(world)
        note = self._note(world, task, "evidence")
        r = world.call("creator", "DELETE", f"/{task['id']}/comments/{note}")
        assert _detail(r) == (422, "A sign-off note cannot be deleted.")

    def test_a_plain_comment_is_still_deleted_by_its_author(self, world):
        task = _submitted(world)
        r = world.call("assignee", "POST", f"/{task['id']}/comments", json={"body": "Also"})
        comment = _ok(r)["id"]
        assert _ok(world.call("assignee", "DELETE", f"/{task['id']}/comments/{comment}")) == {
            "deleted": True
        }

    def test_a_missing_comment_is_404_first(self, world):
        task = _submitted(world)
        r = world.call("creator", "DELETE", f"/{task['id']}/comments/{task['id']}")
        assert _detail(r) == (404, "No such comment.")
