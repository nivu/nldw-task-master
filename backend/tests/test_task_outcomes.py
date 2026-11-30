"""Outcomes and sign-off, the pure rules — spec 012 FR-AGT-OUT-01 to -03,
FR-AGT-REV-01 to -09; `domain/tasks/outcomes`.

Nav asked for the task; Dee is doing it.
"""

from __future__ import annotations

import pytest

from app.domain.tasks import outcomes

NAV, DEE, EVE = "nav", "dee", "eve"


def task(**values) -> dict:
    return {
        "workspace_id": None,
        "created_by": NAV,
        "assignee_id": DEE,
        "status": "open",
        "outcome": "The site serves a valid certificate",
        "criteria": ["No browser warning"],
        "submitted_at": None,
        **values,
    }


SUBMITTED = {"status": "waiting", "submitted_at": "2026-10-20T06:30:00+00:00"}


class TestClean:
    """FR-AGT-OUT-01."""

    def test_trims_and_drops_exact_repeats(self):
        assert outcomes.clean("  Cert renewed ", [" a ", "b", "a"]) == ("Cert renewed", ["a", "b"])

    @pytest.mark.parametrize("outcome", [None, "", "   "])
    def test_a_blank_outcome_is_none(self, outcome):
        assert outcomes.clean(outcome, []) == (None, [])

    @pytest.mark.parametrize(
        ("outcome", "criteria", "sentence"),
        [
            ("x" * 501, [], "An outcome can be at most 500 characters."),
            ("ok", ["a", " "], "A criterion cannot be empty."),
            ("ok", ["x" * 201], "A criterion can be at most 200 characters."),
            ("ok", list("abcdef"), "A task can have at most 5 criteria."),
            (None, ["a"], "Criteria need an outcome."),
        ],
    )
    def test_refusals(self, outcome, criteria, sentence):
        with pytest.raises(ValueError, match=sentence):
            outcomes.clean(outcome, criteria)

    def test_five_criteria_of_200_characters_are_allowed(self):
        five = [str(n) * 200 for n in range(5)]
        assert outcomes.clean("x" * 500, five) == ("x" * 500, five)


class TestMerged:
    def test_criteria_alone_keep_the_outcome(self):
        assert outcomes.merged(task(), {"criteria": ["b"]}) == {
            "outcome": "The site serves a valid certificate",
            "criteria": ["b"],
        }

    def test_an_outcome_alone_keeps_the_criteria(self):
        assert outcomes.merged(task(), {"outcome": "New"})["criteria"] == ["No browser warning"]

    @pytest.mark.parametrize("gone", [None, "  "])
    def test_removing_the_outcome_removes_its_criteria(self, gone):
        assert outcomes.merged(task(), {"outcome": gone}) == {"outcome": None, "criteria": []}

    def test_removing_the_outcome_while_sending_criteria_is_refused(self):
        with pytest.raises(ValueError, match="Criteria need an outcome."):
            outcomes.merged(task(), {"outcome": None, "criteria": ["a"]})


class TestNeedsSignOff:
    """FR-AGT-REV-01, -07."""

    def test_an_outcome_someone_else_is_doing(self):
        assert outcomes.needs_sign_off(task(), True)

    @pytest.mark.parametrize(
        "values",
        [{"outcome": None}, {"assignee_id": NAV}, {"created_by": None}],
    )
    def test_not_without_an_outcome_another_doer_or_a_requester(self, values):
        assert not outcomes.needs_sign_off(task(**values), True)

    def test_not_when_the_requester_has_left(self):
        assert not outcomes.needs_sign_off(task(), False)


class TestSettingTheOutcome:
    """FR-AGT-OUT-02, -03."""

    def test_the_requester_at_level_5(self):
        assert outcomes.change_refusal(task(), NAV, 5) is None

    @pytest.mark.parametrize(
        ("values", "who", "level", "refusal"),
        [
            ({"workspace_id": "ws"}, NAV, 5, (422, outcomes.CRM_TASK)),
            ({}, DEE, 5, (403, outcomes.REQUESTER_SETS)),
            ({}, EVE, 5, (403, outcomes.REQUESTER_SETS)),
            ({}, NAV, 4, (403, outcomes.NOT_ON)),
            ({"status": "done"}, NAV, 5, (422, outcomes.CLOSED)),
            ({"status": "cancelled"}, NAV, 5, (422, outcomes.CLOSED)),
            (SUBMITTED, NAV, 5, (422, outcomes.SEND_BACK_FIRST)),
        ],
    )
    def test_refusals(self, values, who, level, refusal):
        assert outcomes.change_refusal(task(**values), who, level) == refusal

    def test_removing_needs_no_level(self):
        assert outcomes.change_refusal(task(), NAV, 1, removing=True) is None
        assert outcomes.change_refusal(task(), DEE, 5, removing=True) == (
            403,
            outcomes.REQUESTER_SETS,
        )


