"""The task agent's hourly run — spec 012 S2: FR-AGT-FOL-01 to -08, NFR-AGT-02,
-07, -08; D5, D12; plan §12.4.2; `services/tasks/agent.tick`. S4:
FR-AGT-AUTO-01, -03; plan §14.6 (TestApprovedToldOnce, TestWeek).

The world is `TaskWorld` with the switch on (`agent_switches`, never
`app_settings`). Chitra (level 5) asks; Arun (level 1, Asia/Kolkata) does;
Tamil is CRM-only in Australia/Sydney. Every task was last changed in
September, so it is "untouched" unless a test says otherwise. Runs are at
noon IST unless a test says otherwise; Tuesday 20 October 2026 is a working
day. `notify.send_one` is recorded (`world.sent`) and answers Slack, except
in `TestChannels`, which drives `slack.post_dm` through a fake `_execute`.

Acceptance criteria (spec §13, S2):
- "With `tasks_agent_followups` off ... the hourly job sends nothing and
  writes nothing" — TestOff.
- "With it on, a followed task due tomorrow gets its assignee exactly one
  message at the first hourly run inside 10:00–17:00 ..., with that task and
  three buttons; a second run the same day sends nothing" — TestLimits.
- "Two followed tasks due a check-in for the same person, and that person's
  own task waiting for their sign-off, arrive in one message" —
  TestOneMessage.
- "Nothing is sent ... on a Saturday, on a holiday of their location, or on
  a day with half-day pending leave; at 09:59 or 17:00 local time; or for a
  task whose requester is below level 5, whose requester turned 'Agent
  follows up' off, or that is private, submitted, or has no outcome" —
  TestLimits, TestWhoIsFollowed.
- "A person in Australia/Sydney is messaged inside their own 10:00–17:00" —
  TestLimits.
- "A person with a Slack account gets the message on Slack only; a person
  with none gets it by email only; with neither configured nothing is
  recorded as sent and a later hour tries again" and "A Slack lookup that
  is rate-limited ... sends no email; ... A timeout on the message itself
  after it was posted sends nothing more that day" — TestChannels,
  TestReleaseOnFailure.
- "A day claimed but never sent ... is released within the hour after, and
  its check-ins never count as unanswered" — TestStaleClaims.
- "*Blocked* ... the requester's next daily message lists the task under
  'Reported blocked' once, and the one after does not" — TestDecisions.
- "*Need more time* with a date ... no check-in is sent on the task before
  that date unless the task changes" — TestDecisions.
- "Two unanswered check-ins on a task stop further check-ins on it; the
  requester is told once, the next day; editing the task starts the rules
  again" — TestUnanswered.
- "Every agent message says it is from the portal's task agent and how to
  stop it, and its subject carries no title; no log line ... contains a
  title, an outcome, a criterion or a note" — TestNoTitleInLogs.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

import pytest
from crm_ai_fakes import fix_clock
from pydantic import SecretStr
from tasks_fake import ID, TASK_PEOPLE, TaskWorld
from test_task_signoff_routes import CRITERIA, NOTE, OUTCOME, _asked, _ok

from app.config import settings
from app.domain.tasks import agent, agent_text, outcomes, visibility
from app.services import notify
from app.services.notify import email as email_adapter
from app.services.notify import slack
from app.services.tasks import agent as agent_jobs

#: Noon IST on Tuesday 20 October 2026.
TUE = datetime(2026, 10, 20, 6, 30, tzinfo=UTC)
TITLE = "Renew the cert"
#: The real sender, for `TestChannels`; every other test records it.
SEND_ONE = notify.send_one


def at(day: int, hour: int = 12, minute: int = 0) -> datetime:
    """October 2026, IST wall clock."""
    return datetime(2026, 10, day, hour, minute, tzinfo=UTC) - timedelta(hours=5, minutes=30)


@pytest.fixture
def world(monkeypatch) -> TaskWorld:
    w = TaskWorld(monkeypatch)
    w.fake.profiles[ID["creator"]]["tasks_level"] = 5
    w.fake.tasks.agent_switches = outcomes.Switches(followups=True)
    w.sent = []
    w.answer = notify.Sent("slack", "U-1")
    fix_clock(monkeypatch, TUE, agent_jobs)

    def send_one(message, blocks):
        w.sent.append((message, blocks))
        return w.answer

    monkeypatch.setattr(notify, "send_one", send_one)
    return w


def followed(world: TaskWorld, **values) -> dict:
    """Chitra's task for Arun with an outcome, its row changed by `values`."""
    assignee = values.pop("assignee_id", "assignee")
    task = _asked(world, assignee_id=assignee)
    world.tasks[task["id"]].update(values)
    return world.tasks[task["id"]]


