"""Claude on tasks, the pure rules — spec 012 FR-AGT-AI-01, -02, -04 to -07,
FR-AGT-ROLL-03, FR-AGT-AUTO-01, -02; contracts §8.1 to §8.3, §9.5; plan
§13.2, §14.3.

The budget takes an amount of US dollars from 0 to 10000 and is stored as
text with two decimals; a reading decides each criterion, or the outcome
when there are none; a draft reads the title and notes, a reading the
outcome, the numbered checks and the evidence note, nothing else; an answer
must give exactly one result per check; a draft is refused in contracts
§8.3's order; a stored reading is shown with each check named and its result
in words. A goal's prompt holds the goal and numbered names only; its
proposals name a person only by a number on the list. The agent approves on
a reading only when every switch is on, the task is routine, unchanged since
the reading and every check is met, and its requester is active at level 5.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from tasks_fake import AI_JOBS

from app.domain.tasks import ai_rules, outcomes
from app.schemas.tasks import TaskGoalOutput, TaskVerdictOutput

NAV, DEE = "u-nav", "u-dee"
ON = outcomes.Switches(ai=True)


def task(**values):
    return {
        "id": "t1",
        "workspace_id": None,
        "title": "Renew the TLS certificate",
        "body": "Expires 3 Nov",
        "created_by": NAV,
        "assignee_id": DEE,
        "status": "open",
        "outcome": "The site serves the renewed certificate",
        "criteria": ["Browser shows no warning", "Expiry after 2027"],
        "submitted_at": None,
        **values,
    }


def verdict_of(*items):
    return TaskVerdictOutput.model_validate(
        {"results": [{"index": i, "result": r, "reason": "Because."} for i, r in items]}
    )


class TestBudget:
    """FR-AGT-AI-04, FR-AGT-ROLL-03."""

    @pytest.mark.parametrize(
        ("value", "text"),
        [(25, "25.00"), ("25.5", "25.50"), (0, "0.00"), (10000, "10000.00"), ("25.00", "25.00")],
    )
    def test_an_amount_is_accepted_and_stored_with_two_decimals(self, value, text):
        assert ai_rules.budget_refusal(value) is None
        assert ai_rules.budget_text(value) == text

    @pytest.mark.parametrize(
        "value", [-1, 10001, True, False, "abc", None, "NaN", "Infinity", [25], {"usd": 25}]
    )
    def test_anything_else_is_refused(self, value):
        assert ai_rules.budget_refusal(value) == ai_rules.BUDGET_REFUSAL

    def test_the_sentence(self):
        assert ai_rules.BUDGET_REFUSAL == (
            "tasks_ai_budget_usd must be an amount of US dollars from 0 to 10000."
        )

    @pytest.mark.parametrize(("value", "amount"), [("25.00", "25"), ("abc", "0"), (None, "0")])
    def test_the_stored_budget_or_none(self, value, amount):
        assert ai_rules.budget_of(value) == Decimal(amount)

    def test_the_jobs_are_079s(self):
        assert ai_rules.JOBS == AI_JOBS


class TestChecks:
    """FR-AGT-AI-02 — each criterion, or the outcome alone."""

    def test_the_criteria(self):
        assert ai_rules.checks(task()) == ["Browser shows no warning", "Expiry after 2027"]

    def test_the_outcome_when_there_are_none(self):
        assert ai_rules.checks(task(criteria=[])) == ["The site serves the renewed certificate"]


class TestParts:
    """FR-AGT-AI-07 — only the task's own text."""

    def test_a_draft_reads_the_title_and_notes(self):
        assert ai_rules.draft_parts(task()) == [
            ("Task title", "Renew the TLS certificate"),
            ("Task notes", "Expires 3 Nov"),
        ]

    def test_no_notes_is_empty(self):
        assert ai_rules.draft_parts(task(body=None))[1] == ("Task notes", "")

    def test_a_reading_reads_the_outcome_the_numbered_checks_and_the_note(self):
        assert ai_rules.verdict_parts(task(), "Renewed; screenshot attached.") == [
            ("Outcome", "The site serves the renewed certificate"),
            ("Checks", "0. Browser shows no warning\n1. Expiry after 2027"),
            ("Evidence note", "Renewed; screenshot attached."),
        ]

    def test_no_name_or_email_is_added(self):
        text = repr(ai_rules.verdict_parts(task(), "Done")) + repr(ai_rules.draft_parts(task()))
        assert NAV not in text and DEE not in text and "@" not in text


class TestVerdictResults:
    """Contracts §8.7 — exactly one result per check."""

    def test_in_index_order(self):
        out = ai_rules.verdict_results(verdict_of((1, "not_met"), (0, "met")), 2)
        assert out == [
            {"index": 0, "result": "met", "reason": "Because."},
            {"index": 1, "result": "not_met", "reason": "Because."},
        ]

    @pytest.mark.parametrize(
        "items",
        [
            ((0, "met"),),
            ((0, "met"), (1, "met"), (2, "met")),
            ((0, "met"), (0, "met")),
            ((1, "met"), (2, "met")),
        ],
    )
    def test_a_missing_extra_or_repeated_index_is_invalid(self, items):
        with pytest.raises(ValueError):
            ai_rules.verdict_results(verdict_of(*items), 2)