class TestDone:
    """FR-AGT-REV-01, -04, -07."""

    def test_the_assignee_is_told_to_submit(self):
        assert outcomes.done_refusal(task(), DEE, True) == (422, outcomes.SUBMIT_INSTEAD)

    def test_the_requester_may(self):
        assert outcomes.done_refusal(task(), NAV, True) is None
        assert outcomes.is_approval(task(), NAV)

    def test_anyone_may_when_the_requester_has_left(self):
        assert outcomes.done_refusal(task(), DEE, False) is None
        assert not outcomes.is_approval(task(), DEE)

    @pytest.mark.parametrize("values", [{"outcome": None}, {"assignee_id": NAV}])
    def test_a_task_that_needs_none_is_done_by_anyone_and_is_no_approval(self, values):
        assert outcomes.done_refusal(task(**values), DEE, True) is None
        assert not outcomes.is_approval(task(**values), NAV)


class TestSubmit:
    """FR-AGT-REV-03."""

    def test_the_assignee_of_an_open_task(self):
        assert outcomes.submit_refusal(task(), DEE, True) is None
        assert outcomes.submit_refusal(task(status="waiting"), DEE, True) is None

    @pytest.mark.parametrize(
        ("values", "who", "active", "refusal"),
        [
            ({}, NAV, True, (403, "Only the person this task is assigned to can do that.")),
            ({"status": "done"}, DEE, True, (422, outcomes.CLOSED)),
            ({"outcome": None}, DEE, True, (422, outcomes.NO_SIGN_OFF)),
            ({}, DEE, False, (422, outcomes.NO_SIGN_OFF)),
            (SUBMITTED, DEE, True, (422, outcomes.ALREADY)),
        ],
    )
    def test_refusals(self, values, who, active, refusal):
        assert outcomes.submit_refusal(task(**values), who, active) == refusal


class TestSendBack:
    """FR-AGT-REV-05."""

    def test_the_requester_of_a_submitted_task(self):
        assert outcomes.send_back_refusal(task(**SUBMITTED), NAV) is None

    def test_refusals(self):
        assert outcomes.send_back_refusal(task(**SUBMITTED), DEE) == (403, outcomes.REQUESTER_ONLY)
        assert outcomes.send_back_refusal(task(), NAV) == (422, outcomes.NOT_SUBMITTED)


class TestWithdrawn:
    """FR-AGT-REV-06."""

    def test_nothing_for_a_task_not_submitted(self):
        assert outcomes.withdrawn(task(), {"status": "done"}) == {}

    def test_nothing_for_a_change_elsewhere(self):
        assert outcomes.withdrawn(task(**SUBMITTED), {"priority": "high"}) == {}

    def test_leaving_waiting_clears_the_submission_and_waiting_on(self):
        assert outcomes.withdrawn(task(**SUBMITTED), {"status": "open"}) == {
            "submitted_at": None,
            "waiting_on_id": None,
            "waiting_on_text": None,
        }

    def test_waiting_on_someone_else_clears_only_the_submission(self):
        assert outcomes.withdrawn(task(**SUBMITTED), {"waiting_on_text": "the bank"}) == {
            "submitted_at": None
        }


class TestState:
    """FR-AGT-REV-09."""

    def test_the_assignee_may_submit(self):
        assert outcomes.state(task(), DEE, 1, True) == {
            "needed": True,
            "submitted_at": None,
            "may": {"set_outcome": False, "submit": True, "approve": False, "send_back": False},
        }

    def test_the_requester_may_approve_and_once_submitted_send_back(self):
        assert outcomes.state(task(), NAV, 5, True)["may"] == {
            "set_outcome": True,
            "submit": False,
            "approve": True,
            "send_back": False,
        }
        assert outcomes.state(task(**SUBMITTED), NAV, 5, True)["may"] == {
            "set_outcome": False,
            "submit": False,
            "approve": True,
            "send_back": True,
        }

    def test_a_bystander_may_do_nothing(self):
        assert not any(outcomes.state(task(), EVE, 5, True)["may"].values())

    def test_a_plain_task_offers_its_creator_an_outcome_at_level_5_only(self):
        plain = task(outcome=None, criteria=[], assignee_id=NAV)
        assert outcomes.state(plain, NAV, 5, True)["may"]["set_outcome"]
        assert not outcomes.state(plain, NAV, 4, True)["may"]["set_outcome"]
        assert not outcomes.state(plain, NAV, 5, True)["needed"]

    def test_a_done_task_offers_nothing(self):
        done = task(status="done")
        assert not any(outcomes.state(done, NAV, 5, True)["may"].values())
        assert not any(outcomes.state(done, DEE, 5, True)["may"].values())
