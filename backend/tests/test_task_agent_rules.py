"""The agent's rules — spec 012 FR-AGT-FOL-02, -04 to -06, -11; D5; plan
§12.2.2; `domain/tasks/agent`.

Nav asked for the task; Dee is doing it. Today is Wednesday 2 December
2026 unless a test says otherwise.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.domain.tasks import agent

NAV, DEE, EVE = "nav", "dee", "eve"
WED = date(2026, 12, 2)
FREE = agent.Calendar(frozenset())


def task(**values) -> dict:
    return {
        "id": "t1",
        "workspace_id": None,
        "created_by": NAV,
        "assignee_id": DEE,
        "status": "open",
        "outcome": "The site serves a valid certificate",
        "due_on": None,
        "submitted_at": None,
        "updated_at": "2026-11-30T04:30:00+00:00",
        **values,
    }


def followup(asked_on: date, **values) -> dict:
    return {
        "id": f"f-{asked_on.isoformat()}",
        "task_id": "t1",
        "person_id": DEE,
        "rule": "due_soon",
        "asked_at": datetime(asked_on.year, asked_on.month, asked_on.day, 5, tzinfo=UTC),
        "asked_on": asked_on,
        "answer": None,
        "answer_note": None,
        "answer_due_on": None,
        "answered_at": None,
        "told_send_id": None,
        "sent": True,
        **values,
    }


class TestWindow:
    """FR-AGT-FOL-04 — 10:00 inclusive to 17:00 exclusive, the person's zone."""

    @pytest.mark.parametrize(
        ("hour", "minute", "inside"),
        [(9, 59, False), (10, 0, True), (16, 59, True), (17, 0, False)],
    )
    def test_kolkata(self, hour, minute, inside):
        # 10:00 IST is 04:30 UTC.
        at = datetime(2026, 12, 2, 4, 30, tzinfo=UTC) + timedelta(hours=hour - 10, minutes=minute)
        assert agent.in_window(at, "Asia/Kolkata") is inside

    def test_none_is_kolkata(self):
        assert agent.in_window(datetime(2026, 12, 2, 4, 30, tzinfo=UTC), None)

    def test_sydney_has_its_own_hours(self):
        # 10:00 in Sydney (UTC+11 in December) is 23:00 UTC, 04:30 IST.
        at = datetime(2026, 12, 1, 23, 0, tzinfo=UTC)
        assert agent.in_window(at, "Australia/Sydney")
        assert not agent.in_window(at, "Asia/Kolkata")
        assert not agent.in_window(datetime(2026, 12, 2, 6, 0, tzinfo=UTC), "Australia/Sydney")


class TestCalendar:
    """D5 — weekends, holidays and any leave are away; work from home is not
    leave, so the caller never passes it."""

    def test_weekend(self):
        assert not FREE.working(date(2026, 12, 5))
        assert not FREE.working(date(2026, 12, 6))
        assert FREE.working(WED)

    def test_holiday(self):
        assert not agent.calendar_of({WED}, {}).working(WED)

    def test_half_day_pending_leave(self):
        assert not agent.calendar_of(set(), {WED: Decimal("0.5")}).working(WED)

    def test_no_leave_is_a_working_day(self):
        assert agent.calendar_of(set(), {WED: Decimal("0")}).working(WED)

    def test_working_days_strictly_between(self):
        # Fri 27 Nov to Wed 2 Dec: Mon and Tue.
        assert agent.working_days(FREE, date(2026, 11, 27), WED) == 2

    def test_next_working_day_skips_the_weekend_and_away(self):
        fri = date(2026, 12, 4)
        assert agent.next_working_day(FREE, fri) == date(2026, 12, 7)
        cal = agent.calendar_of({date(2026, 12, 7)}, {})
        assert agent.next_working_day(cal, fri) == date(2026, 12, 8)

    def test_next_working_day_when_none_is_near(self):
        away = {WED + timedelta(days=n) for n in range(1, 30)}
        cal = agent.calendar_of(away, {})
        assert agent.next_working_day(cal, WED) == WED + timedelta(days=agent.AHEAD_DAYS)


