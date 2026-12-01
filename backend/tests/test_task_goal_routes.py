"""Goals, through the routes — spec 012 S4: FR-AGT-AUTO-02, D4, NFR-AGT-03;
contracts §9.5; plan §14.7; risk S4-R5.

Chitra (level 5) types a goal; `AiWorld` (from `test_task_ai_jobs`) has
`tasks_ai` and `tasks_agent_approvals` on, a USD 25 budget and the CRM's
price rates, and records every queued job. Proposals are written straight to
the goal's row, as `ai_jobs.goal` would. Nothing is created until Chitra
confirms a proposal, which becomes a task she created, with its outcome; the
goal closes, its text and proposals cleared, once every proposal is handled.
Only Chitra reads her goal: anyone else gets 404.
"""

from __future__ import annotations

import pytest
from tasks_fake import ID
from test_task_ai_jobs import AiWorld

from app.config import settings as config
from app.domain.tasks import ai_rules, outcomes

GOAL = "Launch the Academy's January cohort"
APPROVING = outcomes.Switches(ai=True, approvals=True)


@pytest.fixture
def ai_world(monkeypatch) -> AiWorld:
    w = AiWorld(monkeypatch)
    w.store.agent_switches = APPROVING
    return w


def _detail(r) -> tuple[int, str]:
    return r.status_code, r.json().get("detail")


def create(ai_world: AiWorld, who: str = "creator", goal: str = GOAL):
    return ai_world.w.call(who, "POST", "/goals", json={"goal": goal})


def candidate(index: int, **values) -> dict:
    return {
        "index": index,
        "title": f"Step {index}",
        "outcome": f"Step {index} is done",
        "criteria": [f"Step {index} checked"],
        "assignee_id": ID["assignee"],
        "handled": False,
        **values,
    }


def ready(ai_world: AiWorld, *candidates: dict) -> str:
    """Chitra's goal with Claude's proposals ready."""
    r = create(ai_world)
    assert r.status_code == 202, r.text
    goal_id = r.json()["goal_id"]
    ai_world.store.finish_goal(
        goal_id,
        {
            "status": "ready",
            "candidates": list(candidates or (candidate(0), candidate(1))),
            "finished_at": "2026-10-20T06:31:00+00:00",
        },
    )
    return goal_id


def goal_row(ai_world: AiWorld, goal_id: str) -> dict:
    return ai_world.row("task_goals", goal_id)


def confirm(ai_world: AiWorld, goal_id: str, who: str = "creator", **body):
    return ai_world.w.call(who, "POST", f"/goals/{goal_id}/confirm", json={"index": 0, **body})


class TestCreate:
    def test_queued_by_id(self, ai_world):
        r = create(ai_world)
        assert r.status_code == 202, r.text
        goal_id = r.json()["goal_id"]
        assert r.json() == {"goal_id": goal_id, "status": "queued"}
        [sent] = ai_world.celery.named("crm_ai.task_goal")
        assert (sent["args"], sent["kwargs"]) == ([goal_id], {})
        row = goal_row(ai_world, goal_id)
        assert (row["user_id"], row["status"], row["goal"]) == (ID["creator"], "queued", GOAL)

    def test_a_second_goal_while_one_is_queued(self, ai_world):
        assert create(ai_world).status_code == 202
        assert _detail(create(ai_world, goal="Another")) == (422, ai_rules.GOAL_BUSY)
        assert len(ai_world.celery.named("crm_ai.task_goal")) == 1

    def test_a_new_goal_once_the_last_was_read(self, ai_world):
        ready(ai_world)
        assert create(ai_world, goal="Another").status_code == 202

    def test_below_level_5(self, ai_world):
        ai_world.w.fake.profiles[ID["creator"]]["tasks_level"] = 4
        assert _detail(create(ai_world)) == (403, outcomes.NOT_ON)

    @pytest.mark.parametrize(
        "switches", [outcomes.Switches(ai=True), outcomes.Switches(approvals=True)]
    )
    def test_planning_off(self, ai_world, switches):
        ai_world.store.agent_switches = switches
        assert _detail(create(ai_world)) == (403, outcomes.PLAN_OFF)

    def test_the_rates_unset(self, ai_world):
        ai_world.monkeypatch.setattr(config, "CRM_AI_INPUT_USD_PER_MTOK", None)
        assert _detail(create(ai_world)) == (422, ai_rules.RATES_UNSET)

    def test_the_budget_spent(self, ai_world):
        ai_world.settings["tasks_ai_budget_usd"] = "0.00"
        assert _detail(create(ai_world)) == (422, ai_rules.BUDGET_SPENT)

    @pytest.mark.parametrize("goal", ["", "   ", "x" * 1001])
    def test_a_goal_of_1_to_1000_characters(self, ai_world, goal):
        assert create(ai_world, goal=goal).status_code == 422
        assert ai_world.store.rows["task_goals"] == {}

    def test_refused_before_anything_is_queued(self, ai_world):
        ai_world.store.agent_switches = outcomes.OFF
        create(ai_world)
        assert ai_world.celery.sent == [] and ai_world.store.rows["task_goals"] == {}


