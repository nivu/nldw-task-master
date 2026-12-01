"""The agent's rules — spec 012 FR-AGT-FOL-02, -04 to -06, -11,
FR-AGT-AUTO-01, -03; D5; plan §12.2.2, §14.6.

Which followed task is due a check-in today, what a requester is told (from
S4 also the agent's approvals and, on their first working day of the week,
the week), and when the person a check-in was sent to may answer it. Everything is counted
in the person's own working days: a weekend, a holiday of their location
and a day with any leave booked (half-day and pending included, work from
home not) are not working days (D5).

- `followups` are rows of `task_followups`, newest first, each with `sent`
  (its message was sent). A check-in counts only once it was sent
  (FR-AGT-FOL-02), so every rule reads `sent_only(followups)`.
- A refusal is `(status, sentence)`, the sentence safe to show.

Pure: the job and the service pass the rows, the calendar and `today`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final
from zoneinfo import ZoneInfo

from app.domain import calendar
from app.domain.tasks import rules
from app.domain.tasks.outcomes import CLOSED, Refusal

#: FR-AGT-FOL-04 — the window, in the person's own zone: start inclusive,
#: end exclusive.
WINDOW_START: Final = time(10, 0)
WINDOW_END: Final = time(17, 0)
#: FR-AGT-FOL-02.
UNTOUCHED_DAYS: Final = 3
#: Working days between check-ins on one task.
GAP_DAYS: Final = 3
#: FR-AGT-FOL-05.
UNANSWERED: Final = 2
#: Calendar days of holidays and leave read back, and ahead.
LOOKBACK_DAYS: Final = 21
AHEAD_DAYS: Final = 14
MORE_TIME_DAYS: Final = 90
NOTE_MAX: Final = 500
#: Per message (Slack's 50-block limit).
MAX_CHECKINS: Final = 10
MAX_DECISIONS: Final = 20
RULES: Final = ("overdue", "due_soon", "untouched")
ANSWERS: Final = ("on_track", "blocked", "more_time")
RULE_LABEL: Final = {
    "overdue": "Overdue",
    "due_soon": "Due soon",
    "untouched": "No change for three working days",
}
#: Notices' `by` for an agent's approval (S4).
AGENT: Final = "agent"

NOT_YOURS: Final = "Only the person this check-in was sent to can answer it."
ANSWERED: Final = "This check-in has already been answered."
NO_CHECKIN: Final = "There is no check-in to answer on this task."
SAY_WHAT: Final = "Say what is in the way."
PICK_DATE: Final = "Pick the date you need."
AFTER_TODAY: Final = "Pick a date after today."
WITHIN: Final = "Pick a date within 90 days."
NO_DATE_HERE: Final = "Only Need more time takes a date."
DATE_SENTENCES: Final = (PICK_DATE, AFTER_TODAY, WITHIN)


def _at(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def _day(value: Any) -> date | None:
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _short(day: date) -> str:
    return f"{day.day} {day:%b}"


@dataclass(frozen=True)
class Calendar:
    """A person's days away: holidays of their location and leave."""

    away: frozenset[date]

    def working(self, day: date) -> bool:
        return not calendar.is_weekend(day) and day not in self.away


def calendar_of(holidays: set[date], leave: dict[date, Decimal]) -> Calendar:
    """D5 — any leave counts, half-day and pending included."""
    return Calendar(frozenset(holidays) | frozenset(d for d, f in leave.items() if f > 0))


def in_window(now: datetime, zone: str | None) -> bool:
    """FR-AGT-FOL-04 — 10:00 to 17:00 in the person's own zone."""
    return WINDOW_START <= now.astimezone(ZoneInfo(zone or rules.DEFAULT_ZONE)).time() < WINDOW_END


def working_days(cal: Calendar, after: date, before: date) -> int:
    """The number of working days strictly between `after` and `before`."""
    count, day = 0, after + timedelta(days=1)
    while day < before:
        count += cal.working(day)
        day += timedelta(days=1)
    return count


