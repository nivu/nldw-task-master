"""On Duty and Client location — spec 001 FR-BOOK-14, FR-BOOK-15; spec 002
FR-ANALYTICS-07.

Both are working days, not leave: no allowance, full capacity, a reason, the
lead approves. An approved On Duty day counts as worked, so a full day is not
expected on the timesheet; a pending one still is. A client-location day is
logged like a work-from-home day.
"""

# Fixtures are imported from sibling test modules and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from test_additional_leave import FULL, HALF, SATURDAY, TODAY, TOMORROW, store  # noqa: F401
from test_wfh_is_work import FRIDAY, MONDAY, SUNDAY, _booking, fake  # noqa: F401

from app.domain import dashboard as dash
from app.domain import rules, team
from app.domain.timesheets import leave_warning
from app.mcp import server
from app.schemas import AllowanceIn, BackfillIn, BookingCreate
from app.services import analytics, digest, utilisation
from app.services import bookings as booking_service
from app.services import timesheets as timesheet_service

NEW = ("on_duty", "client_location")
YESTERDAY = date(2026, 11, 4)


def _pending(user_id: str, day: str, category: str, duration: str = "1.0") -> dict:
    return {**_booking(user_id, day, category, duration), "status": "pending"}


class TestRule:
    @pytest.mark.parametrize("category", NEW)
    def test_a_working_day_with_no_allowance(self, category):
        assert category in rules.CATEGORIES
        assert not rules.is_leave(category)
        assert category not in rules.ALLOWANCE_CATEGORIES
        assert leave_warning(category, "1.0") is None

    def test_labels(self):
        assert rules.CATEGORY_LABELS["on_duty"] == "On Duty"
        assert rules.CATEGORY_LABELS["client_location"] == "Client location"

    @pytest.mark.parametrize("category", NEW)
    def test_a_reason_is_required(self, category):
        assert rules.check_reason(category, None)
        assert rules.check_reason(category, "  ")
        assert rules.check_reason(category, "Guest lecture at a college") is None

    @pytest.mark.parametrize("category", NEW)
    def test_today_and_ahead_but_not_the_past(self, category):
        for day in (TODAY, TOMORROW):
            assert rules.check_timing(day, category, today=TODAY, max_future_days=365) is None
        assert rules.check_timing(YESTERDAY, category, today=TODAY, max_future_days=365)

    @pytest.mark.parametrize("category", NEW)
    def test_an_admin_can_backfill_a_past_day(self, category):
        assert (
            rules.check_backfill(YESTERDAY, category, "x", holiday_name=None, today=TODAY) is None
        )

    def test_only_approved_on_duty_excuses_logging(self):
        assert rules.excuses_logging("on_duty", "approved")
        assert not rules.excuses_logging("on_duty", "pending")
        assert not rules.excuses_logging("client_location", "approved")
        assert not rules.excuses_logging("wfh", "approved")
        assert rules.excuses_logging("casual", "pending")


class TestSchemas:
    @pytest.mark.parametrize("category", NEW)
    def test_bookings_and_backfills_accept_them(self, category):
        BookingCreate(date="2026-12-09", category=category, duration="half", reason="x")
        BackfillIn(
            user_id="u", date="2026-12-01", category=category, duration="1.0", reason="x", note="n"
        )

    @pytest.mark.parametrize("category", [*NEW, "compoff", "additional"])
    def test_no_allowance_can_be_set_for_them(self, category):
        with pytest.raises(ValueError):
            AllowanceIn(period="2026-12", category=category, days="1")


class TestBooking:
    @pytest.mark.parametrize("category", NEW)
    @pytest.mark.parametrize("duration", [FULL, HALF])
    def test_pending_with_every_allowance_used_up(self, store, category, duration):
        store.remaining = {"wfh": Decimal("0"), "casual": Decimal("0"), "sick": Decimal("0")}
        row = booking_service.create_or_replace(
            user_id="u-mine",
            day=TOMORROW,
            category=category,
            duration=duration,
            reason="Conference talk",
            actor_id="u-mine",
        )
        assert row["status"] == "pending"
        assert row["category"] == category
        assert store.excluded == []  # no balance was read

    @pytest.mark.parametrize("category", NEW)
    def test_refused_without_a_reason_or_on_a_weekend(self, store, category):
        with pytest.raises(booking_service.BookingRefused):
            booking_service.create_or_replace(
                user_id="u-mine",
                day=TOMORROW,
                category=category,
                duration=FULL,
                reason=None,
                actor_id="u-mine",
            )
        with pytest.raises(booking_service.BookingRefused):
            booking_service.create_or_replace(
                user_id="u-mine",
                day=SATURDAY,
                category=category,
                duration=FULL,
                reason="x",
                actor_id="u-mine",
            )