class TestRead:
    def test_queued_has_no_proposals(self, ai_world):
        goal_id = create(ai_world).json()["goal_id"]
        r = ai_world.w.call("creator", "GET", f"/goals/{goal_id}")
        assert r.json() == {"status": "queued", "candidates": [], "error": None}

    def test_ready_names_the_suggested_person(self, ai_world):
        goal_id = ready(ai_world, candidate(0), candidate(1, assignee_id=None))
        r = ai_world.w.call("creator", "GET", f"/goals/{goal_id}")
        assert r.status_code == 200, r.text
        assert r.json() == {
            "status": "ready",
            "candidates": [
                {
                    "index": 0,
                    "title": "Step 0",
                    "outcome": "Step 0 is done",
                    "criteria": ["Step 0 checked"],
                    "assignee": {"id": ID["assignee"], "name": "Arun Assignee"},
                    "handled": False,
                },
                {
                    "index": 1,
                    "title": "Step 1",
                    "outcome": "Step 1 is done",
                    "criteria": ["Step 1 checked"],
                    "assignee": None,
                    "handled": False,
                },
            ],
            "error": None,
        }
        assert GOAL not in r.text

    @pytest.mark.parametrize("who", ["assignee", "owner", "outsider"])
    def test_another_person_gets_404(self, ai_world, who):
        goal_id = ready(ai_world)
        r = ai_world.w.call(who, "GET", f"/goals/{goal_id}")
        assert _detail(r) == (404, ai_rules.NO_SUCH_GOAL)