def run(world: TaskWorld, now: datetime = TUE) -> dict:
    """One run at `now`; the fake's records take the same clock (the
    fixture's `fix_clock` restores it)."""
    agent_jobs._now = lambda: now
    return agent_jobs.tick(now)


def to(world: TaskWorld) -> list[str]:
    return [m.recipient_email for m, _ in world.sent]


def email(key: str) -> str:
    return TASK_PEOPLE[ID[key]]["email"]


def sends(world: TaskWorld) -> list[dict]:
    return list(world.fake.rows["task_agent_sends"].values())


def followups(world: TaskWorld) -> list[dict]:
    return list(world.fake.rows["task_followups"].values())


def actions(blocks: list[dict]) -> list[dict]:
    return [b for b in blocks if b["type"] == "actions"]


def answer(
    world: TaskWorld, f: dict, value: str, *, note=None, due_on=None, when: datetime
) -> None:
    world.fake.tasks.answer_followup(f["id"], f["person_id"], value, note, due_on)
    world.fake.rows["task_followups"][f["id"]]["answered_at"] = when.isoformat()


class TestOff:
    def test_nothing_sent_and_nothing_written(self, world):
        followed(world)
        world.fake.tasks.agent_switches = outcomes.OFF
        assert run(world) == {"skipped": "off"}
        assert world.sent == [] and sends(world) == [] and followups(world) == []


class TestWhoIsFollowed:
    def test_a_followed_task_is_checked_in_on(self, world):
        task = followed(world)
        assert run(world) == {"sent": 1, "undelivered": 0, "out_of_time": False}
        [(message, blocks)] = world.sent
        assert message.recipient_email == email("assignee")
        assert message.subject == agent_text.SUBJECT
        [buttons] = actions(blocks)
        [f] = followups(world)
        assert (f["task_id"], f["person_id"], f["rule"]) == (
            task["id"],
            ID["assignee"],
            "untouched",
        )
        assert buttons["block_id"] == f"task_checkin:{f['id']}"
        [send] = sends(world)
        assert (send["person_id"], send["local_date"], send["channel"], send["slack_user_id"]) == (
            ID["assignee"],
            "2026-10-20",
            "slack",
            "U-1",
        )

    @pytest.mark.parametrize(
        "change",
        [
            "below_5",
            "off",
            "private",
            "no_outcome",
            "inactive_assignee",
            "inactive_requester",
            "assignee_tasks_off",
        ],
    )
    def test_not_followed(self, world, change):
        task = followed(world)
        if change == "below_5":
            world.fake.profiles[ID["creator"]]["tasks_level"] = 4
        elif change == "assignee_tasks_off":
            world.fake.profiles[ID["assignee"]]["tasks_level"] = 0
        elif change == "off":
            task["follow"] = False
        elif change == "private":
            task["assignee_id"] = ID["creator"]
        elif change == "no_outcome":
            task.update(outcome=None, criteria=[])
        elif change == "inactive_assignee":
            world.fake.profiles[ID["assignee"]]["is_active"] = False
        else:
            world.fake.profiles[ID["creator"]]["is_active"] = False
        run(world)
        assert world.sent == [] and followups(world) == []

    def test_a_submitted_task_gets_no_checkin_but_waits_on_its_requester(self, world):
        task = followed(world)
        _ok(world.call("assignee", "POST", f"/{task['id']}/submit", json=NOTE))
        world.messages.clear()
        run(world)
        assert to(world) == [email("creator")]
        assert followups(world) == []
        text = world.sent[0][0].body
        assert "Waiting for your sign-off" in text and "Arun Assignee, submitted" in text

    def test_a_crm_task_is_never_followed(self, world):
        world.add(
            "creator",
            assignee_id="member",
            links=[{"record_type": "company", "record_id": world.acme["id"]}],
        )
        run(world)
        assert world.sent == []


