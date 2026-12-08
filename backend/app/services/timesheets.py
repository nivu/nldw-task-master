"""Timesheet and project operations — spec 002.

Where the pure rules in `app.domain.timesheets` meet stored rows. Validation
happens here before any write, and every refusal carries a message meant for
the person who tripped it.

Reads leave and holidays from `001`'s tables rather than duplicating them.
Capacity without leave is a number that looks right and is not (spec 002 §6).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.domain import timesheets as rules
from app.domain.calendar import today_in_company_tz
from app.domain.rules import CATEGORY_LABELS, CONSUMING_STATES, excuses_logging, is_leave
from app.services import audit, settings_store
from app.services import supabase as db
from app.services.tasks import suggestions as task_suggestions

logger = logging.getLogger("nldw-task-master")

ZERO = Decimal("0.00")


class TimesheetRefused(Exception):
    """A rule said no. The message is safe to show the person."""

    def __init__(self, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def _grace_days() -> int:
    return int(settings_store.get("timesheet_grace_days", rules.DEFAULT_GRACE_DAYS))


def _max_hours() -> Decimal:
    return Decimal(str(settings_store.get("max_hours_per_day", "16")))


# ---------------------------------------------------------------------------
# Leave and holidays — read from 001, never duplicated
# ---------------------------------------------------------------------------


def leave_days_for(
    user_ids: list[str], start: date, end: date, *, statuses: frozenset[str] = CONSUMING_STATES
) -> dict[str, dict[date, Decimal]]:
    """Approved and pending leave per person per day, as fractions of a day.

    Only consuming states count (`001` §6.4). A withdrawn or rejected booking
    never removed any capacity, so counting it would understate the team.
    `statuses` narrows that further (the capacity service's supply takes
    approved leave only).
    Work from home is not leave: it is a working day at full capacity, so it
    is left out (`rules.LEAVE_CATEGORIES`).
    """
    out: dict[str, dict[date, Decimal]] = {}
    for user_id, days in bookings_by_day_for(user_ids, start, end, statuses=statuses).items():
        for day, booking in days.items():
            if is_leave(booking["category"]):
                out.setdefault(user_id, {})[day] = Decimal(booking["duration"])
    return out


def not_expected_days_for(
    user_ids: list[str], start: date, end: date
) -> dict[str, dict[date, Decimal]]:
    """Days off the timesheet per person, as fractions of a day — FR-ANALYTICS-07.

    Leave (pending or approved, as `leave_days_for`) plus approved On Duty
    (001 FR-BOOK-14), which is a worked day the person need not log. Only for
    judging which days are expected to be logged: capacity and utilisation
    read `leave_days_for`, where On Duty is full capacity.
    """
    out: dict[str, dict[date, Decimal]] = {}
    for user_id, days in bookings_by_day_for(user_ids, start, end).items():
        for day, booking in days.items():
            if excuses_logging(booking["category"], booking["status"]):
                out.setdefault(user_id, {})[day] = Decimal(booking["duration"])
    return out


def bookings_by_day_for(
    user_ids: list[str], start: date, end: date, *, statuses: frozenset[str] = CONSUMING_STATES
) -> dict[str, dict[date, dict]]:
    """Approved and pending bookings of every category, per person per day.

    Each value is `{category, label, duration, status}`, so a view can tell
    work from home apart from leave, and approved On Duty from pending.
    """
    rows = db.list_bookings(
        user_ids=user_ids,
        start=start,
        end=end,
        statuses=sorted(statuses),
        columns="user_id,date,duration,category,status",
    )
    out: dict[str, dict[date, dict]] = {}
    for row in rows:
        out.setdefault(row["user_id"], {})[date.fromisoformat(row["date"])] = {
            "category": row["category"],
            "label": CATEGORY_LABELS.get(row["category"], row["category"]),
            "duration": str(row["duration"]),
            "status": row["status"],
        }
    return out


def holidays_between(start: date, end: date) -> set[date]:
    return {date.fromisoformat(h["date"]) for h in db.list_holidays(start, end)}


# ---------------------------------------------------------------------------
# Logging time — FR-TIME
# ---------------------------------------------------------------------------


def day_for(
    user_id: str, day: date, *, tasks_level: int = 0, account_type: str = "staff"
) -> dict[str, Any]:
    """Everything the "log today" screen needs, in one call.

    NFR-02: the form pre-fills from current allocations, so the common case is
    adjusting numbers rather than hunting for projects in a list. The four
    activities (spec 003 FR-ACT) are always offered alongside them.

    Spec 008 FR-TASK-LOG-01 to -03: at task level 3 or more, on a day that
    can be logged, the tasks the person finished that day come back as
    `suggestions`; `[]` otherwise. Only this read carries them, never a week
    (FR-TASK-LOG-07), and nothing is written for them.
    """
    today = today_in_company_tz()
    grace = _grace_days()
    can_log = rules.check_can_log(day, today=today, grace_days=grace) is None

    entries = db.list_time_entries(user_ids=[user_id], start=day, end=day)
    allocations = [
        a
        for a in db.list_counting_allocations(user_ids=[user_id])
        if date.fromisoformat(a["starts_on"]) <= day <= date.fromisoformat(a["ends_on"])
    ]
    projects = {p["id"]: p for p in db.list_projects(include_archived=True)}

    # Projects to offer: the ones allocated for this date, plus any already
    # logged (so an entry made before an allocation ended stays editable).
    # An archived or tentative project is offered only when already logged
    # (FR-PROJ-04, FR-PROJ-08).
    offered_ids = {
        a["project_id"]
        for a in allocations
        if not projects.get(a["project_id"], {}).get("is_archived")
        and not rules.is_tentative(projects.get(a["project_id"], {}))
    } | {e["project_id"] for e in entries if e.get("project_id")}

    booking = db.find_booking_on(user_id, day, sorted(CONSUMING_STATES))

    return {
        "date": day.isoformat(),
        "today": today.isoformat(),
        "locked": rules.is_locked(day, today, grace_days=grace),
        "locks_on": rules.entry_locks_on(day, grace_days=grace).isoformat(),
        "can_log": can_log,
        "refusal": rules.check_can_log(day, today=today, grace_days=grace),
        # Q-03 / FR-TIME-10 — a warning, never a refusal.
        "leave_warning": rules.leave_warning(
            booking["category"] if booking else None,
            str(booking["duration"]) if booking else None,
        ),
        "max_hours": str(_max_hours()),
        "entries": [_present_entry(e, projects) for e in entries],
        "projects": [
            {
                "id": pid,
                "name": projects[pid]["name"],
                "client": projects[pid].get("client"),
                "allocated": pid in {a["project_id"] for a in allocations},
            }
            for pid in sorted(
                offered_ids, key=lambda i: projects[i]["name"] if i in projects else ""
            )
            if pid in projects
        ],
        "activities": [{"id": key, "name": rules.ACTIVITY_LABELS[key]} for key in rules.ACTIVITIES],
        "total": str(
            sum(
                (Decimal(str(e["hours_office"])) + Decimal(str(e["hours_home"])) for e in entries),
                ZERO,
            )
        ),
        "suggestions": task_suggestions.for_day(
            user_id,
            day,
            level=tasks_level,
            account_type=account_type,
            can_log=can_log,
            notes=[e.get("note") for e in entries],
        ),
    }


def save_day(
    *, user_id: str, day: date, lines: list[dict[str, Any]], actor_id: str
) -> dict[str, Any]:
    """Replace a day's entries with what was submitted.

    Whole-day rather than per-line because FR-TIME-05 is a limit on the *day*,
    and a per-line endpoint cannot enforce it without the caller sending the
    day anyway. It also makes removing a line the same operation as changing
    one, which is how the screen behaves.

    Each project line captures the person's cost rate AS OF NOW into the entry
    (spec 003 FR-FIN-03). COGS is computed from that captured value forever
    after, so a rate change next year cannot re-price this day. Activity lines
    capture nothing: they belong to no project and cost no project anything
    (FR-ACT-05).
    """
    today = today_in_company_tz()
    grace = _grace_days()

    refusal = rules.check_can_log(day, today=today, grace_days=grace)
    if refusal:
        raise TimesheetRefused(refusal, status=409)

    parsed: list[rules.DayEntry] = []
    for line in lines:
        project_id = (line.get("project_id") or None) and str(line["project_id"])
        activity = (line.get("activity") or None) and str(line["activity"])
        problem = rules.check_target(project_id, activity)
        if problem:
            raise TimesheetRefused(problem)
        office = Decimal(str(line.get("hours_office") or 0))
        home = Decimal(str(line.get("hours_home") or 0))
        problem = rules.check_hours(office, home)
        if problem:
            raise TimesheetRefused(problem)
        parsed.append(
            rules.DayEntry(
                project_id=project_id,
                activity=activity,
                hours_office=office,
                hours_home=home,
                note=(line.get("note") or "").strip() or None,
            )
        )

    if len({e.key for e in parsed}) != len(parsed):
        raise TimesheetRefused("The same project or activity appears twice. Combine those lines.")

    problem = rules.check_day_total(rules.day_total(parsed), max_hours=_max_hours())
    if problem:
        raise TimesheetRefused(problem)

    known = {p["id"]: p for p in db.list_projects(include_archived=True)}
    existing = {
        _row_key(e): e for e in db.list_time_entries(user_ids=[user_id], start=day, end=day)
    }
    for entry in parsed:
        if not entry.project_id:
            continue
        if entry.project_id not in known:
            raise TimesheetRefused("That project does not exist.", status=404)
        # FR-PROJ-04 — no new time on an archived project.
        problem = rules.archived_entry_refusal(
            project_name=known[entry.project_id]["name"],
            is_archived=known[entry.project_id]["is_archived"],
            already_logged=entry.key in existing,
        )
        if problem:
            raise TimesheetRefused(problem)
        # FR-PROJ-08 — no time on work not yet won.
        problem = rules.tentative_entry_refusal(
            project_name=known[entry.project_id]["name"],
            is_tentative=rules.is_tentative(known[entry.project_id]),
            already_logged=entry.key in existing,
        )
        if problem:
            raise TimesheetRefused(problem)

    # Q-07: logging against a project you are not allocated to is allowed. The
    # person who helped out for an afternoon is exactly the effort a budget
    # conversation misses, and refusing it pushes that work into nothing.

    phases_by_project = _phases_by_project()

    saved = []
    for entry in parsed:
        data = {
            "user_id": user_id,
            "date": day.isoformat(),
            "project_id": entry.project_id,
            "activity": entry.activity,
            "phase_id": (
                rules.phase_for(day, phases_by_project.get(entry.project_id, []))
                if entry.project_id
                else None
            ),
            "hours_office": str(entry.hours_office),
            "hours_home": str(entry.hours_home),
            "note": entry.note,
        }
        current = existing.get(entry.key)
        # Spec 005 retired 003's cost_rate_snapshot: the cost of an entry is
        # now derived from the CTC period covering its date, so nothing about
        # price is written here at all.
        if current is None:
            saved.append(db.insert_time_entry(data))
        else:
            saved.append(db.update_time_entry(current["id"], data))

    # Lines the person removed from the day.
    submitted = {e.key for e in parsed}
    for key, row in existing.items():
        if key not in submitted:
            db.delete_time_entry(row["id"])

    audit.record(
        action="timesheet.saved",
        target_table="time_entries",
        target_id=f"{user_id}:{day.isoformat()}",
        actor_id=actor_id,
        after={
            "date": day.isoformat(),
            "lines": len(parsed),
            "total_hours": str(rules.day_total(parsed)),
        },
    )
    return {"date": day.isoformat(), "entries": len(saved), "total": str(rules.day_total(parsed))}


def week_for(user_id: str, monday: date) -> dict[str, Any]:
    """Seven days of one person's timesheet — the review screen."""
    sunday = monday + timedelta(days=6)
    today = today_in_company_tz()
    grace = _grace_days()

    entries = db.list_time_entries(user_ids=[user_id], start=monday, end=sunday)
    projects = {p["id"]: p for p in db.list_projects(include_archived=True)}
    from app.services.holidays import holidays_by_person

    holidays = holidays_by_person([user_id], monday, sunday)[user_id]  # spec 006 FR-LOC-02
    booked = bookings_by_day_for([user_id], monday, sunday).get(user_id, {})

    days = []
    for offset in range(7):
        day = monday + timedelta(days=offset)
        on_day = [e for e in entries if e["date"] == day.isoformat()]
        booking = booked.get(day)
        days.append(
            {
                "date": day.isoformat(),
                "is_today": day == today,
                "locked": rules.is_locked(day, today, grace_days=grace),
                "holiday": day in holidays,
                # Leave only; work from home is a working day (`wfh`).
                "on_leave": booking["duration"]
                if booking and is_leave(booking["category"])
                else None,
                "wfh": booking["duration"] if booking and booking["category"] == "wfh" else None,
                "booked": booking,
                "entries": [_present_entry(e, projects) for e in on_day],
                "total": str(
                    sum(
                        (
                            Decimal(str(e["hours_office"])) + Decimal(str(e["hours_home"]))
                            for e in on_day
                        ),
                        ZERO,
                    )
                ),
            }
        )

    # FR-ANALYTICS-07 — the one definition of an expected day, shared with
    # coverage: a full day of leave or of approved On Duty is not expected; a
    # half day of either, and a work-from-home or client-location day, are.
    joined_on, left_on = rules.employment(db.get_profile(user_id) or {})
    expected = rules.expected_log_days(
        monday,
        sunday,
        today=today,
        holidays=holidays,
        leave_days={
            day: Decimal(b["duration"])
            for day, b in booked.items()
            if excuses_logging(b["category"], b["status"])
        },
        portal_start=settings_store.portal_start_date(),
        joined_on=joined_on,
        left_on=left_on,
    )
    logged = {d["date"] for d in days if Decimal(d["total"]) > 0}

    return {
        "week_start": monday.isoformat(),
        "days": days,
        "missing_days": [d.isoformat() for d in expected if d.isoformat() not in logged],
        "total": str(
            sum(
                (Decimal(str(e["hours_office"])) + Decimal(str(e["hours_home"])) for e in entries),
                ZERO,
            )
        ),
    }