class TestConfirm:
    def test_as_proposed(self, ai_world):
        goal_id = ready(ai_world)
        r = confirm(ai_world, goal_id)
        assert r.status_code == 200, r.text
        out = r.json()
        assert (out["title"], out["outcome"], out["criteria"]) == (
            "Step 0",
            "Step 0 is done",
            ["Step 0 checked"],
        )
        assert out["assignee"]["id"] == ID["assignee"]
        row = ai_world.w.tasks[out["id"]]
        assert (row["created_by"], row["source"], row["workspace_id"]) == (
            ID["creator"],
            "manual",
            None,
        )
        assert goal_row(ai_world, goal_id)["candidates"][0]["handled"] is True
        assert goal_row(ai_world, goal_id)["status"] == "ready"

    def test_edited(self, ai_world):
        goal_id = ready(ai_world)
        draft = {
            "title": "Book the big hall",
            "outcome": "The big hall is booked",
            "criteria": ["Deposit paid"],
            "assignee_id": ID["member"],
            "due_on": "2026-11-02",
        }
        out = confirm(ai_world, goal_id, draft=draft).json()
        assert (out["title"], out["outcome"], out["criteria"], out["due_on"]) == (
            "Book the big hall",
            "The big hall is booked",
            ["Deposit paid"],
            "2026-11-02",
        )
        assert out["assignee"]["id"] == ID["member"]

    def test_no_assignee_is_the_requester(self, ai_world):
        goal_id = ready(ai_world, candidate(0, assignee_id=None))
        out = confirm(ai_world, goal_id).json()
        assert out["assignee"]["id"] == ID["creator"]
        draft = {"title": "x", "outcome": "y", "criteria": [], "assignee_id": None}
        goal_id = ready(ai_world)
        out = confirm(ai_world, goal_id, draft=draft).json()
        assert out["assignee"]["id"] == ID["creator"]

    def test_twice_is_refused(self, ai_world):
        goal_id = ready(ai_world)
        assert confirm(ai_world, goal_id).status_code == 200
        before = dict(ai_world.w.tasks)
        assert _detail(confirm(ai_world, goal_id)) == (422, ai_rules.HANDLED)
        assert ai_world.w.tasks == before

    def test_an_outcome_refused_before_any_write(self, ai_world):
        goal_id = ready(ai_world)
        draft = {"title": "x", "outcome": "y", "criteria": ["c" * 201]}
        before = dict(ai_world.w.tasks)
        assert _detail(confirm(ai_world, goal_id, draft=draft)) == (
            422,
            "A criterion can be at most 200 characters.",
        )
        assert ai_world.w.tasks == before
        assert goal_row(ai_world, goal_id)["candidates"][0]["handled"] is False

    def test_the_last_proposal_refused_stays_open(self, ai_world):
        goal_id = ready(ai_world, candidate(0, assignee_id=ID["off"]))
        r = confirm(ai_world, goal_id)
        assert r.status_code == 422, r.text
        row = goal_row(ai_world, goal_id)
        assert (row["status"], row["goal"], row["candidates"][0]["handled"]) == (
            "ready",
            GOAL,
            False,
        )
        out = confirm(ai_world, goal_id, draft={"title": "x", "outcome": "y", "criteria": []})
        assert out.status_code == 200, out.text
        assert goal_row(ai_world, goal_id)["status"] == "closed"

    def test_the_outcome_refused_leaves_an_ordinary_task(self, ai_world, monkeypatch):
        """Risk S4-R5: the second write refused, the task stays without an
        outcome and the proposal stays handled."""
        goal_id = ready(ai_world, candidate(0))
        from app.domain.tasks import service
        from app.domain.tasks.errors import TaskRefused

        def refused(*args, **kwargs):
            raise TaskRefused(403, outcomes.NOT_ON)

        monkeypatch.setattr(service, "update_task", refused)
        assert _detail(confirm(ai_world, goal_id)) == (403, outcomes.NOT_ON)
        [made] = [t for t in ai_world.w.tasks.values() if t["title"] == "Step 0"]
        assert made["outcome"] is None
        assert goal_row(ai_world, goal_id)["status"] == "closed"

    def test_not_ready(self, ai_world):
        goal_id = create(ai_world).json()["goal_id"]
        assert _detail(confirm(ai_world, goal_id)) == (422, ai_rules.NOT_READY)

    def test_no_such_proposal(self, ai_world):
        goal_id = ready(ai_world)
        r = ai_world.w.call("creator", "POST", f"/goals/{goal_id}/confirm", json={"index": 7})
        assert _detail(r) == (422, ai_rules.NO_SUCH_PROPOSAL)

    @pytest.mark.parametrize("who", ["assignee", "owner"])
    def test_another_person_gets_404(self, ai_world, who):
        goal_id = ready(ai_world)
        before = dict(ai_world.w.tasks)
        assert _detail(confirm(ai_world, goal_id, who=who)) == (404, ai_rules.NO_SUCH_GOAL)
        assert ai_world.w.tasks == before


class TestDrop:
    def test_dropped_and_nothing_saved(self, ai_world):
        goal_id = ready(ai_world)
        before = dict(ai_world.w.tasks)
        r = ai_world.w.call("creator", "POST", f"/goals/{goal_id}/drop", json={"index": 1})
        assert (r.status_code, r.json()) == (200, {"dropped": True})
        assert ai_world.w.tasks == before
        assert goal_row(ai_world, goal_id)["candidates"][1]["handled"] is True

    def test_twice_is_refused(self, ai_world):
        goal_id = ready(ai_world)
        ai_world.w.call("creator", "POST", f"/goals/{goal_id}/drop", json={"index": 0})
        r = ai_world.w.call("creator", "POST", f"/goals/{goal_id}/drop", json={"index": 0})
        assert _detail(r) == (422, ai_rules.HANDLED)

    def test_another_person_gets_404(self, ai_world):
        goal_id = ready(ai_world)
        r = ai_world.w.call("assignee", "POST", f"/goals/{goal_id}/drop", json={"index": 0})
        assert _detail(r) == (404, ai_rules.NO_SUCH_GOAL)
        assert goal_row(ai_world, goal_id)["candidates"][0]["handled"] is False


class TestClosed:
    def test_the_goal_closes_once_every_proposal_is_handled(self, ai_world):
        goal_id = ready(ai_world)
        assert confirm(ai_world, goal_id).status_code == 200
        assert goal_row(ai_world, goal_id)["goal"] == GOAL
        ai_world.w.call("creator", "POST", f"/goals/{goal_id}/drop", json={"index": 1})
        row = goal_row(ai_world, goal_id)
        assert (row["status"], row["goal"], row["candidates"]) == ("closed", None, None)
        r = ai_world.w.call("creator", "GET", f"/goals/{goal_id}")
        assert r.json() == {"status": "closed", "candidates": [], "error": None}
        assert _detail(confirm(ai_world, goal_id)) == (422, ai_rules.NOT_READY)