class TestRules:
    """FR-AGT-FOL-02 — overdue, due soon, untouched."""

    def test_overdue(self):
        assert (
            agent.checkin_rule(task(due_on="2026-12-01"), today=WED, cal=FREE, last_active=WED)
            == "overdue"
        )

    @pytest.mark.parametrize("due", ["2026-12-02", "2026-12-03"])
    def test_due_today_or_the_next_working_day(self, due):
        assert (
            agent.checkin_rule(task(due_on=due), today=WED, cal=FREE, last_active=WED) == "due_soon"
        )

    def test_due_on_monday_is_soon_on_friday(self):
        fri = date(2026, 12, 4)
        assert (
            agent.checkin_rule(task(due_on="2026-12-07"), today=fri, cal=FREE, last_active=fri)
            == "due_soon"
        )

    def test_due_later_is_not_soon(self):
        assert (
            agent.checkin_rule(task(due_on="2026-12-04"), today=WED, cal=FREE, last_active=WED)
            is None
        )

    def test_untouched_after_three_whole_working_days(self):
        # Thu 26 Nov; Fri, Mon and Tue are three.
        assert (
            agent.checkin_rule(task(), today=WED, cal=FREE, last_active=date(2026, 11, 26))
            == "untouched"
        )
        assert (
            agent.checkin_rule(task(), today=WED, cal=FREE, last_active=date(2026, 11, 27)) is None
        )

    def test_a_holiday_does_not_count_towards_untouched(self):
        cal = agent.calendar_of({date(2026, 11, 30)}, {})
        assert (
            agent.checkin_rule(task(), today=WED, cal=cal, last_active=date(2026, 11, 26)) is None
        )

    def test_active_on_is_the_last_change_or_answer(self):
        answered = followup(WED, answered_at=datetime(2026, 12, 2, 20, 0, tzinfo=UTC))
        # 20:00 UTC is 01:30 the next day in Kolkata.
        assert agent.active_on(task(), [answered], "Asia/Kolkata") == date(2026, 12, 3)
        assert agent.active_on(task(), [], "Asia/Kolkata") == date(2026, 11, 30)

    def test_a_submitted_task_gets_none(self):
        t = task(due_on="2026-12-01", status="waiting", submitted_at="2026-12-01T05:00:00+00:00")
        assert agent.due_checkin(t, [], today=WED, cal=FREE, zone=None) is None

    def test_due_checkin_names_the_rule(self):
        assert (
            agent.due_checkin(task(due_on="2026-12-01"), [], today=WED, cal=FREE, zone=None)
            == "overdue"
        )


class TestGap:
    """Three working days between check-ins on one task."""

    def test_within_three_working_days_none(self):
        t = task(due_on="2026-12-01", updated_at="2026-12-03T04:00:00+00:00")
        last = followup(date(2026, 11, 30))  # Monday: Tue and Wed are two
        assert agent.due_checkin(t, [last], today=WED, cal=FREE, zone=None) is None

    def test_on_the_third_working_day_again(self):
        t = task(due_on="2026-12-01", updated_at="2026-12-03T04:00:00+00:00")
        last = followup(date(2026, 11, 27))  # Friday: Mon, Tue, Wed
        assert agent.due_checkin(t, [last], today=WED, cal=FREE, zone=None) == "overdue"

    def test_an_unsent_checkin_does_not_count(self):
        t = task(due_on="2026-12-01")
        unsent = followup(date(2026, 12, 1), sent=False)
        assert agent.due_checkin(t, [unsent], today=WED, cal=FREE, zone=None) == "overdue"