class TestLimits:
    def test_once_a_day(self, world):
        followed(world, due_on="2026-10-21")
        run(world, at(20, 11))
        run(world, at(20, 12))
        run(world, at(20, 16, 59))
        assert len(world.sent) == 1
        [f] = followups(world)
        assert f["rule"] == "due_soon"
        assert "Due tomorrow" in world.sent[0][1][1]["text"]["text"]

    def test_a_saturday(self, world):
        followed(world)
        run(world, at(24))
        assert world.sent == []

    def test_a_holiday(self, world):
        followed(world)
        world.away("assignee", date(2026, 10, 20), holiday=True)
        run(world)
        assert world.sent == []

    def test_half_day_pending_leave(self, world):
        followed(world)
        world.away("assignee", date(2026, 10, 20), leave="0.5")
        run(world)
        assert world.sent == []

    @pytest.mark.parametrize(("hour", "minute"), [(9, 59), (17, 0)])
    def test_outside_the_window(self, world, hour, minute):
        followed(world)
        run(world, at(20, hour, minute))
        assert world.sent == []

    def test_the_first_run_inside_the_window(self, world):
        followed(world)
        run(world, at(20, 9, 59))
        run(world, at(20, 10, 0))
        assert len(world.sent) == 1

    def test_sydney_has_its_own_hours(self, world):
        followed(world, assignee_id="seller")
        # Noon IST is 17:30 in Sydney: outside its window.
        run(world, TUE)
        assert world.sent == []
        # 10:00 in Sydney on the 21st is 04:30 IST: outside Kolkata's.
        run(world, datetime(2026, 10, 20, 23, 0, tzinfo=UTC))
        assert to(world) == [email("seller")]
        [send] = sends(world)
        assert send["local_date"] == "2026-10-21"


class TestOneMessage:
    def test_two_checkins_and_a_decision_in_one(self, world):
        followed(world, title="One")
        followed(world, title="Two", due_on="2026-10-21")
        # Arun asked Chitra for something, which she has submitted to him.
        world.fake.profiles[ID["assignee"]]["tasks_level"] = 5
        mine = world.add("assignee", assignee_id="creator", title="His own ask")
        _ok(world.call("assignee", "PATCH", f"/{mine['id']}", json={"outcome": OUTCOME}))
        _ok(world.call("creator", "POST", f"/{mine['id']}/submit", json=NOTE))
        world.fake.profiles[ID["creator"]]["tasks_level"] = 5
        run(world)
        [(message, blocks)] = [s for s in world.sent if s[0].recipient_email == email("assignee")]
        assert len(actions(blocks)) == 2
        assert "Waiting for your sign-off" in message.body
        assert len([s for s in sends(world) if s["person_id"] == ID["assignee"]]) == 1

    def test_due_first_then_by_title(self, world):
        followed(world, title="B", due_on=None)
        followed(world, title="A", due_on="2026-10-21")
        followed(world, title="C", due_on="2026-10-19")
        run(world)
        [(_, blocks)] = world.sent
        titles = [b["text"]["text"] for b in blocks if b.get("block_id", "").startswith("task:")]
        assert [t.split("|")[1].split(">")[0] for t in titles] == ["C", "A", "B"]


