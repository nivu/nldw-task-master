"""Claude on tasks, the jobs — spec 012 FR-AGT-AI-01, -02, -04 to -06,
FR-AGT-ROLL-02; plan §13.6.

Chitra (level 5) asks; Arun does. `AiWorld` is `TaskWorld` with `tasks_ai`
on, a USD 25 budget, the CRM's price rates, a fixed clock, and every queued
job recorded by `CapturedCelery` (`dispatch.fire_and_forget` runs at once
here). `FakeClaude` answers; no test calls Claude.

- A draft reads the task's title and notes and fills a row only its
  requester reads; the task is unchanged (FR-AGT-AI-01).
- A submission queues one reading, of that submission only; a reading whose
  submission was replaced, whose evidence note is gone, or whose task became
  private is skipped without a call (FR-AGT-AI-02, -05).
- A requester lowered below level 5 or deactivated after the submission
  stops the reading (FR-AGT-ROLL-02).
- The budget, the rates, the key, a failure and the time limit each end the
  row with its sentence (FR-AGT-AI-04, -06); the sweep fails what waited 30
  minutes and deletes drafts after 24 hours.
- No task job writes a `crm_ai_usage` row (S3 gate).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from crm_ai_fakes import FAIL, INVALID, TIMEOUT, CapturedCelery, FakeClaude
from tasks_fake import ID, NOW, TaskWorld

from app.config import settings as config
from app.domain.tasks import ai_rules, outcomes, service
from app.services import dispatch, settings_store
from app.services.crm import claude
from app.services.tasks import ai_budget, ai_jobs, store
from app.tasks import task_ai, task_jobs

OUTCOME = "The site serves a valid certificate until December 2027"
CRITERIA = ["Browser shows no warning", "Expiry date is in the ops calendar"]
NOTE = "Renewed, expires 3 Dec 2027."
DRAFT = {"outcome": "  The certificate is renewed  ", "criteria": ["No warning", "No warning "]}
MET = {
    "results": [
        {"index": 0, "result": "met", "reason": "The note says it was renewed."},
        {"index": 1, "result": "cannot_tell", "reason": "The note does not mention it."},
    ]
}


class AiWorld:
    def __init__(self, monkeypatch) -> None:
        w = self.w = TaskWorld(monkeypatch)
        self.monkeypatch = monkeypatch
        w.fake.profiles[ID["creator"]]["tasks_level"] = 5
        self.store = w.fake.tasks
        self.store.agent_switches = outcomes.Switches(ai=True)
        self.settings = {"tasks_ai_budget_usd": "25.00"}
        monkeypatch.setattr(
            settings_store, "get", lambda key, default=None: self.settings.get(key, default)
        )
        monkeypatch.setattr(config, "CRM_AI_INPUT_USD_PER_MTOK", Decimal("3"))
        monkeypatch.setattr(config, "CRM_AI_OUTPUT_USD_PER_MTOK", Decimal("15"))
        monkeypatch.setattr(ai_budget, "_now", lambda: NOW)
        monkeypatch.setattr(ai_jobs, "_now", lambda: NOW)
        self.celery = CapturedCelery().install(monkeypatch)
        monkeypatch.setattr(
            dispatch,
            "fire_and_forget",
            lambda task, *args, label="task", **kwargs: task.delay(*args, **kwargs),
        )

    def claude(self, *script, **kwargs) -> FakeClaude:
        return FakeClaude(*script, **kwargs).install(self.monkeypatch)

    def asked(self, **body) -> dict:
        """Chitra's task for Arun, with an outcome and two criteria."""
        task = self.w.add(
            "creator", **{"assignee_id": "assignee", "title": "Renew the cert", **body}
        )
        r = self.w.call(
            "creator", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME, "criteria": CRITERIA}
        )
        assert r.status_code == 200, r.text
        return r.json()

    def submitted(self, **body) -> dict:
        task = self.asked(**body)
        r = self.w.call("assignee", "POST", f"/{task['id']}/submit", json={"note": NOTE})
        assert r.status_code == 200, r.text
        return r.json()

    def draft_id(self, task: dict, who: str = "creator") -> str:
        r = self.w.call(who, "POST", f"/{task['id']}/draft-outcome")
        assert r.status_code == 202, r.text
        return r.json()["draft_id"]

    def verdict_ids(self) -> list[str]:
        return [s["args"][0] for s in self.celery.named("crm_ai.task_verdict")]

    @property
    def drafts(self) -> dict[str, dict]:
        return self.store.rows["task_drafts"]

    @property
    def verdicts(self) -> dict[str, dict]:
        return self.store.rows["task_verdicts"]

    def row(self, table: str, row_id: str) -> dict:
        return self.store.rows[table][row_id]


