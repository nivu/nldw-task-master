"""Outcomes and sign-off, the pure rules — spec 012 FR-AGT-OUT-01 to -03,
FR-AGT-REV-01 to -09, FR-AGT-FOL-01, -10, FR-AGT-AUTO-02, -05;
`domain/tasks/outcomes`.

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
            "follow": True,
            "following": False,
            "routine": False,
            "may": {
                "set_outcome": False,
                "submit": True,
                "approve": False,
                "send_back": False,
                "set_follow": False,
                "draft": False,
                "set_routine": False,
            },
        }

    def test_the_requester_may_approve_and_once_submitted_send_back(self):
        assert outcomes.state(task(), NAV, 5, True)["may"] == {
            "set_outcome": True,
            "submit": False,
            "approve": True,
            "send_back": False,
            "set_follow": False,
            "draft": False,
            "set_routine": False,
        }
        assert outcomes.state(task(**SUBMITTED), NAV, 5, True)["may"] == {
            "set_outcome": False,
            "submit": False,
            "approve": True,
            "send_back": True,
            "set_follow": False,
            "draft": False,
            "set_routine": False,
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


ON = outcomes.Switches(followups=True)


class TestFollows:
    """FR-AGT-FOL-01, -10."""

    def test_followed_when_everything_holds(self):
        assert outcomes.follows(task(), True, 5, ON)
        assert outcomes.follows(task(**SUBMITTED), True, 5, ON)

    def test_a_task_without_the_stored_column_is_followed(self):
        assert "follow" not in task()
        assert outcomes.follows(task(), True, 5, ON)

    @pytest.mark.parametrize(
        ("values", "active", "level", "switches"),
        [
            ({}, True, 5, outcomes.OFF),
            ({"follow": False}, True, 5, ON),
            ({}, False, 5, ON),
            ({}, True, 4, ON),
            ({"status": "done"}, True, 5, ON),
            ({"status": "cancelled"}, True, 5, ON),
            ({"outcome": None, "criteria": []}, True, 5, ON),
            ({"assignee_id": NAV}, True, 5, ON),
        ],
    )
    def test_not_followed(self, values, active, level, switches):
        assert not outcomes.follows(task(**values), active, level, switches)

    def test_only_the_requester_changes_the_switch(self):
        assert outcomes.follow_refusal(task(), NAV) is None
        assert outcomes.follow_refusal(task(), DEE) == (403, outcomes.FOLLOW_REQUESTER)
        assert outcomes.follow_refusal(task(), EVE) == (403, outcomes.FOLLOW_REQUESTER)

    def test_a_crm_task_is_refused_first(self):
        assert outcomes.follow_refusal(task(workspace_id="ws"), NAV) == (422, outcomes.CRM_TASK)

    def test_any_level_and_any_status(self):
        assert outcomes.follow_refusal(task(status="done"), NAV) is None

    def test_the_switch_keys(self):
        assert outcomes.SWITCH_KEYS == (
            "tasks_agent_followups",
            "tasks_ai",
            "tasks_agent_approvals",
        )
        assert outcomes.OFF == outcomes.Switches(followups=False, ai=False, approvals=False)


class TestFollowState:
    """FR-AGT-FOL-10 — `sign_off.follow`, `following`, `may.set_follow`."""

    def test_off_by_default(self):
        out = outcomes.state(task(), NAV, 5, True, requester_level=5)
        assert (out["follow"], out["following"], out["may"]["set_follow"]) == (True, False, False)

    def test_on_for_the_requester(self):
        out = outcomes.state(task(), NAV, 5, True, requester_level=5, switches=ON)
        assert (out["follow"], out["following"], out["may"]["set_follow"]) == (True, True, True)

    def test_the_assignee_sees_following_but_may_not_set_it(self):
        out = outcomes.state(task(), DEE, 1, True, requester_level=5, switches=ON)
        assert (out["following"], out["may"]["set_follow"]) == (True, False)

    def test_a_requester_below_level_5(self):
        out = outcomes.state(task(), NAV, 4, True, requester_level=4, switches=ON)
        assert (out["follow"], out["following"], out["may"]["set_follow"]) == (True, False, True)

    def test_turned_off(self):
        out = outcomes.state(task(follow=False), NAV, 5, True, requester_level=5, switches=ON)
        assert (out["follow"], out["following"], out["may"]["set_follow"]) == (False, False, True)

    def test_closed_or_not_needing_sign_off(self):
        for values in ({"status": "done"}, {"assignee_id": NAV}):
            out = outcomes.state(task(**values), NAV, 5, True, requester_level=5, switches=ON)
            assert (out["following"], out["may"]["set_follow"]) == (False, False)


APPROVING = outcomes.Switches(followups=True, ai=True, approvals=True)


class TestRoutine:
    """FR-AGT-AUTO-05 — who turns "Routine" on or off, and when."""

    def _on(self, actor=NAV, level=5, switches=APPROVING, outcome="x", **values):
        return outcomes.routine_refusal(
            task(**values), actor, level, switches, turning_on=True, outcome_after=outcome
        )

    def test_the_requester_turns_it_on(self):
        assert self._on() is None

    @pytest.mark.parametrize(
        ("kwargs", "refusal"),
        [
            ({"workspace_id": "ws"}, (422, outcomes.CRM_TASK)),
            ({"actor": DEE}, (403, outcomes.REQUESTER_SETS)),
            ({"level": 4}, (403, outcomes.NOT_ON)),
            ({"switches": outcomes.Switches(ai=True)}, (403, outcomes.ROUTINE_SWITCH_OFF)),
            ({"outcome": None}, (422, outcomes.ROUTINE_NEEDS_OUTCOME)),
            ({"status": "done"}, (422, outcomes.CLOSED)),
            (SUBMITTED, (422, outcomes.SEND_BACK_FIRST)),
        ],
    )
    def test_turning_it_on_is_refused(self, kwargs, refusal):
        assert self._on(**kwargs) == refusal

    def test_refusals_in_order(self):
        # A CRM task, then not the requester, before anything else.
        assert self._on(workspace_id="ws", actor=DEE, level=4) == (422, outcomes.CRM_TASK)
        assert self._on(actor=DEE, level=4, outcome=None) == (403, outcomes.REQUESTER_SETS)
        assert self._on(level=4, switches=outcomes.OFF) == (403, outcomes.NOT_ON)
        assert self._on(switches=outcomes.OFF, outcome=None) == (
            403,
            outcomes.ROUTINE_SWITCH_OFF,
        )

    def test_turning_it_off_needs_no_level_switch_or_open_task(self):
        for values in ({}, {"status": "done"}, SUBMITTED):
            assert (
                outcomes.routine_refusal(
                    task(**values), NAV, 0, outcomes.OFF, turning_on=False, outcome_after=None
                )
                is None
            )

    def test_turning_it_off_is_still_the_requesters(self):
        assert outcomes.routine_refusal(
            task(), DEE, 5, APPROVING, turning_on=False, outcome_after="x"
        ) == (403, outcomes.REQUESTER_SETS)


class TestPlan:
    """FR-AGT-AUTO-02 — `/me` `tasks.goals` and who may plan a goal."""

    def test_level_5_with_claude_and_approvals_on(self):
        assert outcomes.may_plan(5, APPROVING)
        assert outcomes.plan_refusal(5, APPROVING) is None

    @pytest.mark.parametrize(
        "switches",
        [outcomes.OFF, outcomes.Switches(ai=True), outcomes.Switches(approvals=True)],
    )
    def test_off_without_both_switches(self, switches):
        assert not outcomes.may_plan(5, switches)
        assert outcomes.plan_refusal(5, switches) == (403, outcomes.PLAN_OFF)

    def test_below_level_5(self):
        assert not outcomes.may_plan(4, APPROVING)
        assert outcomes.plan_refusal(4, APPROVING) == (403, outcomes.NOT_ON)
        assert outcomes.plan_refusal(4, outcomes.OFF) == (403, outcomes.NOT_ON)


class TestRoutineState:
    """FR-AGT-AUTO-05 — `sign_off.routine` and `may.set_routine`."""

    def test_off_by_default(self):
        out = outcomes.state(task(), NAV, 5, True, requester_level=5)
        assert (out["routine"], out["may"]["set_routine"]) == (False, False)

    def test_the_requester_may_set_it_with_both_switches_on(self):
        out = outcomes.state(task(routine=True), NAV, 5, True, switches=APPROVING)
        assert (out["routine"], out["may"]["set_routine"]) == (True, True)

    @pytest.mark.parametrize(
        ("values", "viewer", "level", "switches"),
        [
            ({}, NAV, 5, outcomes.Switches(approvals=True)),
            ({}, NAV, 5, outcomes.Switches(ai=True)),
            ({"outcome": None, "criteria": []}, NAV, 5, APPROVING),
            ({}, DEE, 5, APPROVING),
            ({}, NAV, 4, APPROVING),
            ({"status": "done"}, NAV, 5, APPROVING),
            (SUBMITTED, NAV, 5, APPROVING),
        ],
    )
    def test_may_not_set_it(self, values, viewer, level, switches):
        assert not outcomes.state(task(**values), viewer, level, True, switches=switches)["may"][
            "set_routine"
        ]

    @pytest.mark.parametrize(
        ("values", "level", "switches"),
        [
            (SUBMITTED, 5, APPROVING),
            ({}, 4, APPROVING),
            ({}, 5, outcomes.OFF),
            ({"status": "done"}, 5, APPROVING),
        ],
    )
    def test_the_requester_may_always_turn_it_off(self, values, level, switches):
        out = outcomes.state(task(routine=True, **values), NAV, level, True, switches=switches)
        assert out["may"]["set_routine"] is True

    @pytest.mark.parametrize("values", [{}, {"workspace_id": "w1"}])
    def test_nobody_else_turns_it_off(self, values):
        viewer = DEE if not values else NAV
        out = outcomes.state(task(routine=True, **values), viewer, 5, True, switches=APPROVING)
        assert out["may"]["set_routine"] is False
