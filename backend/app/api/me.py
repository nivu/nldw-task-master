"""The signed-in person's own view — profile, calendar, balances, password.

Route handlers are declared `def`, not `async def`, throughout this package.
The Supabase client is synchronous, so an `async def` handler calling it would
block the event loop for every other request; a plain `def` is run by Starlette
in a worker thread instead.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query

from app.api.deps import AnyAccountDep, CurrentUserDep
from app.domain.calendar import (
    is_weekend,
    month_matrix,
    period_bounds,
    period_of,
    today_in_company_tz,
)
from app.domain.rules import OCCUPYING_STATES, is_locked
from app.domain.tasks import outcomes, rollout
from app.services import balances
from app.services import supabase as db
from app.services.crm.context import workspaces_of
from app.services.tasks import store as task_store

router = APIRouter(prefix="/me", tags=["me"])

PERIOD_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


@router.get("")
def whoami(user: AnyAccountDep) -> dict:
    """Who am I and what may I see?

    The frontend uses `capabilities` to decide which navigation to render. It
    is a convenience, never a control: every guarded route re-checks the role
    server-side, because a client that lies about its capabilities must gain
    nothing by it.

    Spec 007 contracts §1 — one of the few routes a CRM-only seller reaches.
    They get a reduced shape: no role, lead or capabilities, since nothing in
    TVA is theirs to see. Everyone gets their CRM workspaces, so the TVA shell
    knows whether to show a CRM link (FR-CRM-UI-03).

    Spec 008 FR-TASK-ROLL-01, -03 — everyone, `crm_only` included, gets their
    effective tasks phase level, so both shells know what to show; spec 012
    FR-AGT-AUTO-02 adds whether they may plan a goal with the agent.
    """
    crm = {
        "workspaces": [
            {k: w[k] for k in ("id", "key", "name", "role", "last_used")}
            for w in workspaces_of(user.id)
        ]
    }
    level = rollout.level_for(user.profile, task_store.default_level())
    tasks = {"level": level, "goals": outcomes.may_plan(level, task_store.switches())}
    if user.is_crm_only:
        return {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "account_type": user.account_type,
            "crm": crm,
            "tasks": tasks,
            "preferences": {
                "timezone": user.profile.get("timezone") or "Asia/Kolkata",
                "number_format": user.profile.get("number_format") or "indian_short",
            },
        }
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "lead_id": user.lead_id,
        "account_type": user.account_type,
        "crm": crm,
        "tasks": tasks,
        "capabilities": {
            "team_view": user.is_lead,
            "admin_panel": user.is_admin,
            # Spec 003. Leads run projects (FR-ROLE-07); money is manager tier.
            # Hints for navigation only — every route re-checks server-side.
            "manage_projects": user.is_lead,
            "financials": user.is_manager,
            # Spec 003 FR-DASH — by the owner's authorisation, never by role.
            "dashboard": user.may_view_dashboard,
            "grant_dashboard": user.is_owner,
        },
    }


@router.get("/home")
def my_home(user: CurrentUserDep) -> dict:
    """Everything the Home page shows, in one call — spec 006 FR-HOME.

    The blocks are gated by the same capabilities the navigation uses; every
    route they summarise still re-checks the role on its own.
    """
    from app.services import home

    return home.summary(user)


@router.get("/calendar")
def my_calendar(
    user: CurrentUserDep,
    period: str = Query(default="", pattern=f"({PERIOD_PATTERN})|^$"),
) -> dict:
    """One month of this person's calendar — FR-CAL-01 through FR-CAL-08.

    Returns everything a day cell needs to render itself, already decided
    server-side: whether it is a weekend, whether it is a holiday and which
    one, whether it is locked, and what is booked. The browser makes no
    judgements about dates — NFR-04 puts the lock decision on the server, and
    the simplest way to keep it there is to never send the client anything it
    could use to guess differently.
    """
    today = today_in_company_tz()
    resolved = period or period_of(today)
    first, last = period_bounds(resolved)

    from app.services.holidays import holidays_for_user

    holidays = holidays_for_user(user.id, first, last)  # spec 006 FR-LOC-02
    bookings = {
        row["date"]: row
        for row in db.list_bookings(
            user_ids=[user.id],
            start=first,
            end=last,
            statuses=sorted(OCCUPYING_STATES),
        )
    }

    weeks = []
    for week in month_matrix(resolved):
        cells = []
        for day in week:
            cells.append(None if day is None else _day_cell(day, today, holidays, bookings))
        weeks.append(cells)

    return {
        "period": resolved,
        "today": today.isoformat(),
        "weeks": weeks,
        "balances": balances.summary_for(user.id, period=resolved),
    }


def _day_cell(day: date, today: date, holidays: dict, bookings: dict) -> dict:
    key = day.isoformat()
    holiday = holidays.get(key)
    booking = bookings.get(key)
    weekend = is_weekend(day)
    locked = is_locked(day, today)

    return {
        "date": key,
        "is_today": day == today,
        "is_weekend": weekend,
        "holiday": holiday,
        "locked": locked,
        # FR-CAL-05 and FR-CAL-08 rolled into one flag the UI can act on
        # without re-deriving any of the reasoning behind it.
        "bookable": not (weekend or holiday or locked),
        "booking": None
        if booking is None
        else {
            "id": booking["id"],
            "category": booking["category"],
            "duration": str(booking["duration"]),
            "status": booking["status"],
            "reason": booking.get("reason"),
            # FR-BOOK-07: editable only while the day is unlocked. An
            # unrecognised flag is a lead's record and is never self-editable.
            "can_edit": not locked and booking["status"] != "unrecognised",
            # Spec A-21 — a day an admin entered on this person's behalf is
            # shown as such. Somebody finding leave on their calendar they do
            # not remember booking deserves to see where it came from.
            "backfilled": bool(booking.get("backfilled_by")),
        },
    }


@router.get("/balances")
def my_balances(
    user: CurrentUserDep,
    period: str = Query(default="", pattern=f"({PERIOD_PATTERN})|^$"),
) -> list[dict]:
    """FR-BAL-06, and the number FR-BOOK-12 shows before someone confirms."""
    resolved = period or period_of(today_in_company_tz())
    return balances.summary_for(user.id, period=resolved)


@router.get("/history")
def my_history(
    user: CurrentUserDep,
    year: str = Query(default="", pattern=r"(^\d{4}$)|^$"),
    start: str = Query(default="", pattern=f"({PERIOD_PATTERN})|^$"),
    end: str = Query(default="", pattern=f"({PERIOD_PATTERN})|^$"),
) -> dict:
    """FR-BAL-08 — consumption month by month.

    `year` frames a calendar year; `start`/`end` (YYYY-MM) frame anything
    else, such as a financial year from April to March (spec 006 §Y).
    """
    if start and end:
        months = balances.history_for(user.id, start, end)
        return {"year": start[:4], "start": start, "end": end, "months": months}
    resolved = year or str(today_in_company_tz().year)
    return {
        "year": resolved,
        "start": f"{resolved}-01",
        "end": f"{resolved}-12",
        "months": balances.year_history_for(user.id, resolved),
    }