class TestChannels:
    @pytest.fixture
    def slack_api(self, world, monkeypatch):
        monkeypatch.setattr(notify, "send_one", SEND_ONE)
        monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", SecretStr("xoxb-test"))
        monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
        answers = {"users.lookupByEmail": {"ok": True, "user": {"id": "U-ARUN"}}}
        answers["chat.postMessage"] = {"ok": True}
        calls: list[str] = []

        def execute(request, label, timeout=10):
            calls.append(label)
            return answers[label]

        monkeypatch.setattr(slack, "_execute", execute)
        mails: list = []
        monkeypatch.setattr(email_adapter, "send", lambda m, **kw: mails.append(m) or True)
        return answers, calls, mails

    def test_slack_only(self, world, slack_api):
        answers, calls, mails = slack_api
        followed(world)
        run(world)
        assert calls == ["users.lookupByEmail", "chat.postMessage"] and mails == []
        [send] = sends(world)
        assert (send["channel"], send["slack_user_id"]) == ("slack", "U-ARUN")

    def test_email_only_without_a_slack_account(self, world, slack_api):
        answers, calls, mails = slack_api
        answers["users.lookupByEmail"] = {"ok": False, "error": "users_not_found"}
        followed(world)
        run(world)
        assert calls == ["users.lookupByEmail"] and len(mails) == 1
        assert mails[0].subject == agent_text.SUBJECT
        [send] = sends(world)
        assert (send["channel"], send["slack_user_id"]) == ("email", None)

    def test_the_crm_link_for_a_crm_only_person(self, world, slack_api):
        answers, _, mails = slack_api
        answers["users.lookupByEmail"] = {"ok": False, "error": "users_not_found"}
        task = followed(world, assignee_id="seller")
        run(world, datetime(2026, 10, 20, 23, 0, tzinfo=UTC))
        [mail] = mails
        assert f"{settings.FRONTEND_URL.rstrip('/')}/crm?task={task['id']}" in mail.body

    def test_a_rate_limited_lookup_sends_no_email_and_releases(self, world, slack_api):
        answers, calls, mails = slack_api
        answers["users.lookupByEmail"] = {"ok": False, "error": "ratelimited"}
        followed(world)
        assert run(world)["undelivered"] == 1
        assert mails == [] and sends(world) == [] and followups(world) == []
        # A later hour sends on Slack.
        answers["users.lookupByEmail"] = {"ok": True, "user": {"id": "U-ARUN"}}
        run(world, at(20, 13))
        assert [s["channel"] for s in sends(world)] == ["slack"]

    def test_a_timed_out_post_keeps_the_day(self, world, slack_api, caplog):
        caplog.set_level(logging.INFO, logger="nldw-task-master")
        answers, calls, mails = slack_api
        answers["chat.postMessage"] = {"ok": False, "transport_failed": True}
        followed(world)
        assert run(world)["sent"] == 1
        [send] = sends(world)
        assert send["channel"] == "slack" and send["sent_at"]
        assert '"unconfirmed": true' in caplog.text
        calls.clear()
        run(world, at(20, 13))
        assert calls == [] and mails == []


class TestReleaseOnFailure:
    def test_no_channel_releases_the_day(self, world):
        followed(world)
        world.answer = notify.Sent(None)
        assert run(world) == {"sent": 0, "undelivered": 1, "out_of_time": False}
        assert sends(world) == [] and followups(world) == []
        world.answer = notify.Sent("email")
        run(world, at(20, 13))
        assert [s["channel"] for s in sends(world)] == ["email"]

    def test_a_message_that_cannot_be_built(self, world, monkeypatch, caplog):
        followed(world)

        def broken(**kwargs):
            raise ValueError("boom")

        monkeypatch.setattr(agent_text, "compose", broken)
        run(world)
        assert world.sent == [] and sends(world) == [] and followups(world) == []
        assert "task_agent_build_failed" in caplog.text


