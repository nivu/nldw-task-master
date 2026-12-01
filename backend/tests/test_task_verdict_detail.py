"""Claude's reading in the task panel — spec 012 FR-AGT-AI-02, -06;
contracts §8.2; plan §13.5.

`GET /tasks/{id}` carries `verdict` while the task is submitted and a
reading of that submission exists, for everyone who can see the task: each
check named, its result in words and the reason, with the model and time
once done. A new submission has its own reading; once sent back or approved
there is none; while `tasks_ai` is off none is shown.
"""

from __future__ import annotations

import pytest
from test_task_ai_jobs import MET, AiWorld

from app.domain.tasks import outcomes
from app.services.tasks import ai_jobs


@pytest.fixture
def ai_world(monkeypatch) -> AiWorld:
    return AiWorld(monkeypatch)


def _verdict(ai_world: AiWorld, who: str, task: dict):
    r = ai_world.w.call(who, "GET", f"/{task['id']}")
    assert r.status_code == 200, r.text
    return r.json()["verdict"]


class TestShown:
    def test_queued(self, ai_world):
        task = ai_world.submitted()
        assert _verdict(ai_world, "creator", task) == {
            "status": "queued",
            "model": None,
            "generated_at": None,
            "results": [],
            "error": None,
        }

    @pytest.mark.parametrize("who", ["creator", "assignee"])
    def test_done_to_everyone_who_sees_the_task(self, ai_world, who):
        task = ai_world.submitted()
        ai_world.claude(MET)
        ai_jobs.verdict(ai_world.verdict_ids()[0])
        assert _verdict(ai_world, who, task) == {
            "status": "done",
            "model": "claude-sonnet-5-5",
            "generated_at": ai_world.row("task_verdicts", ai_world.verdict_ids()[0])[
                "generated_at"
            ],
            "results": [
                {
                    "criterion": "Browser shows no warning",
                    "result": "met",
                    "label": "Met",
                    "reason": "The note says it was renewed.",
                },
                {
                    "criterion": "Expiry date is in the ops calendar",
                    "result": "cannot_tell",
                    "label": "Cannot tell",
                    "reason": "The note does not mention it.",
                },
            ],
            "error": None,
        }

    def test_a_failure_shows_its_sentence(self, ai_world):
        task = ai_world.submitted()
        ai_world.settings["tasks_ai_budget_usd"] = "0.00"
        ai_jobs.verdict(ai_world.verdict_ids()[0])
        out = _verdict(ai_world, "creator", task)
        assert (out["status"], out["error"]) == (
            "skipped",
            "This month's tasks AI budget is spent; sign-off works without it.",
        )


class TestNotShown:
    def test_not_submitted(self, ai_world):
        task = ai_world.asked()
        assert _verdict(ai_world, "creator", task) is None

    def test_after_send_back(self, ai_world):
        task = ai_world.submitted()
        ai_world.w.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "Date?"})
        assert _verdict(ai_world, "creator", task) is None

    def test_after_approval(self, ai_world):
        task = ai_world.submitted()
        ai_world.w.call("creator", "POST", f"/{task['id']}/complete")
        assert _verdict(ai_world, "creator", task) is None

    def test_while_claude_is_off(self, ai_world):
        task = ai_world.submitted()
        ai_world.claude(MET)
        ai_jobs.verdict(ai_world.verdict_ids()[0])
        ai_world.store.agent_switches = outcomes.OFF
        assert _verdict(ai_world, "creator", task) is None