class TestDraftRefusal:
    """Contracts §8.3, in order."""

    def test_the_requester_at_level_5_with_claude_on(self):
        assert ai_rules.draft_refusal(task(), NAV, 5, ON) is None

    @pytest.mark.parametrize(
        ("values", "actor", "level", "switches", "why"),
        [
            (
                {"workspace_id": "ws", "assignee_id": NAV},
                DEE,
                1,
                outcomes.OFF,
                (422, outcomes.CRM_TASK),
            ),
            ({"assignee_id": NAV}, DEE, 1, outcomes.OFF, (403, outcomes.REQUESTER_SETS)),
            ({"assignee_id": NAV}, NAV, 4, outcomes.OFF, (403, outcomes.NOT_ON)),
            ({"assignee_id": NAV, "status": "done"}, NAV, 5, outcomes.OFF, (422, outcomes.CLOSED)),
            (
                {"assignee_id": NAV, "submitted_at": "2026-10-20T06:30:00+00:00"},
                NAV,
                5,
                outcomes.OFF,
                (422, outcomes.SEND_BACK_FIRST),
            ),
            ({"assignee_id": NAV}, NAV, 5, outcomes.OFF, (422, ai_rules.PRIVATE)),
            ({}, NAV, 5, outcomes.OFF, (403, ai_rules.AI_OFF)),
        ],
    )
    def test_each_refusal_before_the_next(self, values, actor, level, switches, why):
        assert ai_rules.draft_refusal(task(**values), actor, level, switches) == why

    def test_the_sentences(self):
        assert ai_rules.PRIVATE == "Claude does not read a task you keep for yourself."
        assert ai_rules.AI_OFF == "Claude is not switched on for tasks."


class TestDraftState:
    """Contracts §8.1 — `sign_off.may.draft`."""

    def test_the_requester_who_may_set_the_outcome_with_claude_on(self):
        assert outcomes.state(task(), NAV, 5, True, switches=ON)["may"]["draft"] is True

    @pytest.mark.parametrize(
        ("values", "viewer", "level", "switches"),
        [
            ({}, NAV, 5, outcomes.OFF),
            ({"assignee_id": NAV}, NAV, 5, ON),
            ({}, DEE, 5, ON),
            ({}, NAV, 4, ON),
            ({"status": "done"}, NAV, 5, ON),
            ({"submitted_at": "2026-10-20T06:30:00+00:00"}, NAV, 5, ON),
        ],
    )
    def test_otherwise_not(self, values, viewer, level, switches):
        assert (
            outcomes.state(task(**values), viewer, level, True, switches=switches)["may"]["draft"]
            is False
        )


class TestPresentVerdict:
    """Contracts §8.2."""

    def test_done_names_each_check_in_words(self):
        row = {
            "status": "done",
            "model": "claude-sonnet-5-5",
            "generated_at": "2026-10-20T06:31:00+00:00",
            "results": [
                {"index": 0, "result": "met", "reason": "The note says so."},
                {"index": 1, "result": "cannot_tell", "reason": "No date given."},
            ],
            "error_public": None,
        }
        assert ai_rules.present_verdict(row, task()) == {
            "status": "done",
            "model": "claude-sonnet-5-5",
            "generated_at": "2026-10-20T06:31:00+00:00",
            "results": [
                {
                    "criterion": "Browser shows no warning",
                    "result": "met",
                    "label": "Met",
                    "reason": "The note says so.",
                },
                {
                    "criterion": "Expiry after 2027",
                    "result": "cannot_tell",
                    "label": "Cannot tell",
                    "reason": "No date given.",
                },
            ],
            "error": None,
        }

    def test_the_outcome_is_the_criterion_when_there_are_none(self):
        row = {
            "status": "done",
            "model": "m",
            "generated_at": "t",
            "results": [{"index": 0, "result": "not_met", "reason": "No."}],
        }
        [result] = ai_rules.present_verdict(row, task(criteria=[]))["results"]
        assert (result["criterion"], result["label"]) == (
            "The site serves the renewed certificate",
            "Not met",
        )

    @pytest.mark.parametrize(
        ("status", "error"), [("queued", None), ("failed", ai_rules.FAILED), ("skipped", None)]
    )
    def test_not_done_has_no_model_time_or_results(self, status, error):
        row = {"status": status, "model": None, "generated_at": None, "error_public": error}
        assert ai_rules.present_verdict(row, task()) == {
            "status": status,
            "model": None,
            "generated_at": None,
            "results": [],
            "error": error,
        }