class TestStaleClaims:
    def test_an_unsent_claim_is_released_and_never_counts(self, world):
        task = followed(world, due_on="2026-10-15")
        tasks = world.fake.tasks
        for day in ("2026-10-16", "2026-10-19"):
            claimed = tasks.claim_agent_send(
                ID["assignee"], day, [{"task_id": task["id"], "rule": "overdue"}], {"followups": []}
            )
            tasks.rows["task_agent_sends"][claimed["send_id"]]["claimed_at"] = (
                "2026-10-19T00:00:00+00:00"
            )
        run(world)
        # Both stale claims went with their check-ins; today's was sent.
        assert [s["local_date"] for s in sends(world)] == ["2026-10-20"]
        assert [f["asked_on"] for f in followups(world)] == ["2026-10-20"]

    def test_a_recent_unsent_claim_of_today_is_kept(self, world):
        task = followed(world)
        world.fake.tasks.claim_agent_send(
            ID["assignee"],
            "2026-10-20",
            [{"task_id": task["id"], "rule": "untouched"}],
            {"followups": []},
        )
        run(world)
        assert world.sent == []


class TestUnanswered:
    def test_two_unanswered_stop_checkins_and_tell_the_requester_once(self, world):
        task = followed(world, due_on="2026-10-15")
        run(world, at(20))
        run(world, at(21))
        run(world, at(22))
        run(world, at(23))
        assert [f["asked_on"] for f in sorted(followups(world), key=lambda f: f["asked_on"])] == [
            "2026-10-20",
            "2026-10-23",
        ]
        world.sent.clear()
        run(world, at(26))
        assert to(world) == [email("creator")]
        assert "No answer to two check-ins" in world.sent[0][0].body
        assert "Arun Assignee, asked on 23 Oct" in world.sent[0][0].body
        world.sent.clear()
        run(world, at(27))
        assert world.sent == []
        # A change starts the rules again.
        task["updated_at"] = at(27, 11).isoformat()
        run(world, at(28))
        assert to(world) == [email("assignee")]


class TestDecisions:
    def test_blocked_is_reported_once_with_the_answerer(self, world):
        task = followed(world)
        run(world, at(20))
        [f] = followups(world)
        answer(world, f, "blocked", note="No DNS access", when=at(20, 13))
        world.sent.clear()
        run(world, at(21))
        [(message, _)] = [s for s in world.sent if s[0].recipient_email == email("creator")]
        assert "Reported blocked" in message.body
        assert "Arun Assignee: No DNS access" in message.body
        assert world.fake.rows["task_followups"][f["id"]]["told_send_id"] is not None
        world.sent.clear()
        run(world, at(22))
        assert email("creator") not in to(world)
        assert task["id"]

    def test_more_time_waits_for_the_date(self, world):
        task = followed(world, due_on="2026-10-15")
        run(world, at(20))
        [f] = followups(world)
        answer(world, f, "more_time", due_on="2026-10-28", when=at(20, 13))
        world.sent.clear()
        run(world, at(21))
        assert to(world) == [email("creator")]
        assert "Asked for more time" in world.sent[0][0].body
        world.sent.clear()
        for day in (22, 23, 26, 27, 28):
            run(world, at(day))
        assert world.sent == []
        run(world, at(29))
        assert to(world) == [email("assignee")]
        assert task["id"]

    def test_more_time_ends_when_the_task_changes(self, world):
        task = followed(world, due_on="2026-10-15")
        run(world, at(20))
        [f] = followups(world)
        answer(world, f, "more_time", due_on="2026-10-28", when=at(20, 13))
        task["updated_at"] = at(21, 11).isoformat()
        for day in (21, 22, 23):
            run(world, at(day))
        assert email("assignee") in to(world)

    def test_a_requester_with_nothing_to_decide_gets_nothing(self, world):
        followed(world)
        run(world)
        assert email("creator") not in to(world)


class TestSight:
    def test_a_task_the_person_cannot_see_is_left_out(self, world, monkeypatch):
        hidden = followed(world, title="Hidden")
        followed(world, title="Seen")
        real = visibility.sight

        def sight(me, facts):
            return "none" if facts.id == hidden["id"] else real(me, facts)

        monkeypatch.setattr(visibility, "sight", sight)
        run(world)
        [(message, blocks)] = world.sent
        assert "Seen" in message.body and "Hidden" not in message.body
        assert len(actions(blocks)) == 1