class TestQuiet:
    """FR-AGT-FOL-02, -05."""

    def test_two_unanswered_since_the_last_change(self):
        two = [followup(date(2026, 12, 1)), followup(date(2026, 11, 26))]
        assert agent.quiet(task(updated_at="2026-11-20T00:00:00+00:00"), two, today=WED)

    def test_one_answered_is_not_quiet(self):
        two = [
            followup(date(2026, 12, 1)),
            followup(
                date(2026, 11, 26), answer="on_track", answered_at="2026-11-26T06:00:00+00:00"
            ),
        ]
        assert not agent.quiet(task(updated_at="2026-11-20T00:00:00+00:00"), two, today=WED)

    def test_a_change_since_starts_again(self):
        two = [followup(date(2026, 12, 1)), followup(date(2026, 11, 26))]
        assert not agent.quiet(task(updated_at="2026-11-30T00:00:00+00:00"), two, today=WED)

    def test_unsent_checkins_are_ignored(self):
        two = [followup(date(2026, 12, 1), sent=False), followup(date(2026, 11, 26))]
        assert not agent.quiet(task(updated_at="2026-11-20T00:00:00+00:00"), two, today=WED)

    def test_more_time_until_the_date(self):
        asked = followup(
            date(2026, 11, 26),
            answer="more_time",
            answer_due_on=date(2026, 12, 4),
            answered_at="2026-11-26T06:00:00+00:00",
        )
        t = task(updated_at="2026-11-20T00:00:00+00:00")
        assert agent.quiet(t, [asked], today=WED)
        assert agent.quiet(t, [asked], today=date(2026, 12, 4))
        assert not agent.quiet(t, [asked], today=date(2026, 12, 7))

    def test_more_time_ends_when_the_task_changes(self):
        asked = followup(
            date(2026, 11, 26),
            answer="more_time",
            answer_due_on=date(2026, 12, 4),
            answered_at="2026-11-26T06:00:00+00:00",
        )
        assert not agent.quiet(task(updated_at="2026-11-27T00:00:00+00:00"), [asked], today=WED)


class TestUnanswered:
    """FR-AGT-FOL-05 — the requester is told once, from the day after."""

    T = task(updated_at="2026-11-20T00:00:00+00:00")

    def test_the_second_is_told_the_day_after(self):
        second = followup(date(2026, 12, 1))
        assert agent.unanswered(self.T, [second, followup(date(2026, 11, 26))], today=WED) == second

    def test_not_on_the_same_day(self):
        second = followup(WED)
        assert agent.unanswered(self.T, [second, followup(date(2026, 11, 26))], today=WED) is None

    def test_only_once(self):
        second = followup(date(2026, 12, 1), told_send_id="s1")
        assert agent.unanswered(self.T, [second, followup(date(2026, 11, 26))], today=WED) is None

    def test_unsent_checkins_ignored(self):
        second = followup(date(2026, 12, 1), sent=False)
        assert agent.unanswered(self.T, [second, followup(date(2026, 11, 26))], today=WED) is None


class TestDecisions:
    """FR-AGT-FOL-06."""

    def test_each_part(self):
        submitted = task(id="t1", status="waiting", submitted_at="2026-12-01T05:00:00+00:00")
        blocked_task = task(id="t2", updated_at="2026-11-20T00:00:00+00:00")
        quiet_task = task(id="t3", updated_at="2026-11-20T00:00:00+00:00")
        not_mine = task(id="t4", created_by=EVE, submitted_at="2026-12-01T05:00:00+00:00")
        blocked = followup(
            date(2026, 11, 30),
            task_id="t2",
            person_id=EVE,
            answer="blocked",
            answer_note="No access",
            answered_at="2026-11-30T06:00:00+00:00",
        )
        more = followup(
            date(2026, 11, 26),
            task_id="t2",
            answer="more_time",
            answer_due_on=date(2026, 12, 9),
            answered_at="2026-11-26T06:00:00+00:00",
        )
        second = followup(date(2026, 12, 1), task_id="t3")
        first = followup(date(2026, 11, 26), task_id="t3")
        out = agent.decisions(
            NAV,
            [submitted, blocked_task, quiet_task, not_mine],
            {"t2": [blocked, more], "t3": [second, first]},
            today=WED,
        )
        assert out.waiting == (submitted,)
        assert out.blocked == ((blocked_task, blocked),)
        assert out.more_time == ((blocked_task, more),)
        assert out.unanswered == ((quiet_task, second),)

    def test_the_answerer_is_named_not_the_current_assignee(self):
        t = task(assignee_id=DEE)
        blocked = followup(
            date(2026, 12, 1),
            person_id=EVE,
            answer="blocked",
            answer_note="x",
            answered_at="2026-12-01T06:00:00+00:00",
        )
        [(_, f)] = agent.decisions(NAV, [t], {"t1": [blocked]}, today=WED).blocked
        assert f["person_id"] == EVE

    def test_an_answer_reported_once(self):
        blocked = followup(
            date(2026, 12, 1),
            answer="blocked",
            answer_note="x",
            answered_at="2026-12-01T06:00:00+00:00",
            told_send_id="s1",
        )
        assert agent.decisions(NAV, [task()], {"t1": [blocked]}, today=WED).empty()