class TestGoals:
    """FR-AGT-AUTO-02 — the prompt and the proposals."""

    def test_parts_are_the_goal_and_numbered_names(self):
        assert ai_rules.goal_parts("Launch the cohort", ["Deepika", "Arun"]) == [
            ("Goal", "Launch the cohort"),
            ("People", "1. Deepika\n2. Arun"),
        ]

    def test_candidates_name_a_person_by_their_number(self):
        output = TaskGoalOutput.model_validate(
            {
                "tasks": [
                    {
                        "title": " Book a hall ",
                        "outcome": " Hall booked ",
                        "criteria": ["a", "a"],
                        "assignee": 2,
                    },
                    {"title": "Invite", "outcome": "Invited", "criteria": [], "assignee": 3},
                    {"title": "Print", "outcome": "Printed", "criteria": []},
                ]
            }
        )
        assert ai_rules.goal_candidates(output, ["p1", "p2"]) == [
            {
                "index": 0,
                "title": "Book a hall",
                "outcome": "Hall booked",
                "criteria": ["a"],
                "assignee_id": "p2",
                "handled": False,
            },
            {
                "index": 1,
                "title": "Invite",
                "outcome": "Invited",
                "criteria": [],
                "assignee_id": None,
                "handled": False,
            },
            {
                "index": 2,
                "title": "Print",
                "outcome": "Printed",
                "criteria": [],
                "assignee_id": None,
                "handled": False,
            },
        ]

    @pytest.mark.parametrize(("title", "outcome"), [("  ", "Hall booked"), ("Book a hall", " ")])
    def test_a_blank_title_or_outcome_is_an_invalid_answer(self, title, outcome):
        output = TaskGoalOutput.model_validate(
            {"tasks": [{"title": title, "outcome": outcome, "criteria": []}]}
        )
        with pytest.raises(ValueError):
            ai_rules.goal_candidates(output, [])

    def test_the_instruction_limits_and_the_busy_sentence(self):
        assert "at most eight tasks" in ai_rules.GOAL_INSTRUCTION
        assert "Use only people from the list." in ai_rules.GOAL_INSTRUCTION
        assert ai_rules.GOAL_BUSY == "Your last goal is still being read; try again in a minute."


ALL_ON = outcomes.Switches(followups=True, ai=True, approvals=True)
AT = "2026-10-20T06:30:00+00:00"


def routine_task(**values):
    return task(
        **{"routine": True, "status": "waiting", "submitted_at": AT, "updated_at": AT, **values}
    )


def reading(*results, **values):
    return {
        "status": "done",
        "approved_at": None,
        "submitted_at": AT,
        "task_updated_at": AT,
        "results": [{"index": i, "result": r, "reason": "Because."} for i, r in enumerate(results)],
        **values,
    }


class TestAutoApproval:
    """FR-AGT-AUTO-01 — each reason code, in order."""

    def why(self, t=None, v=None, *, switches=ALL_ON, active=True, level=5):
        return ai_rules.auto_approval_refusal(
            t or routine_task(),
            v or reading("met", "met"),
            switches=switches,
            requester_active=active,
            requester_level=level,
        )

    def test_every_check_met_approves(self):
        assert self.why() is None

    def test_the_same_time_written_another_way_is_unchanged(self):
        assert (
            self.why(v=reading("met", "met", task_updated_at="2026-10-20T12:00:00+05:30")) is None
        )

    @pytest.mark.parametrize(
        "switches",
        [
            outcomes.OFF,
            outcomes.Switches(ai=True, approvals=True),
            outcomes.Switches(followups=True, approvals=True),
            outcomes.Switches(followups=True, ai=True),
        ],
    )
    def test_off(self, switches):
        assert self.why(switches=switches) == "off"

    def test_not_routine(self):
        assert self.why(routine_task(routine=False)) == "not_routine"

    @pytest.mark.parametrize(
        "values", [{"status": "failed"}, {"status": "skipped"}, {"approved_at": AT}]
    )
    def test_not_read(self, values):
        assert self.why(v=reading("met", "met", **values)) == "not_read"

    @pytest.mark.parametrize(
        "values",
        [
            {"status": "done"},
            {"status": "cancelled"},
            {"submitted_at": "2026-10-21T06:30:00+00:00"},
            {"submitted_at": None, "status": "open"},
            {"updated_at": "2026-10-20T07:00:00+00:00"},
        ],
    )
    def test_changed(self, values):
        assert self.why(routine_task(**values)) == "changed"

    @pytest.mark.parametrize(
        "results",
        [("met",), ("met", "not_met"), ("met", "cannot_tell"), ("met", "met", "met")],
    )
    def test_not_all_met(self, results):
        assert self.why(v=reading(*results)) == "not_all_met"

    def test_the_outcome_alone_is_one_check(self):
        assert self.why(routine_task(criteria=[]), reading("met")) is None

    @pytest.mark.parametrize(("active", "level"), [(False, 5), (True, 4)])
    def test_requester(self, active, level):
        assert self.why(active=active, level=level) == "requester"

    def test_the_order(self):
        assert self.why(routine_task(routine=False), switches=outcomes.OFF) == "off"
        assert self.why(routine_task(routine=False), reading("not_met")) == "not_routine"
        assert self.why(routine_task(status="done"), reading("not_met"), active=False) == "changed"
        assert self.why(v=reading("not_met", "met"), active=False) == "not_all_met"