def next_working_day(cal: Calendar, day: date) -> date:
    """The first working day after `day`; `day + AHEAD_DAYS` when none is
    within `AHEAD_DAYS`."""
    for n in range(1, AHEAD_DAYS + 1):
        if cal.working(day + timedelta(days=n)):
            return day + timedelta(days=n)
    return day + timedelta(days=AHEAD_DAYS)


def sent_only(followups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """FR-AGT-FOL-02 — the check-ins whose message was sent."""
    return [f for f in followups if f.get("sent")]


def active_on(task: dict[str, Any], followups: list[dict[str, Any]], zone: str | None) -> date:
    """The person's local date of the task's last change or check-in answer."""
    moments = [_at(task["updated_at"])] + [
        _at(f["answered_at"]) for f in followups if f.get("answered_at")
    ]
    return rules.day_of(max(moments), zone)


def checkin_rule(
    task: dict[str, Any], *, today: date, cal: Calendar, last_active: date
) -> str | None:
    """FR-AGT-FOL-02 — the rule a task is due a check-in by, or None."""
    due = _day(task.get("due_on"))
    if due is not None and due < today:
        return "overdue"
    if due is not None and today <= due <= next_working_day(cal, today):
        return "due_soon"
    if working_days(cal, last_active, today) >= UNTOUCHED_DAYS:
        return "untouched"
    return None


def _since(task: dict[str, Any], followups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    changed = _at(task["updated_at"])
    return [f for f in sent_only(followups) if _at(f["asked_at"]) > changed]


def _two_unanswered(since: list[dict[str, Any]]) -> bool:
    return len(since) >= UNANSWERED and all(f.get("answer") is None for f in since[:UNANSWERED])


def quiet(task: dict[str, Any], followups: list[dict[str, Any]], *, today: date) -> bool:
    """FR-AGT-FOL-02, -05 — no check-in after two unanswered since the task
    last changed, nor before the date a *Need more time* answer asked for
    unless the task changed since."""
    if _two_unanswered(_since(task, followups)):
        return True
    answered = [f for f in sent_only(followups) if f.get("answer")]
    if not answered:
        return False
    newest = answered[0]
    return (
        newest["answer"] == "more_time"
        and _day(newest["answer_due_on"]) >= today
        and _at(newest["answered_at"]) > _at(task["updated_at"])
    )


def due_checkin(
    task: dict[str, Any],
    followups: list[dict[str, Any]],
    *,
    today: date,
    cal: Calendar,
    zone: str | None,
) -> str | None:
    """FR-AGT-FOL-02 — the rule this task is due a check-in by today, or None."""
    sent = sent_only(followups)
    if task.get("submitted_at") or quiet(task, sent, today=today):
        return None
    if sent and working_days(cal, _day(sent[0]["asked_on"]), today + timedelta(days=1)) < GAP_DAYS:
        return None
    return checkin_rule(task, today=today, cal=cal, last_active=active_on(task, sent, zone))


def unanswered(
    task: dict[str, Any], followups: list[dict[str, Any]], *, today: date
) -> dict[str, Any] | None:
    """FR-AGT-FOL-05 — the second of two unanswered check-ins, to tell the
    requester of once, from the day after it was asked."""
    since = _since(task, followups)
    if not _two_unanswered(since):
        return None
    newest = since[0]
    if _day(newest["asked_on"]) < today and newest.get("told_send_id") is None:
        return newest
    return None


@dataclass(frozen=True)
class Decisions:
    """FR-AGT-FOL-06 — a requester's part of the daily message."""

    #: Tasks submitted to this requester.
    waiting: tuple[dict[str, Any], ...] = ()
    #: (task, followup) pairs.
    blocked: tuple[tuple[dict[str, Any], dict[str, Any]], ...] = ()
    more_time: tuple[tuple[dict[str, Any], dict[str, Any]], ...] = ()
    unanswered: tuple[tuple[dict[str, Any], dict[str, Any]], ...] = ()
    #: S4 (FR-AGT-AUTO-01): (task, verdict) pairs the agent approved.
    approved: tuple[tuple[dict[str, Any], dict[str, Any]], ...] = ()
    #: S4 (FR-AGT-AUTO-03): {"approved", "waiting", "blocked"} task lists;
    #: None when all three are empty.
    week: dict[str, list[dict[str, Any]]] | None = None

    def empty(self) -> bool:
        """FR-AGT-FOL-06: nothing is sent when every part is empty."""
        return not (
            self.waiting
            or self.blocked
            or self.more_time
            or self.unanswered
            or self.approved
            or self.week is not None
        )


def decisions(
    requester_id: str,
    tasks: list[dict[str, Any]],
    followups: dict[str, list[dict[str, Any]]],
    *,
    today: date,
) -> Decisions:
    """FR-AGT-FOL-06 — over the followed tasks this person asked for: those
    waiting for their sign-off; each *Blocked* and *Need more time* answer
    not yet reported; and each task whose two latest check-ins went
    unanswered, not yet reported. A check-in is named with its person."""
    waiting, blocked, more_time, quiet_ones = [], [], [], []
    for task in tasks:
        if task.get("created_by") != requester_id:
            continue
        rows = sent_only(followups.get(task["id"], []))
        if task.get("submitted_at"):
            waiting.append(task)
        for f in rows:
            if f.get("told_send_id") is None and f.get("answer") == "blocked":
                blocked.append((task, f))
            elif f.get("told_send_id") is None and f.get("answer") == "more_time":
                more_time.append((task, f))
        second = unanswered(task, rows, today=today)
        if second is not None:
            quiet_ones.append((task, second))
    return Decisions(tuple(waiting), tuple(blocked), tuple(more_time), tuple(quiet_ones))


def answer_refusal(
    followup: dict[str, Any],
    task: dict[str, Any],
    actor_id: str,
    answer: str,
    note: str | None,
    due_on: date | None,
    today: date,
) -> Refusal | None:
    """FR-AGT-FOL-11 — whether this person may give this answer now."""
    if followup.get("person_id") != actor_id:
        return 403, NOT_YOURS
    if task.get("assignee_id") != followup.get("person_id"):
        return 422, NO_CHECKIN
    if task.get("status") not in rules.OPEN:
        return 422, CLOSED
    if followup.get("answer"):
        return 422, ANSWERED
    if answer == "blocked" and not (note or "").strip():
        return 422, SAY_WHAT
    if due_on is not None and answer != "more_time":
        return 422, NO_DATE_HERE
    if answer == "more_time" and due_on is None:
        return 422, PICK_DATE
    if due_on is not None and due_on <= today:
        return 422, AFTER_TODAY
    if due_on is not None and due_on > today + timedelta(days=MORE_TIME_DAYS):
        return 422, WITHIN
    return None


def answer_text(answer: str, note: str | None, due_on: date | None) -> str:
    """FR-AGT-FOL-03 — the `checkin` comment's body."""
    note = (note or "").strip()
    if answer == "on_track":
        return "On track."
    if answer == "blocked":
        return f"Blocked: {note}"
    until = f"Needs more time, until {due_on.day} {due_on:%b %Y}"
    return f"{until}: {note}" if note else f"{until}."


def why(rule: str, task: dict[str, Any], today: date) -> str:
    """Why a task is due a check-in, in words."""
    due = _day(task.get("due_on"))
    if rule == "overdue" and due is not None:
        return f"Overdue since {_short(due)}"
    if rule == "due_soon" and due is not None:
        if due == today:
            return "Due today"
        if due == today + timedelta(days=1):
            return "Due tomorrow"
        return f"Due on {due:%a} {_short(due)}"
    return RULE_LABEL[rule]


def first_working_day(cal: Calendar, today: date) -> date | None:
    """FR-AGT-AUTO-03 — the first working day of `today`'s week (Monday to
    Sunday), or None when the week has none."""
    monday, sunday = rules.week_of(today)
    day = monday
    while day <= sunday:
        if cal.working(day):
            return day
        day += timedelta(days=1)
    return None