class TestEmpty:
    """FR-AGT-FOL-06 — nothing is sent when no part has anything."""

    def test_empty(self):
        assert agent.Decisions().empty()

    def test_not_empty(self):
        assert not agent.Decisions(waiting=(task(),)).empty()


class TestAnswerRefusal:
    """FR-AGT-FOL-11 — in order."""

    F = followup(date(2026, 12, 1))

    def refusal(self, *, f=None, t=None, actor=DEE, answer="on_track", note=None, due=None):
        return agent.answer_refusal(f or self.F, t or task(), actor, answer, note, due, WED)

    def test_allowed(self):
        assert self.refusal() is None
        assert self.refusal(answer="blocked", note="x") is None
        assert self.refusal(answer="more_time", due=date(2026, 12, 3)) is None
        assert self.refusal(answer="more_time", due=WED + timedelta(days=90)) is None

    def test_someone_else_first(self):
        assert self.refusal(actor=EVE, t=task(status="done")) == (403, agent.NOT_YOURS)

    def test_a_reassigned_task(self):
        assert self.refusal(t=task(assignee_id=EVE, status="done")) == (422, agent.NO_CHECKIN)

    def test_a_closed_task(self):
        answered = followup(
            date(2026, 12, 1), answer="on_track", answered_at="2026-12-01T06:00:00+00:00"
        )
        assert self.refusal(f=answered, t=task(status="done")) == (422, "This task is closed.")

    def test_answered(self):
        answered = followup(
            date(2026, 12, 1), answer="on_track", answered_at="2026-12-01T06:00:00+00:00"
        )
        assert self.refusal(f=answered, answer="blocked") == (422, agent.ANSWERED)

    @pytest.mark.parametrize("note", [None, "", "  "])
    def test_blocked_needs_a_note(self, note):
        assert self.refusal(answer="blocked", note=note, due=WED) == (422, agent.SAY_WHAT)

    def test_a_date_only_with_more_time(self):
        assert self.refusal(due=WED) == (422, agent.NO_DATE_HERE)

    def test_more_time_needs_a_date(self):
        assert self.refusal(answer="more_time") == (422, agent.PICK_DATE)

    def test_a_date_after_today(self):
        assert self.refusal(answer="more_time", due=WED) == (422, agent.AFTER_TODAY)

    def test_a_date_within_90_days(self):
        assert self.refusal(answer="more_time", due=WED + timedelta(days=91)) == (422, agent.WITHIN)


class TestAnswerText:
    """FR-AGT-FOL-03 — the `checkin` comment."""

    def test_each(self):
        assert agent.answer_text("on_track", None, None) == "On track."
        assert agent.answer_text("blocked", " No access ", None) == "Blocked: No access"
        assert (
            agent.answer_text("more_time", None, date(2026, 12, 12))
            == "Needs more time, until 12 Dec 2026."
        )
        assert (
            agent.answer_text("more_time", "Vendor", date(2026, 12, 12))
            == "Needs more time, until 12 Dec 2026: Vendor"
        )


class TestWhy:
    def test_each(self):
        assert agent.why("overdue", task(due_on="2026-11-03"), WED) == "Overdue since 3 Nov"
        assert agent.why("due_soon", task(due_on="2026-12-02"), WED) == "Due today"
        assert agent.why("due_soon", task(due_on="2026-12-03"), WED) == "Due tomorrow"
        fri = date(2026, 12, 4)
        assert agent.why("due_soon", task(due_on="2026-12-07"), fri) == "Due on Mon 7 Dec"
        assert agent.why("untouched", task(), WED) == "No change for three working days"