class TestTimesheet:
    def _week(self, fake):
        return timesheet_service.week_for("u-mine", MONDAY)

    def test_approved_full_on_duty_is_not_expected(self, fake):
        fake.bookings = [_booking("u-mine", "2026-09-28", "on_duty")]
        week = self._week(fake)
        monday = week["days"][0]
        assert monday["on_leave"] is None
        assert monday["wfh"] is None
        assert monday["booked"]["category"] == "on_duty"
        assert "2026-09-28" not in week["missing_days"]

    def test_pending_or_half_on_duty_is_still_expected(self, fake):
        fake.bookings = [
            _pending("u-mine", "2026-09-28", "on_duty"),
            _booking("u-mine", "2026-09-29", "on_duty", "0.5"),
        ]
        week = self._week(fake)
        assert "2026-09-28" in week["missing_days"]
        assert "2026-09-29" in week["missing_days"]

    def test_client_location_is_expected_like_wfh(self, fake):
        fake.bookings = [_booking("u-mine", "2026-09-28", "client_location")]
        week = self._week(fake)
        assert week["days"][0]["on_leave"] is None
        assert "2026-09-28" in week["missing_days"]

    def test_neither_is_leave_for_capacity(self, fake):
        fake.bookings = [
            _booking("u-mine", "2026-09-28", "on_duty"),
            _booking("u-mine", "2026-09-29", "client_location"),
        ]
        assert timesheet_service.leave_days_for(["u-mine"], MONDAY, SUNDAY) == {}
        assert timesheet_service.not_expected_days_for(["u-mine"], MONDAY, SUNDAY) == {
            "u-mine": {MONDAY: Decimal("1.0")}
        }

    def test_coverage_agrees(self, fake, monkeypatch):
        monkeypatch.setattr(analytics, "today_in_company_tz", lambda: FRIDAY)
        fake.bookings = [
            _booking("u-mine", "2026-09-28", "on_duty"),
            _booking("u-mine", "2026-09-29", "client_location"),
            _pending("u-mine", "2026-09-30", "on_duty"),
        ]
        row = analytics.coverage(["u-mine"], MONDAY, SUNDAY)["people"][0]
        assert "2026-09-28" not in row["missing_days"]
        assert "2026-09-29" in row["missing_days"]
        assert "2026-09-30" in row["missing_days"]

    def test_utilisation_capacity_is_unchanged(self, fake, monkeypatch):
        monkeypatch.setattr(utilisation, "contracted_hours", lambda: lambda uid: None)

        def capacity() -> str:
            out = utilisation.monthly(["u-mine"], "2026-09", "2026-09")
            return out["people"][0]["months"][0]["capacity"]

        before = capacity()
        fake.bookings = [_booking("u-mine", "2026-09-28", "on_duty")]
        assert capacity() == before


class TestNudge:
    def _sent(self, fake, monkeypatch, booking) -> int:
        fake.profiles = {"u-mine": fake.profiles["u-mine"]}
        fake.bookings = [booking]
        monkeypatch.setattr(digest, "_send", lambda *_: ["x"])
        return digest.nothing_logged_today(MONDAY)["sent"]

    def test_approved_full_on_duty_is_not_nudged(self, fake, monkeypatch):
        assert self._sent(fake, monkeypatch, _booking("u-mine", "2026-09-28", "on_duty")) == 0

    def test_pending_on_duty_and_client_location_are_nudged(self, fake, monkeypatch):
        assert self._sent(fake, monkeypatch, _pending("u-mine", "2026-09-28", "on_duty")) == 1
        assert (
            self._sent(fake, monkeypatch, _booking("u-mine", "2026-09-28", "client_location")) == 1
        )


class TestTeamAndDashboard:
    def test_counted_as_working_not_leave(self):
        bookings = [
            {"user_id": "a", "status": "approved", "category": "on_duty"},
            {"user_id": "b", "status": "pending", "category": "client_location"},
            {"user_id": "c", "status": "approved", "category": "casual"},
        ]
        status = dash.day_status(["a", "b", "c", "d"], bookings)
        assert status["on_duty"] == 1
        assert status["client_location"] == 1
        assert status["present"] == 1
        assert set(status["leave"]) == set(rules.LEAVE_CATEGORIES)
        assert sum(status["leave"].values()) == 1

        summary = team.summarise(
            [{"state": b["status"], "category": b["category"]} for b in bookings]
        )
        assert summary["on_duty"] == status["on_duty"]
        assert summary["client_location"] == status["client_location"]


class TestMcpDocstrings:
    @pytest.mark.parametrize("tool", ["book_leave", "backfill_leave", "convert_absence"])
    def test_write_tools_list_them(self, tool):
        doc = getattr(server, tool).__doc__
        assert "on_duty" in doc
        assert "client_location" in doc

    @pytest.mark.parametrize("tool", ["my_week", "someone_elses_week", "team_weeks"])
    def test_week_tools_say_approved_on_duty_is_not_expected(self, tool):
        doc = getattr(server, tool).__doc__
        assert "on_duty" in doc
        assert "client_location" in doc