class TestNoTaskWrite:
    def test_the_job_writes_no_task_or_comment(self, world):
        followed(world)
        before = {k: dict(v) for k, v in world.tasks.items()}
        applied = len(world.fake.tasks.applied)
        audit = len(world.fake.audit)
        run(world)
        assert world.sent
        assert len(world.fake.tasks.applied) == applied
        assert len(world.fake.audit) == audit
        assert {k: dict(v) for k, v in world.tasks.items()} == before
        assert world.fake.rows["task_comments"] == {}


class TestNoTitleInLogs:
    def test_no_title_outcome_criterion_or_note(self, world, caplog):
        caplog.set_level(logging.DEBUG)
        task = followed(world)
        run(world, at(20))
        [f] = followups(world)
        _ok(
            world.call(
                "assignee",
                "POST",
                f"/{task['id']}/checkin",
                json={"answer": "blocked", "note": "Zqx note"},
            )
        )
        run(world, at(21))
        for secret in (TITLE, OUTCOME, *CRITERIA, "Zqx note"):
            assert secret not in caplog.text, secret
        assert "task_agent_sent" in caplog.text and "task_checkin_answered" in caplog.text
        for message, _ in world.sent:
            assert TITLE not in message.subject
            assert message.body.startswith(agent_text.OPENING)
            assert message.body.endswith(agent_text.STOP)
        assert f["id"]


class TestOutOfTime:
    def test_stops_and_says_so(self, world, monkeypatch):
        followed(world)
        clock = iter([0.0, agent_jobs.TICK_SECONDS + 1.0])
        monkeypatch.setattr(agent_jobs.time, "monotonic", lambda: next(clock, 10_000.0))
        assert run(world) == {"sent": 0, "undelivered": 0, "out_of_time": True}
        assert world.sent == []


class TestStoreFailures:
    """One person's failed write never stops the run, and a day whose
    message went is not released by this run."""

    @pytest.fixture
    def two(self, world):
        followed(world)
        submitted = followed(world)
        _ok(world.call("assignee", "POST", f"/{submitted['id']}/submit", json=NOTE))
        world.messages.clear()
        return world

    def test_recording_the_send_is_tried_again(self, two, monkeypatch):
        real = agent_jobs.store.mark_agent_sent
        failed: list[str] = []

        def mark(send_id, *args):
            if not failed:
                failed.append(send_id)
                raise RuntimeError("timeout")
            real(send_id, *args)

        monkeypatch.setattr(agent_jobs.store, "mark_agent_sent", mark)
        assert run(two)["sent"] == 2
        assert all(s["sent_at"] for s in sends(two))
        two.sent.clear()
        run(two, at(20, 14))
        assert two.sent == []

    def test_recording_that_keeps_failing_is_logged_and_the_run_goes_on(
        self, two, monkeypatch, caplog
    ):
        real = agent_jobs.store.mark_agent_sent
        failed: list[str] = []

        def mark(send_id, *args):
            if not failed or failed[0] == send_id:
                failed.append(send_id)
                raise RuntimeError("timeout")
            real(send_id, *args)

        monkeypatch.setattr(agent_jobs.store, "mark_agent_sent", mark)
        assert run(two)["sent"] == 2
        assert sorted(to(two)) == sorted([email("assignee"), email("creator")])
        assert failed == [failed[0]] * 2
        assert len(sends(two)) == 2
        assert "task_agent_mark_failed" in caplog.text

    def test_a_failed_claim_skips_only_that_person(self, two, monkeypatch, caplog):
        real = agent_jobs.store.claim_agent_send

        def claim(person_id, *args):
            if person_id == ID["creator"]:
                raise RuntimeError("timeout")
            return real(person_id, *args)

        monkeypatch.setattr(agent_jobs.store, "claim_agent_send", claim)
        assert run(two)["sent"] == 1
        assert to(two) == [email("assignee")]
        assert "task_agent_claim_failed" in caplog.text