@pytest.fixture
def ai_world(monkeypatch) -> AiWorld:
    return AiWorld(monkeypatch)


class TestDraft:
    """FR-AGT-AI-01."""

    def test_a_draft_is_made_and_nothing_is_saved(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew", notes="By Nov")
        before = dict(ai_world.w.tasks[task["id"]])
        draft_id = ai_world.draft_id(task)
        ai_world.claude(DRAFT)
        assert task_ai.task_draft(draft_id) == {"draft_id": draft_id, "status": "done"}
        row = ai_world.row("task_drafts", draft_id)
        assert (row["status"], row["outcome"], row["criteria"]) == (
            "done",
            "The certificate is renewed",
            ["No warning"],
        )
        assert row["finished_at"] == NOW.isoformat()
        assert ai_world.w.tasks[task["id"]] == before

    def test_it_reads_the_title_and_notes_only(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew", notes="By Nov")
        fake = ai_world.claude(DRAFT)
        ai_jobs.draft(ai_world.draft_id(task))
        [call] = fake.calls
        assert (call["job"], call["workspace"]) == ("task_draft", "tasks")
        assert call["user"] == (
            '<data source="Task title">\nRenew\n</data>\n\n'
            '<data source="Task notes">\nBy Nov\n</data>'
        )
        assert ID["creator"] not in call["user"] and "@" not in call["user"]

    def test_a_task_that_became_private_is_not_read(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew")
        draft_id = ai_world.draft_id(task)
        ai_world.w.tasks[task["id"]]["assignee_id"] = ID["creator"]
        fake = ai_world.claude()
        ai_jobs.draft(draft_id)
        row = ai_world.row("task_drafts", draft_id)
        assert (row["status"], row["error_public"]) == ("skipped", ai_rules.PRIVATE)
        assert fake.calls == []

    def test_a_deleted_task_is_not_read(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew")
        draft_id = ai_world.draft_id(task)
        ai_world.w.tasks[task["id"]]["deleted_at"] = NOW.isoformat()
        fake = ai_world.claude()
        ai_jobs.draft(draft_id)
        assert ai_world.row("task_drafts", draft_id)["status"] == "skipped"
        assert fake.calls == []

    def test_a_finished_draft_is_not_run_again(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew")
        draft_id = ai_world.draft_id(task)
        ai_world.claude(DRAFT)
        ai_jobs.draft(draft_id)
        fake = ai_world.claude()
        assert ai_jobs.draft(draft_id) == {"draft_id": draft_id, "status": "done"}
        assert fake.calls == []

    def test_a_blank_answer_fails(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew")
        draft_id = ai_world.draft_id(task)
        ai_world.claude({"outcome": "   ", "criteria": []})
        ai_jobs.draft(draft_id)
        row = ai_world.row("task_drafts", draft_id)
        assert (row["status"], row["error_public"]) == ("failed", ai_rules.FAILED)


class TestVerdict:
    """FR-AGT-AI-02, -05."""

    def test_a_submission_queues_one_reading_by_id(self, ai_world):
        task = ai_world.submitted()
        [sent] = ai_world.celery.named("crm_ai.task_verdict")
        [row] = ai_world.verdicts.values()
        assert sent["args"] == [row["id"]] and sent["kwargs"] == {}
        assert (row["task_id"], row["status"]) == (task["id"], "queued")
        assert row["submitted_at"] == task["sign_off"]["submitted_at"]
        evidence = ai_world.store.rows["task_comments"][row["evidence_id"]]
        assert (evidence["kind"], evidence["body"]) == ("evidence", NOTE)
        assert row["task_updated_at"] == str(ai_world.w.tasks[task["id"]]["updated_at"])

    def test_a_reading_that_cannot_be_queued_leaves_the_submission(self, ai_world, caplog):
        def down(*args):
            raise RuntimeError("PostgREST is down")

        ai_world.monkeypatch.setattr(store, "claim_verdict", down)
        task = ai_world.asked()
        r = ai_world.w.call("assignee", "POST", f"/{task['id']}/submit", json={"note": NOTE})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "waiting"
        assert ai_world.celery.sent == []
        assert "task_ai_verdict_not_queued" in caplog.text and NOTE not in caplog.text

    def test_the_reading_is_stored_with_its_model_and_time(self, ai_world):
        ai_world.submitted()
        [verdict_id] = ai_world.verdict_ids()
        ai_world.claude(MET)
        assert task_ai.task_verdict(verdict_id) == {"verdict_id": verdict_id, "status": "done"}
        row = ai_world.row("task_verdicts", verdict_id)
        assert row["results"] == [
            {"index": 0, "result": "met", "reason": "The note says it was renewed."},
            {"index": 1, "result": "cannot_tell", "reason": "The note does not mention it."},
        ]
        assert (row["model"], row["generated_at"]) == ("claude-sonnet-5-5", NOW.isoformat())

    def test_it_reads_the_outcome_the_checks_and_the_note(self, ai_world):
        ai_world.submitted()
        fake = ai_world.claude(MET)
        ai_jobs.verdict(ai_world.verdict_ids()[0])
        [call] = fake.calls
        assert call["system"].endswith(ai_rules.VERDICT_INSTRUCTION)
        assert call["user"] == (
            f'<data source="Outcome">\n{OUTCOME}\n</data>\n\n'
            f'<data source="Checks">\n0. {CRITERIA[0]}\n1. {CRITERIA[1]}\n</data>\n\n'
            f'<data source="Evidence note">\n{NOTE}\n</data>'
        )

    def test_the_outcome_alone_when_there_are_no_criteria(self, ai_world):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew")
        ai_world.w.call("creator", "PATCH", f"/{task['id']}", json={"outcome": OUTCOME})
        ai_world.w.call("assignee", "POST", f"/{task['id']}/submit", json={"note": NOTE})
        fake = ai_world.claude({"results": [{"index": 0, "result": "met", "reason": "Yes."}]})
        ai_jobs.verdict(ai_world.verdict_ids()[0])
        assert f"0. {OUTCOME}" in fake.calls[0]["user"]

    def test_one_result_per_check(self, ai_world):
        ai_world.submitted()
        [verdict_id] = ai_world.verdict_ids()
        short = {"results": [{"index": 0, "result": "met", "reason": "Yes."}]}
        fake = ai_world.claude(short, short)
        ai_jobs.verdict(verdict_id)
        row = ai_world.row("task_verdicts", verdict_id)
        assert (row["status"], row["error_public"], row["results"]) == (
            "failed",
            ai_rules.FAILED,
            None,
        )
        assert len(fake.calls) == 2

    def test_only_the_current_submission_is_read(self, ai_world):
        task = ai_world.submitted()
        r = ai_world.w.call("creator", "POST", f"/{task['id']}/send-back", json={"note": "Date?"})
        assert r.status_code == 200, r.text
        # A later clock, so the second submission is a new one.
        later = NOW + timedelta(minutes=5)
        ai_world.monkeypatch.setattr(service, "_now", lambda: later)
        r = ai_world.w.call("assignee", "POST", f"/{task['id']}/submit", json={"note": NOTE})
        assert r.status_code == 200, r.text
        first, second = ai_world.verdict_ids()
        fake = ai_world.claude(MET)
        ai_jobs.verdict(first)
        assert ai_world.row("task_verdicts", first)["status"] == "skipped"
        assert fake.calls == []
        ai_jobs.verdict(second)
        assert ai_world.row("task_verdicts", second)["status"] == "done"

    def test_a_reading_whose_evidence_is_gone_is_skipped(self, ai_world):
        ai_world.submitted()
        [verdict_id] = ai_world.verdict_ids()
        evidence_id = ai_world.row("task_verdicts", verdict_id)["evidence_id"]
        ai_world.store.rows["task_comments"][evidence_id]["deleted_at"] = NOW.isoformat()
        fake = ai_world.claude()
        ai_jobs.verdict(verdict_id)
        row = ai_world.row("task_verdicts", verdict_id)
        assert (row["status"], row["error_public"]) == ("skipped", None)
        assert fake.calls == []

    def test_a_task_that_became_private_is_not_read(self, ai_world):
        task = ai_world.submitted()
        [verdict_id] = ai_world.verdict_ids()
        ai_world.w.tasks[task["id"]]["assignee_id"] = ID["creator"]
        fake = ai_world.claude()
        ai_jobs.verdict(verdict_id)
        row = ai_world.row("task_verdicts", verdict_id)
        assert (row["status"], row["error_public"]) == ("skipped", ai_rules.PRIVATE)
        assert fake.calls == []

    def test_nothing_is_queued_while_claude_is_off(self, ai_world):
        ai_world.store.agent_switches = outcomes.OFF
        ai_world.submitted()
        assert ai_world.verdicts == {} and ai_world.celery.sent == []

    def test_no_crm_usage_row(self, ai_world):
        ai_world.submitted()
        ai_world.claude(MET)
        ai_jobs.verdict(ai_world.verdict_ids()[0])
        assert ai_world.store.rows.get("crm_ai_usage", {}) == {}
        assert [u["job"] for u in ai_world.store.rows["task_ai_usage"].values()] == ["task_verdict"]


class TestRequesterLevel:
    """FR-AGT-ROLL-02, FR-AGT-AI-02 — the requester's level, at submit and at read."""

    def test_a_requester_below_level_5_queues_nothing(self, ai_world):
        task = ai_world.asked()
        ai_world.w.fake.profiles[ID["creator"]]["tasks_level"] = 4
        r = ai_world.w.call("assignee", "POST", f"/{task['id']}/submit", json={"note": NOTE})
        assert r.status_code == 200, r.text
        assert ai_world.verdicts == {} and ai_world.celery.sent == []

    @pytest.mark.parametrize(("field", "value"), [("tasks_level", 4), ("is_active", False)])
    def test_lowered_or_deactivated_after_the_submission_is_skipped(self, ai_world, field, value):
        ai_world.submitted()
        [verdict_id] = ai_world.verdict_ids()
        ai_world.w.fake.profiles[ID["creator"]][field] = value
        fake = ai_world.claude()
        ai_jobs.verdict(verdict_id)
        row = ai_world.row("task_verdicts", verdict_id)
        assert (row["status"], row["error_public"]) == ("skipped", None)
        assert fake.calls == []

    @pytest.mark.parametrize(("field", "value"), [("tasks_level", 4), ("is_active", False)])
    def test_a_draft_whose_asker_was_lowered_or_deactivated_is_skipped(
        self, ai_world, field, value
    ):
        task = ai_world.w.add("creator", assignee_id="assignee", title="Renew")
        draft_id = ai_world.draft_id(task)
        ai_world.w.fake.profiles[ID["creator"]][field] = value
        fake = ai_world.claude()
        ai_jobs.draft(draft_id)
        row = ai_world.row("task_drafts", draft_id)
        assert (row["status"], row["error_public"]) == (
            "skipped",
            outcomes.NOT_ON if field == "tasks_level" else None,
        )
        assert fake.calls == [] and ai_world.store.rows.get("task_ai_usage", {}) == {}

    def test_the_default_level_counts(self, ai_world):
        ai_world.submitted()
        [verdict_id] = ai_world.verdict_ids()
        ai_world.w.fake.profiles[ID["creator"]]["tasks_level"] = None
        ai_world.store.default = 5
        ai_world.claude(MET)
        ai_jobs.verdict(verdict_id)
        assert ai_world.row("task_verdicts", verdict_id)["status"] == "done"


def _both(ai_world: AiWorld) -> tuple[str, str]:
    """A queued draft and a queued reading."""
    task = ai_world.w.add("creator", assignee_id="assignee", title="Renew")
    draft_id = ai_world.draft_id(task)
    ai_world.submitted()
    return draft_id, ai_world.verdict_ids()[0]


def _ends(ai_world: AiWorld, draft_id: str, verdict_id: str) -> list[tuple[str, str | None]]:
    ai_jobs.draft(draft_id)
    ai_jobs.verdict(verdict_id)
    return [
        (r["status"], r["error_public"])
        for r in (ai_world.row("task_drafts", draft_id), ai_world.row("task_verdicts", verdict_id))
    ]


class TestSkippedAndFailed:
    """FR-AGT-AI-04, -06 — each ends with its sentence; sign-off goes on."""

    def test_the_budget_spent(self, ai_world):
        ids = _both(ai_world)
        ai_world.settings["tasks_ai_budget_usd"] = "0.00"
        fake = ai_world.claude()
        assert _ends(ai_world, *ids) == [("skipped", ai_rules.BUDGET_SPENT)] * 2
        assert fake.calls == []

    def test_switched_off_after_queuing(self, ai_world):
        ids = _both(ai_world)
        ai_world.store.agent_switches = outcomes.OFF
        assert _ends(ai_world, *ids) == [("skipped", ai_rules.AI_OFF)] * 2

    def test_the_rates_unset(self, ai_world):
        ids = _both(ai_world)
        ai_world.monkeypatch.setattr(config, "CRM_AI_INPUT_USD_PER_MTOK", None)
        assert _ends(ai_world, *ids) == [("skipped", ai_rules.RATES_UNSET)] * 2

    def test_no_key(self, ai_world):
        ids = _both(ai_world)
        ai_world.claude(default=claude.NotConfigured("The Claude key is not set in this process."))
        assert _ends(ai_world, *ids) == [("skipped", ai_rules.NOT_SET_UP)] * 2

    @pytest.mark.parametrize("entry", [TIMEOUT, FAIL, INVALID])
    def test_a_failure(self, ai_world, entry):
        ids = _both(ai_world)
        ai_world.claude(default=entry)
        assert _ends(ai_world, *ids) == [("failed", ai_rules.FAILED)] * 2

    def test_the_time_limit(self, ai_world):
        ids = _both(ai_world)
        ai_world.claude(default=SoftTimeLimitExceeded())
        assert _ends(ai_world, *ids) == [("failed", ai_rules.LATE)] * 2

    def test_sign_off_works_without_it(self, ai_world):
        task = ai_world.submitted()
        ai_world.claude(default=FAIL)
        ai_jobs.verdict(ai_world.verdict_ids()[0])
        r = ai_world.w.call("creator", "POST", f"/{task['id']}/complete")
        assert (r.status_code, r.json()["status"]) == (200, "done")


class TestSweep:
    """FR-AGT-AI-06 — 30 minutes queued fails; drafts go after 24 hours."""

    def test_what_waited_30_minutes_fails_late(self, ai_world):
        draft_id, verdict_id = _both(ai_world)
        assert ai_jobs.sweep(NOW + timedelta(minutes=29)) == {
            "expired_drafts": 0,
            "expired_verdicts": 0,
            "deleted_drafts": 0,
        }
        assert ai_jobs.sweep(NOW + timedelta(minutes=31)) == {
            "expired_drafts": 1,
            "expired_verdicts": 1,
            "deleted_drafts": 0,
        }
        assert ai_world.row("task_drafts", draft_id)["error_public"] == ai_rules.LATE
        assert ai_world.row("task_verdicts", verdict_id)["status"] == "failed"
        fake = ai_world.claude()
        ai_jobs.draft(draft_id)
        ai_jobs.verdict(verdict_id)
        assert fake.calls == []

    def test_a_job_starting_too_near_the_sweep_does_not_call_claude(self, ai_world):
        draft_id, verdict_id = _both(ai_world)
        ai_world.monkeypatch.setattr(ai_jobs, "_now", lambda: NOW + timedelta(minutes=27))
        fake = ai_world.claude()
        assert _ends(ai_world, draft_id, verdict_id) == [("failed", ai_rules.LATE)] * 2
        assert fake.calls == [] and ai_world.store.rows.get("task_ai_usage", {}) == {}

    def test_a_job_starting_in_time_calls_claude(self, ai_world):
        draft_id, verdict_id = _both(ai_world)
        ai_world.monkeypatch.setattr(ai_jobs, "_now", lambda: NOW + timedelta(minutes=26))
        ai_world.claude(DRAFT, MET)
        assert [s for s, _ in _ends(ai_world, draft_id, verdict_id)] == ["done", "done"]

    def test_drafts_go_after_24_hours_and_readings_stay(self, ai_world):
        draft_id, verdict_id = _both(ai_world)
        out = ai_jobs.sweep(NOW + timedelta(hours=24, minutes=1))
        assert out["deleted_drafts"] == 1
        assert draft_id not in ai_world.drafts and verdict_id in ai_world.verdicts

    def test_the_beat_task(self, ai_world, monkeypatch):
        _both(ai_world)
        monkeypatch.setattr(ai_jobs, "_now", lambda: NOW + timedelta(hours=25))
        assert task_jobs.ai_sweep() == {
            "expired_drafts": 1,
            "expired_verdicts": 1,
            "deleted_drafts": 1,
        }


GOAL = "Launch the Academy's January cohort"
PROPOSALS = {
    "tasks": [
        {
            "title": "Book the hall",
            "outcome": "The hall is booked for 12 January",
            "criteria": ["Booking confirmed by email"],
            "assignee": 1,
        },
        {"title": "Invite the cohort", "outcome": "Invitations sent", "criteria": []},
    ]
}


class TestGoal:
    """FR-AGT-AUTO-02 — one queued goal: proposals naming people by number."""

    @pytest.fixture(autouse=True)
    def _on(self, ai_world):
        ai_world.store.agent_switches = outcomes.Switches(ai=True, approvals=True)

    def _goal_id(self, ai_world: AiWorld) -> str:
        r = ai_world.w.call("creator", "POST", "/goals", json={"goal": GOAL})
        assert r.status_code == 202, r.text
        return r.json()["goal_id"]

    def test_queued_by_id_on_the_crm_ai_queue(self, ai_world):
        goal_id = self._goal_id(ai_world)
        [sent] = ai_world.celery.named("crm_ai.task_goal")
        assert (sent["args"], sent["kwargs"]) == ([goal_id], {})

    def test_proposals_are_ready_with_the_person_their_number_names(self, ai_world):
        goal_id = self._goal_id(ai_world)
        fake = ai_world.claude(PROPOSALS)
        assert task_ai.task_goal(goal_id) == {"goal_id": goal_id, "status": "ready"}
        row = ai_world.row("task_goals", goal_id)
        [call] = fake.calls
        names = call["user"].split('<data source="People">\n')[1].split("\n</data>")[0]
        first = names.splitlines()[0].split(". ", 1)[1]
        [first_id] = [p for p, v in ai_world.w.fake.profiles.items() if v["display_name"] == first]
        assert row["candidates"] == [
            {
                "index": 0,
                "title": "Book the hall",
                "outcome": "The hall is booked for 12 January",
                "criteria": ["Booking confirmed by email"],
                "assignee_id": first_id,
                "handled": False,
            },
            {
                "index": 1,
                "title": "Invite the cohort",
                "outcome": "Invitations sent",
                "criteria": [],
                "assignee_id": None,
                "handled": False,
            },
        ]
        assert row["finished_at"] == NOW.isoformat()

    def test_it_sends_the_goal_and_names_only(self, ai_world):
        goal_id = self._goal_id(ai_world)
        fake = ai_world.claude(PROPOSALS)
        ai_jobs.goal(goal_id)
        [call] = fake.calls
        assert call["job"] == "task_goal"
        assert call["system"].endswith(ai_rules.GOAL_INSTRUCTION)
        assert call["user"].startswith(f'<data source="Goal">\n{GOAL}\n</data>')
        assert "1. " in call["user"] and "@" not in call["user"]
        assert ID["assignee"] not in call["user"]
        [usage] = ai_world.store.rows["task_ai_usage"].values()
        assert (usage["job"], usage["outcome"]) == ("task_goal", "ok")

    @pytest.mark.parametrize(
        ("change", "sentence"),
        [
            ("inactive", None),
            ("below_5", outcomes.NOT_ON),
            ("off", outcomes.PLAN_OFF),
        ],
    )
    def test_skipped_without_a_call(self, ai_world, change, sentence):
        goal_id = self._goal_id(ai_world)
        if change == "inactive":
            ai_world.w.fake.profiles[ID["creator"]]["is_active"] = False
        elif change == "below_5":
            ai_world.w.fake.profiles[ID["creator"]]["tasks_level"] = 4
        else:
            ai_world.store.agent_switches = outcomes.Switches(ai=True)
        fake = ai_world.claude()
        ai_jobs.goal(goal_id)
        row = ai_world.row("task_goals", goal_id)
        assert (row["status"], row["error_public"]) == ("skipped", sentence)
        assert fake.calls == []

    @pytest.mark.parametrize(
        ("entry", "sentence"), [(FAIL, ai_rules.FAILED), (INVALID, ai_rules.FAILED)]
    )
    def test_a_failure(self, ai_world, entry, sentence):
        goal_id = self._goal_id(ai_world)
        ai_world.claude(default=entry)
        ai_jobs.goal(goal_id)
        row = ai_world.row("task_goals", goal_id)
        assert (row["status"], row["error_public"], row["candidates"]) == ("failed", sentence, None)

    def test_a_finished_goal_is_not_run_again(self, ai_world):
        goal_id = self._goal_id(ai_world)
        ai_world.claude(PROPOSALS)
        ai_jobs.goal(goal_id)
        fake = ai_world.claude()
        assert ai_jobs.goal(goal_id) == {"goal_id": goal_id, "status": "ready"}
        assert fake.calls == []

    def test_the_sweep_fails_a_late_goal_and_deletes_old_ones(self, ai_world):
        goal_id = self._goal_id(ai_world)
        ai_jobs.sweep(NOW + timedelta(minutes=31))
        row = ai_world.row("task_goals", goal_id)
        assert (row["status"], row["error_public"]) == ("failed", ai_rules.LATE)
        ai_jobs.sweep(NOW + timedelta(hours=24, minutes=1))
        assert goal_id not in ai_world.store.rows["task_goals"]

    def test_nothing_in_the_logs_but_ids(self, ai_world, caplog):
        goal_id = self._goal_id(ai_world)
        ai_world.claude(PROPOSALS)
        with caplog.at_level("INFO"):
            ai_jobs.goal(goal_id)
        assert goal_id in caplog.text
        assert "Launch" not in caplog.text and "Book the hall" not in caplog.text
