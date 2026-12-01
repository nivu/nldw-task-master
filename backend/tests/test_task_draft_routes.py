"""Drafts, through the routes — spec 012 FR-AGT-AI-01, -05, -06; contracts
§8.3, §8.4.

`POST /tasks/{id}/draft-outcome` queues one `crm_ai.task_draft` job with the
draft's id only and answers 202; asking again while it is queued names the
same draft and queues nothing. Refusals come in contracts §8.3's order. A
private task is never read; while `tasks_ai` is off nothing is queued. A
draft is read only by the person who asked, on its own task.
"""

from __future__ import annotations

import uuid

import pytest
from test_task_ai_jobs import DRAFT, AiWorld

from app.config import settings as config
from app.domain.tasks import ai_rules, outcomes
from app.services.tasks import ai_jobs


@pytest.fixture
def ai_world(monkeypatch) -> AiWorld:
    return AiWorld(monkeypatch)


def _detail(r) -> tuple[int, str]:
    return r.status_code, r.json().get("detail")


def _ask(ai_world: AiWorld, task: dict, who: str = "creator"):
    return ai_world.w.call(who, "POST", f"/{task['id']}/draft-outcome")


class TestRequest:
    def test_202_and_one_job_with_the_id_only(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        r = _ask(ai_world, task)
        assert r.status_code == 202, r.text
        draft_id = r.json()["draft_id"]
        assert r.json() == {"draft_id": draft_id, "status": "queued"}
        [sent] = ai_world.celery.sent
        assert (sent["task"], sent["args"], sent["kwargs"]) == (
            "crm_ai.task_draft",
            [draft_id],
            {},
        )

    def test_asking_again_while_queued_names_the_same_draft(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        first = _ask(ai_world, task).json()
        again = _ask(ai_world, task)
        assert (again.status_code, again.json()) == (202, first)
        assert len(ai_world.celery.sent) == 1 and len(ai_world.drafts) == 1

    def test_once_it_is_done_a_new_one_is_queued(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        first = _ask(ai_world, task).json()["draft_id"]
        ai_world.claude(DRAFT)
        ai_jobs.draft(first)
        second = _ask(ai_world, task).json()["draft_id"]
        assert second != first and len(ai_world.celery.sent) == 2

    def test_the_task_is_unchanged(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        before = dict(ai_world.w.tasks[task["id"]])
        _ask(ai_world, task)
        assert ai_world.w.tasks[task["id"]] == before


class TestRefusals:
    """Contracts §8.3, in order; nothing queued."""

    def test_no_such_task(self, ai_world):
        r = ai_world.w.call("creator", "POST", f"/{uuid.uuid4()}/draft-outcome")
        assert _detail(r) == (404, "No such task.")

    def test_a_task_the_caller_cannot_see(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        assert _detail(_ask(ai_world, task, "outsider")) == (404, "No such task.")

    def test_a_crm_task(self, ai_world):
        task = ai_world.w.add("creator", links=[ai_world.w.link(ai_world.w.acme, "company")])
        assert _detail(_ask(ai_world, task)) == (422, outcomes.CRM_TASK)

    def test_not_the_requester(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        assert _detail(_ask(ai_world, task, "assignee")) == (403, outcomes.REQUESTER_SETS)

    def test_below_level_5(self, ai_world):
        task = ai_world.w.add("member", assignee_id="assignee")
        assert _detail(_ask(ai_world, task, "member")) == (403, outcomes.NOT_ON)

    def test_closed(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        ai_world.w.tasks[task["id"]]["status"] = "done"
        assert _detail(_ask(ai_world, task)) == (422, outcomes.CLOSED)

    def test_submitted(self, ai_world):
        task = ai_world.submitted()
        assert _detail(_ask(ai_world, task)) == (422, outcomes.SEND_BACK_FIRST)

    def test_private_before_off(self, ai_world):
        ai_world.store.agent_switches = outcomes.OFF
        task = ai_world.w.add("creator")
        assert _detail(_ask(ai_world, task)) == (422, ai_rules.PRIVATE)

    def test_off_before_the_rates(self, ai_world, monkeypatch):
        ai_world.store.agent_switches = outcomes.OFF
        monkeypatch.setattr(config, "CRM_AI_INPUT_USD_PER_MTOK", None)
        task = ai_world.w.add("creator", assignee_id="assignee")
        assert _detail(_ask(ai_world, task)) == (403, ai_rules.AI_OFF)

    def test_the_rates_before_the_budget(self, ai_world, monkeypatch):
        monkeypatch.setattr(config, "CRM_AI_INPUT_USD_PER_MTOK", None)
        ai_world.settings["tasks_ai_budget_usd"] = "0.00"
        task = ai_world.w.add("creator", assignee_id="assignee")
        assert _detail(_ask(ai_world, task)) == (422, "Claude's prices are not set up yet.")

    def test_the_budget(self, ai_world):
        ai_world.settings["tasks_ai_budget_usd"] = "0.00"
        task = ai_world.w.add("creator", assignee_id="assignee")
        assert _detail(_ask(ai_world, task)) == (
            422,
            "This month's tasks AI budget is spent; sign-off works without it.",
        )

    def test_nothing_was_queued(self, ai_world):
        ai_world.settings["tasks_ai_budget_usd"] = "0.00"
        task = ai_world.w.add("creator", assignee_id="assignee")
        _ask(ai_world, task)
        assert ai_world.celery.sent == [] and ai_world.drafts == {}


class TestNeverPrivate:
    """FR-AGT-AI-05."""

    def test_a_task_you_keep_for_yourself(self, ai_world):
        task = ai_world.w.add("creator")
        assert _detail(_ask(ai_world, task)) == (
            422,
            "Claude does not read a task you keep for yourself.",
        )
        assert ai_world.celery.sent == []

    def test_the_panel_offers_no_draft_on_it(self, ai_world):
        mine = ai_world.w.add("creator")
        theirs = ai_world.w.add("creator", assignee_id="assignee")
        assert mine["sign_off"]["may"]["draft"] is False
        assert theirs["sign_off"]["may"]["draft"] is True


class TestOff:
    """FR-AGT-AI-06 — off by default: refused, nothing queued, no button."""

    def test_refused_403(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        assert task["sign_off"]["may"]["draft"] is True
        ai_world.store.agent_switches = outcomes.OFF
        assert _detail(_ask(ai_world, task)) == (403, "Claude is not switched on for tasks.")
        assert ai_world.celery.sent == []
        seen = ai_world.w.call("creator", "GET", f"/{task['id']}").json()
        assert seen["sign_off"]["may"]["draft"] is False


class TestRead:
    """Contracts §8.4."""

    def test_the_requester_reads_it_queued_then_done(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        draft_id = _ask(ai_world, task).json()["draft_id"]
        path = f"/{task['id']}/draft-outcome/{draft_id}"
        assert ai_world.w.call("creator", "GET", path).json() == {
            "status": "queued",
            "outcome": None,
            "criteria": [],
            "error": None,
        }
        ai_world.claude(DRAFT)
        ai_jobs.draft(draft_id)
        assert ai_world.w.call("creator", "GET", path).json() == {
            "status": "done",
            "outcome": "The certificate is renewed",
            "criteria": ["No warning"],
            "error": None,
        }

    def test_a_failure_says_why(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        draft_id = _ask(ai_world, task).json()["draft_id"]
        ai_world.settings["tasks_ai_budget_usd"] = "0.00"
        ai_jobs.draft(draft_id)
        out = ai_world.w.call("creator", "GET", f"/{task['id']}/draft-outcome/{draft_id}").json()
        assert (out["status"], out["error"]) == ("skipped", ai_rules.BUDGET_SPENT)

    def test_another_persons_draft_is_404(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        draft_id = _ask(ai_world, task).json()["draft_id"]
        r = ai_world.w.call("assignee", "GET", f"/{task['id']}/draft-outcome/{draft_id}")
        assert _detail(r) == (404, "No such draft.")

    def test_a_draft_of_another_task_is_404(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        other = ai_world.w.add("creator", assignee_id="assignee")
        draft_id = _ask(ai_world, task).json()["draft_id"]
        r = ai_world.w.call("creator", "GET", f"/{other['id']}/draft-outcome/{draft_id}")
        assert _detail(r) == (404, "No such draft.")

    def test_a_task_the_caller_cannot_see_is_404_first(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee")
        draft_id = _ask(ai_world, task).json()["draft_id"]
        r = ai_world.w.call("outsider", "GET", f"/{task['id']}/draft-outcome/{draft_id}")
        assert _detail(r) == (404, "No such task.")