class TestTheJob:
    def test_the_celery_task_runs_the_tick(self, world):
        from app.tasks import task_jobs

        followed(world)
        assert task_jobs.agent_tick.run() == {"sent": 1, "undelivered": 0, "out_of_time": False}
        assert agent.MAX_CHECKINS == 10


# ---------------------------------------------------------------------------
# S4 — the agent's approvals and the week (FR-AGT-AUTO-01, -03; plan §14.6)
# ---------------------------------------------------------------------------

APPROVING = outcomes.Switches(followups=True, ai=True, approvals=True)


def done_task(world: TaskWorld, title: str, completed: datetime, **values) -> dict:
    """A task of Chitra's for Arun with an outcome, marked Done at `completed`."""
    return world.fake.tasks.add_task(
        **{
            "title": title,
            "created_by": ID["creator"],
            "assignee_id": ID["assignee"],
            "outcome": OUTCOME,
            "criteria": CRITERIA,
            "status": "done",
            "completed_at": completed.isoformat(),
            "updated_at": completed.isoformat(),
            **values,
        }
    )


def approved_by_agent(world: TaskWorld, task: dict) -> dict:
    """A reading the agent approved `task` on, not yet reported."""
    reading = world.fake.tasks.claim_verdict(
        task["id"], at(19, 10).isoformat(), None, at(19, 10).isoformat()
    )
    row = world.fake.rows["task_verdicts"][reading["id"]]
    row.update(
        status="done",
        results=[{"index": 0, "result": "met", "reason": "Yes."}],
        model="m",
        generated_at=at(19, 11).isoformat(),
        approved_at=at(19, 11).isoformat(),
    )
    return row


def body_to(world: TaskWorld, key: str) -> str:
    [(message, _)] = [s for s in world.sent if s[0].recipient_email == email(key)]
    return message.body


class TestApprovedToldOnce:
    @pytest.fixture(autouse=True)
    def _on(self, world):
        world.fake.tasks.agent_switches = APPROVING

    def test_the_requester_is_told_once(self, world):
        task = done_task(world, "Reconcile the bank feed", at(19, 11))
        reading = approved_by_agent(world, task)
        run(world)
        body = body_to(world, "creator")
        assert "Approved by the agent\n- Reconcile the bank feed — Arun Assignee" in body
        assert reading["told_send_id"] is not None
        world.sent.clear()
        run(world, at(21))
        assert world.sent == []

    def test_a_requester_whose_only_followed_task_was_approved(self, world):
        # The approved task is Done, so nothing of Chitra's is followed.
        task = done_task(world, "Reconcile the bank feed", at(19, 11))
        approved_by_agent(world, task)
        assert world.fake.tasks.followed_tasks() == []
        run(world)
        assert to(world) == [email("creator")]

    def test_with_the_approvals_off_nothing_is_said(self, world):
        approved_by_agent(world, done_task(world, "Reconcile the bank feed", at(19, 11)))
        world.fake.tasks.agent_switches = outcomes.Switches(followups=True, ai=True)
        run(world)
        assert world.sent == []

    def test_a_task_moved_to_the_trash_is_not_reported(self, world):
        task = done_task(world, "Reconcile the bank feed", at(19, 11))
        approved_by_agent(world, task)
        world.fake.rows["tasks"][task["id"]]["deleted_at"] = at(19, 12).isoformat()
        run(world)
        assert world.sent == []

    def test_an_approval_left_out_by_the_cap_is_told_later(self, world):
        for n in range(agent.MAX_DECISIONS):
            waiting = followed(world, title=f"Waiting {n}")
            _ok(world.call("assignee", "POST", f"/{waiting['id']}/submit", json=NOTE))
        reading = approved_by_agent(world, done_task(world, "Reconcile the bank feed", at(19, 11)))
        run(world)
        assert "- Reconcile the bank feed" not in body_to(world, "creator")
        assert reading["told_send_id"] is None

    def test_a_released_day_reports_it_again(self, world):
        reading = approved_by_agent(world, done_task(world, "Reconcile the bank feed", at(19, 11)))
        world.answer = notify.Sent(None)
        run(world)
        assert reading["told_send_id"] is None
        world.answer = notify.Sent("slack", "U-1")
        world.sent.clear()
        run(world, at(20, 13))
        assert "Approved by the agent" in body_to(world, "creator")


