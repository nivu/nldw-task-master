"""The task agent — spec 012 FR-AGT-FOL-01 to -08, FR-AGT-AUTO-01, -03,
NFR-AGT-02, -07, -08; D5, D12; plan §12.4.2, §14.5, §14.6.

Once an hour (`tasks.agent_tick`), for each person inside 10:00–17:00 of
their own day, on a working day: the followed tasks they are doing that are
due a check-in, and their decisions as a requester, in one message, at most
one a day (`task_agent_sends`). From S4 the message also says which tasks
the agent approved for them and, on their first working day of the week,
last week.

`approve` (`tasks.agent_approve`, queued by a reading) approves a routine
task whose every check Claude read as met, as its requester with the actor
kind `agent`; anything else waits for the requester.

- The day is claimed before sending, with its check-ins, and released when
  the message could not be built or no channel took it, so a later hour
  tries again; never after a channel took it, nor when Slack's answer to a
  posted message was lost.
- A day claimed and never sent (a run that stopped) is released by the next
  run after 30 minutes; its check-ins go with it and never counted.
- The run writes no task and no comment (FR-AGT-FOL-07): its writes are
  its own records. The one task write is `approve`'s (FR-AGT-AUTO-04).
- It messages only a task's requester and assignee, about tasks they can
  see (A-4).
- Logs carry ids, channels and outcomes only; counts are of messages in one
  run, never per person (NFR-AGT-02, -07).
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from app.api.deps import CurrentUser
from app.config import settings
from app.domain.tasks import agent, agent_text, ai_rules, outcomes, rollout, rules, visibility
from app.services import holidays, notify, timesheets
from app.services import supabase as db
from app.services.crm import CrmRefused
from app.services.tasks import store, viewer

logger = logging.getLogger("nldw-task-master")

#: NFR-AGT-08.
TICK_SECONDS: Final = 300
#: A claim older than this and still unsent was left by a run that stopped.
STALE: Final = timedelta(minutes=30)
#: FR-AGT-AUTO-03 — approvals read back for the week: last Monday at the
#: earliest, in any zone, whichever day of the week is the first working day.
WEEK_BACK: Final = timedelta(days=14)


def _now() -> datetime:
    """The clock; tests fix it."""
    return datetime.now(UTC)


def _by_due(item: tuple[dict[str, Any], str]) -> tuple:
    task = item[0]
    return (task.get("due_on") is None, str(task.get("due_on") or ""), task.get("title") or "")


def _mark(send_id: str, person_id: str, now: datetime, result: notify.Sent) -> None:
    """Records a day whose message went, tried twice; never releases it.
    Failing both, the claim stays unsent and a run 30 minutes on may send
    the day again (plan §12.4.2)."""
    for _ in range(2):
        try:
            store.mark_agent_sent(send_id, now.isoformat(), result.channel, result.slack_user_id)
            return
        except Exception as exc:
            error = type(exc).__name__
    logger.error(
        '{"event": "task_agent_mark_failed", "send_id": "%s", "person_id": "%s", "error": "%s"}',
        send_id,
        person_id,
        error,
    )


def _week(
    person_id: str,
    profile: dict[str, Any],
    default: int,
    today: Any,
    cal: agent.Calendar,
    *,
    tasks: list[dict[str, Any]],
    followups: dict[str, list[dict[str, Any]]],
    recent: list[dict[str, Any]],
    sees: Any,
) -> dict[str, list[dict[str, Any]]] | None:
    """FR-AGT-AUTO-03 — on the person's first working day of the week, if
    they are active at level 5: the outcomes they asked for approved last
    week, those waiting for their sign-off, and those reported blocked last
    week; None when all three are empty."""
    if (
        not profile.get("is_active")
        or rollout.level_for(profile, default) < outcomes.LEVEL
        or agent.first_working_day(cal, today) != today
    ):
        return None
    zone = ZoneInfo(profile.get("timezone") or rules.DEFAULT_ZONE)
    monday = rules.week_of(today)[0]
    end = datetime.combine(monday, datetime.min.time(), zone)
    start = end - timedelta(days=7)

    def last_week(value: Any) -> bool:
        return value is not None and start <= datetime.fromisoformat(str(value)) < end

    mine = [t for t in tasks if t["created_by"] == person_id and sees(t)]
    week = {
        "approved": [
            t
            for t in recent
            if t["created_by"] == person_id and last_week(t.get("completed_at")) and sees(t)
        ],
        "waiting": [t for t in mine if t.get("submitted_at")],
        "blocked": [
            t
            for t in mine
            if any(
                f.get("answer") == "blocked" and last_week(f.get("answered_at"))
                for f in agent.sent_only(followups.get(t["id"], []))
            )
        ],
    }
    return week if any(week.values()) else None


def approve(verdict_id: str) -> dict[str, Any]:
    """FR-AGT-AUTO-01 — approves the task a reading is of, when every switch
    is on, the task is routine and unchanged since the reading, every check
    was read as met, and its requester is active at level 5; as the
    requester, with the actor kind `agent`. `{approved, reason}`."""
    from app.domain.tasks import service
    from app.domain.tasks.service import TaskActor

    reading = store.get_verdict_by_id(verdict_id)
    task = store.get_task(reading["task_id"]) if reading else None
    profile = db.get_profile(task["created_by"]) if task and task.get("created_by") else None
    if reading is None or task is None or task.get("deleted_at") or profile is None:
        why: str | None = "changed"
    else:
        why = ai_rules.auto_approval_refusal(
            task,
            reading,
            switches=store.switches(),
            requester_active=bool(profile.get("is_active")),
            requester_level=rollout.level_for(profile, store.default_level()),
        )
    if why is None:
        actor = TaskActor(user=CurrentUser(profile), kind="agent", channel=None)
        try:
            service.approve_as_agent(
                actor, task["id"], expect_updated_at=reading["task_updated_at"]
            )
        except CrmRefused as exc:
            why = "changed" if exc.status == 409 else "refused"
    if why is not None:
        logger.info(
            '{"event": "task_agent_approve_skipped", "verdict_id": "%s", "reason": "%s"}',
            verdict_id,
            why,
        )
        return {"approved": False, "reason": why}
    store.mark_verdict_approved(verdict_id, _now().isoformat())
    logger.info(
        '{"event": "task_agent_approved", "verdict_id": "%s", "task_id": "%s"}',
        verdict_id,
        task["id"],
    )
    return {"approved": True, "reason": None}


def tick(now: datetime | None = None) -> dict[str, Any]:
    """FR-AGT-FOL-02, -04 — one run; `{sent, undelivered, out_of_time}`."""
    # `present` reads `services/crm/records`, which imports the notices.
    from app.services.tasks import present

    now = now or _now()
    switches = store.switches()
    if not switches.followups:
        logger.info('{"event": "task_agent_tick_skipped", "reason": "off"}')
        return {"skipped": "off"}
    started = time.monotonic()
    store.release_stale_agent_sends((now - STALE).isoformat())

    rows = store.followed_tasks()
    # S4 (plan §14.6): the agent's approvals not yet reported, and the
    # outcomes approved since last Monday, whose requesters join the run.
    untold = store.untold_agent_approvals() if switches.approvals else []
    recent = store.approved_since((now - WEEK_BACK).isoformat()) if switches.approvals else []
    done = [v["task"] for v in untold if v.get("task")] + recent
    profiles = {
        p["id"]: p
        for p in store.get_profiles(
            sorted(
                {pid for r in (*rows, *done) for pid in (r["created_by"], r["assignee_id"]) if pid}
            )
        )
    }
    default = store.default_level()

    def active(person_id: str | None) -> bool:
        return bool((profiles.get(person_id or "") or {}).get("is_active"))

    tasks = [
        t
        for t in rows
        if active(t["assignee_id"])
        and outcomes.follows(
            t,
            active(t["created_by"]),
            rollout.level_for(profiles[t["created_by"]], default)
            if t["created_by"] in profiles
            else 0,
            switches,
        )
    ]
    followups: dict[str, list[dict[str, Any]]] = {}
    for f in store.followups_for([t["id"] for t in tasks]):
        followups.setdefault(f["task_id"], []).append(f)
    missing = sorted({f["person_id"] for fs in followups.values() for f in fs} - set(profiles))
    names = {
        p["id"]: p.get("display_name") or "Someone"
        for p in [*profiles.values(), *store.get_profiles(missing)]
    }

    people = sorted(
        {pid for t in tasks for pid in (t["created_by"], t["assignee_id"])}
        | {t["created_by"] for t in done if active(t["created_by"])}
    )
    todays = {
        pid: rules.day_of(now, profiles[pid].get("timezone"))
        for pid in people
        if agent.in_window(now, profiles[pid].get("timezone"))
    }
    sent = undelivered = 0
    out_of_time = False
    if todays:
        start = min(todays.values()) - timedelta(days=agent.LOOKBACK_DAYS)
        end = max(todays.values()) + timedelta(days=agent.AHEAD_DAYS)
        away = holidays.holidays_by_person(list(todays), start, end)
        leave = timesheets.leave_days_for(list(todays), start, end)
        links_of: dict[str, list[dict[str, Any]]] = {}
        for link in store.list_links(sorted({t["id"] for t in (*tasks, *done)})):
            links_of.setdefault(link["task_id"], []).append(link)
        base_url = settings.FRONTEND_URL.rstrip("/")

        for person_id, today in todays.items():
            if time.monotonic() - started >= TICK_SECONDS:
                out_of_time = True
                logger.warning('{"event": "task_agent_out_of_time"}')
                break
            cal = agent.calendar_of(away.get(person_id, set()), leave.get(person_id, {}))
            if not cal.working(today):
                continue
            profile = profiles[person_id]
            # FR-AGT-FOL-12 — only a person with My Tasks on can answer.
            answers = rollout.refusal(rollout.level_for(profile, default), 1) is None
            me = viewer.of_profile(profile)

            def sees(task: dict[str, Any], me: visibility.Viewer = me) -> bool:
                facts = present.facts(task, links_of.get(task["id"], []))
                return visibility.sight(me, facts) != "none"

            due = [
                (t, rule)
                for t in tasks
                if answers
                and t["assignee_id"] == person_id
                and (
                    rule := agent.due_checkin(
                        t,
                        followups.get(t["id"], []),
                        today=today,
                        cal=cal,
                        zone=profile.get("timezone"),
                    )
                )
                and sees(t)
            ]
            due.sort(key=_by_due)
            more = len(due) > agent.MAX_CHECKINS
            due = due[: agent.MAX_CHECKINS]
            found = agent.decisions(person_id, tasks, followups, today=today)
            decisions = agent.Decisions(
                waiting=tuple(t for t in found.waiting if sees(t)),
                blocked=tuple(p for p in found.blocked if sees(p[0])),
                more_time=tuple(p for p in found.more_time if sees(p[0])),
                unanswered=tuple(p for p in found.unanswered if sees(p[0])),
                approved=tuple(
                    (v["task"], v)
                    for v in untold
                    if v.get("task") and v["task"]["created_by"] == person_id and sees(v["task"])
                ),
                week=_week(
                    person_id,
                    profile,
                    default,
                    today,
                    cal,
                    tasks=tasks,
                    followups=followups,
                    recent=recent,
                    sees=sees,
                )
                if switches.approvals
                else None,
            )
            if not due and decisions.empty():
                continue

            told = [
                f["id"]
                for _, f in (*decisions.blocked, *decisions.more_time, *decisions.unanswered)
            ]
            try:
                claimed = store.claim_agent_send(
                    person_id,
                    today.isoformat(),
                    [{"task_id": t["id"], "rule": rule} for t, rule in due],
                    {
                        "followups": told,
                        "verdicts": [v["id"] for _, v in agent_text.shown_approved(decisions)],
                    },
                )
            except Exception as exc:
                logger.error(
                    '{"event": "task_agent_claim_failed", "person_id": "%s", "error": "%s"}',
                    person_id,
                    type(exc).__name__,
                )
                continue
            if claimed is None:
                continue
            send_id = claimed["send_id"]
            try:
                asked = {f["task_id"]: f["id"] for f in claimed["followups"]}
                path = (
                    "/crm" if (profile.get("account_type") or "staff") == "crm_only" else "/tasks"
                )
                text, blocks = agent_text.compose(
                    checkins=[agent_text.Checkin(t, rule, asked[t["id"]]) for t, rule in due],
                    decisions=decisions,
                    names=names,
                    base_url=base_url,
                    path=path,
                    today=today,
                    more_checkins=more,
                )
            except Exception as exc:
                store.release_agent_send(send_id)
                logger.error(
                    '{"event": "task_agent_build_failed", "person_id": "%s", "error": "%s"}',
                    person_id,
                    type(exc).__name__,
                )
                continue

            result = notify.send_one(
                notify.Message(
                    recipient_email=profile["email"],
                    recipient_name=profile.get("display_name") or profile["email"],
                    subject=agent_text.SUBJECT,
                    body=text,
                ),
                blocks,
            )
            if result.channel is None:
                store.release_agent_send(send_id)
                undelivered += 1
                logger.warning(
                    '{"event": "task_agent_undelivered", "send_id": "%s", "person_id": "%s"}',
                    send_id,
                    person_id,
                )
                continue
            _mark(send_id, person_id, now, result)
            sent += 1
            if result.unconfirmed:
                logger.warning(
                    '{"event": "task_agent_sent", "send_id": "%s", "person_id": "%s", '
                    '"channel": "%s", "unconfirmed": true}',
                    send_id,
                    person_id,
                    result.channel,
                )
            else:
                logger.info(
                    '{"event": "task_agent_sent", "send_id": "%s", "person_id": "%s", '
                    '"channel": "%s"}',
                    send_id,
                    person_id,
                    result.channel,
                )

    done = {"sent": sent, "undelivered": undelivered, "out_of_time": out_of_time}
    logger.info(
        '{"event": "task_agent_tick_done", "sent": %d, "undelivered": %d, "out_of_time": %s}',
        sent,
        undelivered,
        "true" if out_of_time else "false",
    )
    return done