# ---------------------------------------------------------------------------


def _phases_by_project() -> dict[str, list[tuple[str, date, date]]]:
    out: dict[str, list[tuple[str, date, date]]] = {}
    for phase in db.list_phases():
        out.setdefault(phase["project_id"], []).append(
            (
                phase["id"],
                date.fromisoformat(phase["starts_on"]),
                date.fromisoformat(phase["ends_on"]),
            )
        )
    return out


def _row_key(row: dict[str, Any]) -> str:
    return row["project_id"] if row.get("project_id") else f"activity:{row.get('activity')}"


def _present_entry(row: dict[str, Any], projects: dict[str, dict]) -> dict[str, Any]:
    """Shape an entry for the wire.

    `cost_rate_snapshot` is deliberately NOT here. This function serves the
    person's own timesheet screens, and spec 003 Q-01 says a person does not
    see their own rate. The financial views read the snapshot through
    `app.services.analytics`, behind the manager guard.
    """
    project = projects.get(row.get("project_id") or "", {})
    office = Decimal(str(row["hours_office"]))
    home = Decimal(str(row["hours_home"]))
    return {
        "id": row["id"],
        "project_id": row.get("project_id"),
        "project_name": project.get("name") if row.get("project_id") else None,
        "activity": row.get("activity"),
        "activity_name": rules.ACTIVITY_LABELS.get(row.get("activity") or "", None),
        "phase_id": row.get("phase_id"),
        "hours_office": str(office),
        "hours_home": str(home),
        "total": str(office + home),
        "note": row.get("note"),
    }