#: Monday 19 October 2026; last week is 12 to 18 October.
MON = at(19)


class TestWeek:
    @pytest.fixture(autouse=True)
    def _on(self, world):
        world.fake.tasks.agent_switches = APPROVING

    def _week(self, world: TaskWorld) -> str:
        body = body_to(world, "creator")
        return body.split("Last week\n")[1].split("\n\n")[0]

    def test_on_the_first_working_day_titles_only(self, world):
        done_task(world, "Reconcile the bank feed", at(14))
        done_task(world, "Before last week", at(9))
        waiting = followed(world, title="File the GST return")
        _ok(world.call("assignee", "POST", f"/{waiting['id']}/submit", json=NOTE))
        blocked = followed(world, title="Renew the domain")
        world.fake.tasks.claim_agent_send(
            ID["assignee"], "2026-10-15", [{"task_id": blocked["id"], "rule": "overdue"}], {}
        )
        [f] = [x for x in followups(world) if x["task_id"] == blocked["id"]]
        world.fake.rows["task_agent_sends"][f["send_id"]]["sent_at"] = at(15).isoformat()
        answer(world, f, "blocked", note="No registrar login", when=at(15, 13))
        run(world, MON)
        week = self._week(world)
        assert [line for line in week.splitlines() if not line.startswith("  ")] == [
            "Approved",
            "- Reconcile the bank feed",
            "Waiting for you",
            "- File the GST return",
            "Reported blocked",
            "- Renew the domain",
        ]

    def test_not_on_another_day(self, world):
        done_task(world, "Reconcile the bank feed", at(14))
        run(world, TUE)
        assert world.sent == []

    def test_a_monday_holiday_moves_it_to_tuesday(self, world):
        done_task(world, "Reconcile the bank feed", at(14))
        world.away("creator", date(2026, 10, 19), holiday=True)
        run(world, MON)
        assert world.sent == []
        run(world, TUE)
        assert "- Reconcile the bank feed" in self._week(world)

    def test_a_thursday_first_working_day_still_lists_last_monday(self, world):
        done_task(world, "Reconcile the bank feed", at(12, 9))
        for day in (19, 20, 21):
            world.away("creator", date(2026, 10, day))
        run(world, at(22, 16))
        assert "- Reconcile the bank feed" in self._week(world)

    def test_a_private_task_is_never_listed(self, world):
        done_task(world, "Reconcile the bank feed", at(14))
        done_task(world, "My own dentist", at(14), assignee_id=ID["creator"])
        run(world, MON)
        assert "My own dentist" not in body_to(world, "creator")

    def test_a_requester_below_level_5_gets_none(self, world):
        done_task(world, "Reconcile the bank feed", at(14))
        world.fake.profiles[ID["creator"]]["tasks_level"] = 4
        run(world, MON)
        assert world.sent == []

    def test_an_empty_week_adds_nothing(self, world):
        followed(world)
        run(world, MON)
        assert to(world) == [email("assignee")]
        assert "Last week" not in world.sent[0][0].body

    def test_a_requester_with_only_the_week_gets_it(self, world):
        done_task(world, "Reconcile the bank feed", at(14))
        run(world, MON)
        assert to(world) == [email("creator")]
        assert self._week(world) == (
            "Approved\n- Reconcile the bank feed\n"
            f"  {settings.FRONTEND_URL.rstrip('/')}/tasks?task="
            + next(t["id"] for t in world.tasks.values() if t["title"] == "Reconcile the bank feed")
        )

    def test_without_the_approvals_switch_there_is_no_week(self, world):
        done_task(world, "Reconcile the bank feed", at(14))
        world.fake.tasks.agent_switches = outcomes.Switches(followups=True, ai=True)
        run(world, MON)
        assert world.sent == []
