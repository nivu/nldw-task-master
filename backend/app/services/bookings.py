"""Booking operations — create, change, withdraw, decide, release.

This is where the rules in `app.domain` meet stored rows. Every function here
validates before it writes and raises `BookingRefused` with a message meant for
the person who tripped the rule; the API layer turns that into RFC 7807.

Two things this module is careful about:

* **The lock check is never delegated to the caller.** NFR-04 requires it
  server-side, and every mutating path below re-derives today from the server
  clock rather than trusting anything in the request.
* **Notifications never fail an operation.** FR-NOTIF-05 — the booking stands
  and the failure is logged. Enqueueing is wrapped accordingly, because a
  Redis outage must not stop someone marking themselves sick.
"""

from __future__ import annotations

import logging
from datetime import UTC, date
from decimal import Decimal
from typing import Any

from app.domain import rules
from app.domain import timesheets as timesheet_rules
from app.domain.approval import Person, can_decide
from app.domain.calendar import period_of, today_in_company_tz
from app.services import audit, balances, settings_store
from app.services import supabase as db

logger = logging.getLogger("nldw-task-master")


class BookingRefused(Exception):
    """A rule said no. The message is safe to show the requester."""

    def __init__(self, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Creating and changing — FR-BOOK
# ---------------------------------------------------------------------------


def create_or_replace(
    *,
    user_id: str,
    day: date,
    category: str,
    duration: Decimal,
    reason: str | None,
    actor_id: str,
) -> dict[str, Any]:
    """Book a day, replacing whatever the person had booked for it.

    FR-BOOK-06 — a day holds at most one booking, and changing the category
    replaces the existing one. "Replace" here means withdrawing the old row and
    inserting a new one rather than mutating in place: the old row's history is
    part of the audit trail, and rewriting it would lose the fact that the
    person changed their mind.
    """
    today = today_in_company_tz()
    existing = db.find_booking_on(user_id, day, sorted(rules.OCCUPYING_STATES))

    if existing and existing["status"] == "unrecognised":
        raise BookingRefused(
            f"{day.isoformat()} is flagged as an unrecognised absence. "
            "Ask your lead to clear it before booking."
        )

    # An existing booking's own cost must be handed back before the new one is
    # tested, or changing 1.0 to 0.5 on the same day fails for lack of an
    # allowance the change itself releases.
    give_back: Decimal | None = None
    if existing:
        if rules.is_locked(day, today):
            raise BookingRefused(
                f"{day.isoformat()} has passed and is locked. "
                "Past bookings cannot be changed or removed.",
                status=409,
            )
        if existing["category"] == category:
            give_back = Decimal(str(existing["duration"]))

    from app.services import compoff as compoff_service
    from app.services.holidays import holiday_on_for_user

    holiday = holiday_on_for_user(user_id, day)
    additional_refusal: str | None = None
    if category == "compoff":
        # Spec 006 FR-COMP-03 — credits, not an allowance. Checked here with
        # comp-off wording; the generic allowance check below is then passed
        # a figure it cannot refuse.
        have = compoff_service.available(user_id, today) + (give_back or Decimal("0"))
        if have < duration:
            raise BookingRefused(
                f"You have {have} day(s) of comp-off available and this needs {duration}. "
                "Claim comp-off for a weekend or holiday you worked, and ask your lead to approve it."
            )
        remaining = duration
        configured = True
    elif category == "additional":
        # FR-BOOK-13 — no allowance of its own; allowed only once the
        # allowance it stands in for cannot cover the day. A booking on the
        # same day in that category is about to be replaced, so its cost
        # counts as available.
        fallback = rules.additional_stands_in_for(day, today)
        fallback_balance = balances.balances_for(
            user_id,
            period_of(day),
            exclude_booking_duration=(
                Decimal(str(existing["duration"]))
                if existing and existing["category"] == fallback
                else None
            ),
            exclude_category=fallback,
        )[fallback]
        additional_refusal = rules.check_additional(
            day, duration, fallback_remaining=fallback_balance.remaining, today=today
        )
        remaining = duration
        configured = True
    elif category not in rules.ALLOWANCE_CATEGORIES:
        # FR-BOOK-14 / FR-BOOK-15 — on duty and client location are working
        # days with no allowance; nothing to draw down.
        remaining = duration
        configured = True
    else:
        balance = balances.balances_for(
            user_id,
            period_of(day),
            exclude_booking_duration=give_back,
            exclude_category=category,
        )[category]
        remaining, configured = balance.remaining, balance.configured

    refusal = rules.validate_booking(
        rules.BookingRequest(day=day, category=category, duration=duration, reason=reason),
        holiday_name=holiday["name"] if holiday else None,
        remaining=remaining,
        today=today,
        max_future_days=settings_store.max_future_booking_days(),
        allow_excess=settings_store.allow_excess_booking(),
        configured=configured,
    )
    if refusal:
        raise BookingRefused(refusal)
    if additional_refusal:
        raise BookingRefused(additional_refusal)

    if existing:
        db.update_booking(
            existing["id"],
            {"status": "withdrawn", "decided_by": actor_id, "decided_at": _now()},
        )
        if existing["category"] == "compoff":
            compoff_service.release_for_booking(existing["id"])
        audit.record(
            action="booking.replaced",
            target_table="bookings",
            target_id=existing["id"],
            actor_id=actor_id,
            before={"status": existing["status"], "category": existing["category"]},
            after={"status": "withdrawn"},
        )

    created = db.insert_booking(
        {
            "user_id": user_id,
            "date": day.isoformat(),
            "category": category,
            "duration": str(duration),
            "reason": (reason or "").strip() or None,
            "status": "pending",
            "created_by": actor_id,
        }
    )

    if category == "compoff":
        compoff_service.consume(user_id=user_id, days=duration, booking_id=created["id"], on=today)

    _notify("booking_created", created["id"])
    return created


def withdraw(*, booking_id: str, actor_id: str) -> dict[str, Any]:
    """Remove a booking inside its edit window — FR-BOOK-07, FR-BOOK-11.

    The returned allowance needs no bookkeeping: the ledger derives balances
    from consuming states, and `withdrawn` is not one, so the day is back the
    moment the status changes.
    """
    booking = _require(booking_id)

    if booking["user_id"] != actor_id:
        raise BookingRefused("You can only withdraw your own bookings.", status=403)

    day = date.fromisoformat(booking["date"])
    if rules.is_locked(day, today_in_company_tz()):
        raise BookingRefused(
            f"{booking['date']} has passed and is locked. "
            "Bookings can only be removed on or before the day they apply to.",
            status=409,
        )

    refusal = rules.check_transition(booking["status"], "withdrawn")
    if refusal:
        raise BookingRefused(refusal, status=409)

    updated = db.update_booking(
        booking_id, {"status": "withdrawn", "decided_by": actor_id, "decided_at": _now()}
    )
    _return_compoff(booking)
    audit.record(
        action="booking.withdrawn",
        target_table="bookings",
        target_id=booking_id,
        actor_id=actor_id,
        before={"status": booking["status"]},
        after={"status": "withdrawn"},
    )
    return updated


# ---------------------------------------------------------------------------
# Deciding — FR-APPR
# ---------------------------------------------------------------------------


def decide(
    *,
    booking_id: str,
    approve: bool,
    note: str | None,
    actor: Person,
) -> dict[str, Any]:
    """Approve or reject a report's booking — FR-APPR-02/03/05/06."""
    booking = _require(booking_id)
    subject_row = db.get_profile(booking["user_id"])
    if subject_row is None:
        raise BookingRefused("That booking's owner no longer exists.", status=404)

    subject = Person(
        id=subject_row["id"],
        role=subject_row["role"],
        lead_id=subject_row["lead_id"],
        is_active=subject_row["is_active"],
    )
    if not can_decide(actor, subject):
        # FR-APPR-05. Deliberately 403 with a plain message rather than 404:
        # the requester is a lead who legitimately exists, and pretending the
        # booking is missing would send them hunting for a bug.
        raise BookingRefused(
            "You can only approve or reject bookings for your own reports.", status=403
        )
    # Spec 007 FR-CRM-CHG-02 — a CRM-only account has no leave to decide.
    if refusal := timesheet_rules.staff_subject_refusal(subject_row, "leave"):
        raise BookingRefused(refusal)

    target = "approved" if approve else "rejected"
    refusal = rules.check_transition(booking["status"], target)
    if refusal:
        raise BookingRefused(refusal, status=409)

    if not approve and not (note or "").strip():
        raise BookingRefused("A rejection needs a note explaining why.")

    updated = db.update_booking(
        booking_id,
        {
            "status": target,
            "decided_by": actor.id,
            "decided_at": _now(),
            "decision_note": (note or "").strip() or None,
        },
    )
    if target == "rejected":
        _return_compoff(booking)
    audit.record(
        action=f"booking.{target}",
        target_table="bookings",
        target_id=booking_id,
        actor_id=actor.id,
        before={"status": booking["status"]},
        after={"status": target},
    )
    _notify("booking_decided", booking_id)
    return updated


def flag_unrecognised(
    *, user_id: str, day: date, note: str | None, actor: Person
) -> dict[str, Any]:
    """Record that someone was absent without booking — FR-LEAD-03.

    V1 has no automatic detector; nothing tells the system somebody was away.
    A lead sets this by hand after the fact, which is what "we can track it
    back" meant on the call.

    Costs no allowance (§6.4) and is restricted to past dates (A-15) — a future
    unrecognised absence is a contradiction.
    """
    subject_row = db.get_profile(user_id)
    if subject_row is None:
        raise BookingRefused("No such person.", status=404)

    subject = Person(
        id=subject_row["id"],
        role=subject_row["role"],
        lead_id=subject_row["lead_id"],
        is_active=subject_row["is_active"],
    )
    if not can_decide(actor, subject):
        raise BookingRefused("You can only flag absences for your own reports.", status=403)
    # Spec 007 FR-CRM-CHG-02 — nothing of TVA's is written about a CRM-only account.
    if refusal := timesheet_rules.staff_subject_refusal(subject_row, "absence"):
        raise BookingRefused(refusal)

    today = today_in_company_tz()
    if day >= today:
        raise BookingRefused("An unrecognised absence can only be flagged for a past date.")

    if db.find_booking_on(user_id, day, sorted(rules.OCCUPYING_STATES)):
        raise BookingRefused(f"{day.isoformat()} already has a booking.", status=409)

    created = db.insert_booking(
        {
            "user_id": user_id,
            "date": day.isoformat(),
            "category": None,
            "duration": "1.0",
            "status": "unrecognised",
            "decision_note": (note or "").strip() or None,
            "created_by": actor.id,
            "decided_by": actor.id,
            "decided_at": _now(),
        }
    )
    audit.record(
        action="booking.unrecognised",
        target_table="bookings",
        target_id=created["id"],
        actor_id=actor.id,
        after={"status": "unrecognised", "date": day.isoformat(), "user_id": user_id},
    )
    return created


# ---------------------------------------------------------------------------
# The admin backfill — spec A-21
#
# The one sanctioned way past the lock in §6.3. Kept in its own pair of
# functions rather than as a privileged branch inside create_or_replace and
# withdraw, because an exception reachable from the ordinary path is one
# refactor away from not being an exception.
# ---------------------------------------------------------------------------


def backfill(
    *,
    user_id: str,
    day: date,
    category: str,
    duration: Decimal,
    reason: str | None,
    note: str,
    actor: Person,
) -> dict[str, Any]:
    """Record leave somebody already took, on a date that is already locked.

    Enters as `approved` — it happened, so there is nothing left to decide —
    and is marked with `backfilled_by`, which the API returns and the calendar
    shows. A backfilled row is never indistinguishable from one the person made
    themselves.

    No notification is sent. The person lived through the day being recorded;
    telling them their lead has "requested" it would be noise at best.
    """
    if actor.role != "admin":
        raise BookingRefused("Only an admin can enter leave that was already taken.", status=403)

    if not (note or "").strip():
        raise BookingRefused("A backfill needs a note saying why it was entered by hand.")

    subject = db.get_profile(user_id)
    if subject is None:
        raise BookingRefused("No such person.", status=404)
    if refusal := timesheet_rules.staff_subject_refusal(subject, "leave"):
        raise BookingRefused(refusal)

    from app.services.holidays import holiday_on_for_user

    today = today_in_company_tz()
    holiday = holiday_on_for_user(user_id, day)

    refusal = rules.check_backfill(
        day, category, reason, holiday_name=holiday["name"] if holiday else None, today=today
    )
    if refusal:
        raise BookingRefused(refusal)

    existing = db.find_booking_on(user_id, day, sorted(rules.OCCUPYING_STATES))
    if existing and existing["status"] == "unrecognised":
        # FR-BACK-08 — a day marked absent yields to the leave actually taken,
        # converted in place. FR-BACK-07 still holds: no allowance check here.
        converted = _convert_absence(
            existing,
            category=category,
            duration=duration,
            reason=reason,
            note=note,
            actor=actor,
            today=today,
            check_allowance=False,
        )
        return {**converted, "replaced_absence": True}
    if existing:
        raise BookingRefused(
            f"{subject['display_name']} already has something recorded on {day.isoformat()}.",
            status=409,
        )

    if category == "compoff":
        _require_compoff_credits(user_id, duration, today)

    stamp = _now()
    created = db.insert_booking(
        {
            "user_id": user_id,
            "date": day.isoformat(),
            "category": category,
            "duration": str(duration),
            "reason": (reason or "").strip() or None,
            "status": "approved",
            "created_by": actor.id,
            "decided_by": actor.id,
            "decided_at": stamp,
            "backfilled_by": actor.id,
            "backfilled_at": stamp,
            "backfill_note": note.strip(),
        }
    )
    if category == "compoff":
        from app.services import compoff as compoff_service

        compoff_service.consume(user_id=user_id, days=duration, booking_id=created["id"], on=today)
    audit.record(
        action="booking.backfilled",
        target_table="bookings",
        target_id=created["id"],
        actor_id=actor.id,
        after={
            "status": "approved",
            "date": day.isoformat(),
            "user_id": user_id,
            "category": category,
            "duration": str(duration),
            # The note justifies an override of the integrity rule, so it is
            # recorded. Unlike `reason` (redacted — see services/audit.py) it is
            # an administrative justification, not the person's own words about
            # their health.
            "backfill_note": note.strip(),
        },
    )
    return {**created, "replaced_absence": False}


def undo_backfill(*, booking_id: str, actor: Person) -> dict[str, Any]:
    """Reverse a backfill — and ONLY a backfill, or remove a day marked absent.

    An admin entering a month of history by hand will mistype something, and
    without this the mistake is permanent and somebody's balance is wrong
    forever.

    The `backfilled_by` guard is the part that matters. It confines this power
    to rows an admin created through the path above; a booking somebody
    genuinely made themselves stays locked once its date has passed, exactly as
    §6.3 requires. Widening this to "an admin may withdraw any past booking"
    would quietly repeal the integrity rule.

    FR-BACK-11 — an `unrecognised` row is treated as admin-entered for this
    purpose: only `flag_unrecognised` creates that status, so removing one
    reopens no booking the person made themselves.
    """
    if actor.role != "admin":
        raise BookingRefused("Only an admin can undo a backfill.", status=403)

    booking = _require(booking_id)

    if booking["status"] == "unrecognised":
        cleared = db.update_booking_if_status(
            booking_id,
            "unrecognised",
            {"status": "withdrawn", "decided_by": actor.id, "decided_at": _now()},
        )
        if cleared is None:
            raise BookingRefused("That day changed while you were removing it.", status=409)
        audit.record(
            action="booking.absence_cleared",
            target_table="bookings",
            target_id=booking_id,
            actor_id=actor.id,
            before={"status": "unrecognised", "date": booking["date"]},
            after={"status": "withdrawn"},
        )
        return cleared

    if not booking.get("backfilled_by"):
        raise BookingRefused(
            "That booking was not entered by an admin, so it cannot be undone. "
            "Bookings are locked once their date has passed.",
            status=409,
        )

    if booking["status"] not in rules.CONSUMING_STATES:
        raise BookingRefused(f"That backfill is already {booking['status']}.", status=409)

    updated = db.update_booking(
        booking_id,
        {
            "status": "withdrawn",
            "decided_by": actor.id,
            "decided_at": _now(),
            "backfill_note": (booking.get("backfill_note") or "") + " [undone by admin]",
        },
    )
    _return_compoff(booking)
    audit.record(
        action="booking.backfill_undone",
        target_table="bookings",
        target_id=booking_id,
        actor_id=actor.id,
        before={"status": booking["status"], "date": booking["date"]},
        after={"status": "withdrawn"},
    )
    return updated


def convert_absence(
    *,
    booking_id: str,
    category: str,
    duration: Decimal,
    reason: str | None,
    note: str,
    actor: Person,
) -> dict[str, Any]:
    """Turn a day marked absent into the leave actually taken — FR-BACK-10.

    Unlike a backfill, the ordinary allowance check applies: the person was
    away and nobody recorded why, and converting that into leave is a charge
    like any other. Comp-off draws on credits instead.
    """
    if actor.role != "admin":
        raise BookingRefused("Only an admin can convert an absence into leave.", status=403)

    if not (note or "").strip():
        raise BookingRefused("A conversion needs a note saying why it was entered by hand.")

    booking = _require(booking_id)

    from app.services.holidays import holiday_on_for_user

    today = today_in_company_tz()
    day = date.fromisoformat(booking["date"])
    holiday = holiday_on_for_user(booking["user_id"], day)

    refusal = rules.check_absence_conversion(
        booking["status"],
        day,
        category,
        reason,
        holiday_name=holiday["name"] if holiday else None,
        today=today,
    )
    if refusal:
        raise BookingRefused(refusal, status=409 if booking["status"] != "unrecognised" else 422)

    return _convert_absence(
        booking,
        category=category,
        duration=duration,
        reason=reason,
        note=note,
        actor=actor,
        today=today,
        check_allowance=True,
    )


def balance_after(row: dict[str, Any]) -> str | None:
    """What is left of the row's allowance once it is counted; None for comp-off."""
    if row.get("category") not in rules.ALLOWANCE_CATEGORIES:
        return None
    day = date.fromisoformat(row["date"])
    return str(balances.remaining_for(row["user_id"], period_of(day), row["category"]))


def _convert_absence(
    existing: dict[str, Any],
    *,
    category: str,
    duration: Decimal,
    reason: str | None,
    note: str,
    actor: Person,
    today: date,
    check_allowance: bool,
) -> dict[str, Any]:
    """The single conditional UPDATE both convert_absence and backfill share.

    Rewriting the row in place, guarded on `status = 'unrecognised'`, is one
    statement and therefore atomic; a concurrent change leaves zero rows and a
    409 rather than a half-done swap.
    """
    user_id = existing["user_id"]
    if category == "compoff":
        _require_compoff_credits(user_id, duration, today)
    elif check_allowance and category in rules.ALLOWANCE_CATEGORIES:
        balance = balances.balances_for(
            user_id,
            period_of(date.fromisoformat(existing["date"])),
            exclude_category=category,
        )[category]
        refusal = rules.check_allowance(
            balance.remaining,
            duration,
            category,
            allow_excess=settings_store.allow_excess_booking(),
            configured=balance.configured,
        )
        if refusal:
            raise BookingRefused(refusal)

    stamp = _now()
    updated = db.update_booking_if_status(
        existing["id"],
        "unrecognised",
        {
            "status": "approved",
            "category": category,
            "duration": str(duration),
            "reason": (reason or "").strip() or None,
            "decided_by": actor.id,
            "decided_at": stamp,
            "backfilled_by": actor.id,
            "backfilled_at": stamp,
            "backfill_note": note.strip(),
        },
    )
    if updated is None:
        raise BookingRefused("That day changed while you were converting it.", status=409)

    if category == "compoff":
        from app.services import compoff as compoff_service

        compoff_service.consume(user_id=user_id, days=duration, booking_id=existing["id"], on=today)

    audit.record(
        action="booking.absence_converted",
        target_table="bookings",
        target_id=existing["id"],
        actor_id=actor.id,
        before={
            "status": "unrecognised",
            "category": None,
            "duration": str(existing["duration"]),
            "date": existing["date"],
        },
        after={
            "status": "approved",
            "category": category,
            "duration": str(duration),
            "backfill_note": note.strip(),
        },
    )
    return updated


def _require_compoff_credits(user_id: str, duration: Decimal, today: date) -> None:
    """Spec 006 FR-COMP-03 — admin-entered comp-off still spends real credits."""
    from app.services import compoff as compoff_service

    have = compoff_service.available(user_id, today)
    if have < duration:
        raise BookingRefused(
            f"They have {have} day(s) of comp-off available and this needs {duration}."
        )


def release_for_holiday(
    *, day: date, holiday_name: str, actor_id: str, location_id: str | None = None
) -> list[dict[str, Any]]:
    """Cancel bookings a newly declared holiday has made redundant.

    FR-HOL-05/06 — the allowance goes back (again, automatically: `released` is
    not a consuming state) and the affected people are told, because otherwise
    a day they had planned around silently changes meaning.
    """
    affected = db.list_bookings(start=day, end=day, statuses=sorted(rules.CONSUMING_STATES))
    if location_id:
        # Spec 006 FR-LOC-02 — a holiday for one location releases only the
        # bookings of the people there.
        default = db.default_location_id()
        where = {p["id"]: (p.get("location_id") or default) for p in db.list_profiles()}
        affected = [b for b in affected if where.get(b["user_id"]) == location_id]
    released: list[dict[str, Any]] = []
    for booking in affected:
        updated = db.update_booking(
            booking["id"],
            {
                "status": "released",
                "decided_by": actor_id,
                "decided_at": _now(),
                "decision_note": f"Released — {day.isoformat()} declared as {holiday_name}.",
            },
        )
        _return_compoff(booking)
        audit.record(
            action="booking.released",
            target_table="bookings",
            target_id=booking["id"],
            actor_id=actor_id,
            before={"status": booking["status"]},
            after={"status": "released", "holiday": holiday_name},
        )
        _notify("booking_released", booking["id"])
        released.append(updated)
    return released


# ---------------------------------------------------------------------------


def _require(booking_id: str) -> dict[str, Any]:
    booking = db.get_booking(booking_id)
    if booking is None:
        raise BookingRefused("No such booking.", status=404)
    return booking


def _now() -> str:
    from datetime import datetime

    return datetime.now(tz=UTC).isoformat()


def _notify(event: str, booking_id: str) -> None:
    """Hand a notification to Celery, off the request thread.

    FR-NOTIF-05: a notification failure MUST NOT fail the booking. The failure
    mode that matters is not a rejected Slack message — the task handles that —
    but an unreachable broker, where `.delay()` blocks for about twenty seconds
    before raising. The booking would still succeed, and the person would still
    have waited twenty seconds for it, which fails §1.1 completely.

    See `app.services.dispatch` for the measurements and why none of Celery's
    fail-fast settings help.
    """
    from app.services.dispatch import fire_and_forget
    from app.tasks import notifications

    fire_and_forget(notifications.dispatch, event, booking_id, label=f"notify:{event}")


def _return_compoff(booking: dict[str, Any]) -> None:
    """Spec 006 FR-COMP-03 — a comp-off booking that stops occupying its day
    hands its credits back."""
    if booking.get("category") != "compoff":
        return
    from app.services import compoff as compoff_service

    compoff_service.release_for_booking(booking["id"])
