"""The agent's records in the real database — spec 012 S2: FR-AGT-FOL-04,
-07, -10, FR-AGT-CHG-11, FR-AGT-ROLL-03, NFR-AGT-06; data-model §8;
migration 078.

What only Postgres can prove: `tasks.follow` exists, defaults to true and
`task_apply` writes it; the comment kind `checkin` and the audit channel
`slack` are accepted and other values still refused; one day's message per
person (`task_agent_claim` returns null the second time); releasing a day
takes its check-ins and clears what it reported; every check of
`task_followups`; an answer is claimed once, by its person, and undone only
while no comment holds it; the two tables and three functions are closed to
the browser; the setting is off. The store's own requests run here too
(`store.claim_agent_send`, `followups_for`, `open_followup`), so their
PostgREST syntax is proved.
"""

from __future__ import annotations

import json

import pytest
from supabase import create_client

from app.services import supabase as db
from app.services.tasks import store

pytestmark = pytest.mark.db

OUTCOME = "The site serves a valid certificate"
AT = "2026-10-20T06:30:00+00:00"
FUNCTIONS = (
    "task_agent_claim(uuid, date, jsonb, jsonb)",
    "task_followup_answer(uuid, uuid, text, text, date)",
    "task_followup_unanswer(uuid)",
)


def _j(stack, value) -> str:
    return f"{stack.q(json.dumps(value))}::jsonb"


def _apply_sql(stack, user: str, ops: list[dict], channel: str = "web") -> str:
    actor = {"user_id": user, "kind": "user", "channel": channel}
    return f"SELECT task_apply({_j(stack, actor)}, {_j(stack, ops)}) AS r"


def _apply(stack, user: str, ops: list[dict], channel: str = "web") -> list[dict]:
    return stack.sql(_apply_sql(stack, user, ops, channel))[0]["r"]


def _refused(stack, query: str, code: str) -> str:
    with pytest.raises(stack.SqlError) as raised:
        stack.sql(query)
    assert raised.value.code == code, raised.value.message
    return raised.value.message


def _task(stack, creator: str, assignee: str, **values) -> str:
    row = {"title": "Renew the cert", "assignee_id": assignee, "bucket": "later", **values}
    return _apply(stack, creator, [{"op": "insert", "table": "tasks", "values": row}])[0]["id"]


def _claim_sql(stack, person: str, day: str, followups: list, told: list | None = None) -> str:
    return (
        f"SELECT task_agent_claim({stack.q(person)}, {stack.q(day)}::date, "
        f"{_j(stack, followups)}, {_j(stack, {'followups': told or []})}) AS r"
    )


def _claim(stack, person: str, day: str, followups: list, told: list | None = None):
    return stack.sql(_claim_sql(stack, person, day, followups, told))[0]["r"]


def _row(stack, table: str, row_id: str) -> dict | None:
    rows = stack.sql(f"SELECT * FROM {table} WHERE id = {stack.q(row_id)}")
    return rows[0] if rows else None


def _answer_sql(stack, followup: str, person: str, answer: str, note=None, due=None) -> str:
    n = "NULL" if note is None else stack.q(note)
    d = "NULL" if due is None else f"{stack.q(due)}::date"
    return (
        f"SELECT task_followup_answer({stack.q(followup)}, {stack.q(person)}, "
        f"{stack.q(answer)}, {n}, {d}) AS r"
    )


@pytest.fixture
def people(make_profile) -> dict[str, str]:
    return {name: make_profile(keep=True) for name in ("creator", "assignee")}


@pytest.fixture
def asked(stack, people) -> str:
    return _task(stack, people["creator"], people["assignee"], outcome=OUTCOME)


@pytest.fixture
def local(stack, monkeypatch) -> None:
    monkeypatch.setattr(db, "supabase", create_client(stack.url, stack.service_key))


def _one_checkin(stack, people, task: str, day: str = "2026-10-20") -> tuple[str, str]:
    """(send id, followup id)."""
    claimed = _claim(stack, people["assignee"], day, [{"task_id": task, "rule": "due_soon"}])
    return claimed["send_id"], claimed["followups"][0]["id"]


class TestFollowColumn:
    """Data-model §8.1."""

    def test_on_by_default_and_written_by_task_apply(self, stack, people, asked):
        assert _row(stack, "tasks", asked)["follow"] is True
        op = {"op": "update", "table": "tasks", "id": asked, "values": {"follow": False}}
        assert _apply(stack, people["creator"], [op])[0]["row"]["follow"] is False

    def test_it_is_not_null(self, stack, people, asked):
        op = {"op": "update", "table": "tasks", "id": asked, "values": {"follow": None}}
        _refused(stack, _apply_sql(stack, people["creator"], [op]), "23502")

    def test_existing_rows_take_true(self, stack):
        row = stack.sql(
            "SELECT column_default, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'tasks' AND column_name = 'follow'"
        )[0]
        assert row == {"column_default": "true", "is_nullable": "NO"}


class TestCheckinKind:
    def test_a_checkin_comment(self, stack, people, asked):
        values = {
            "task_id": asked,
            "author_id": people["assignee"],
            "body": "On track.",
            "kind": "checkin",
        }
        op = {"op": "insert", "table": "task_comments", "values": values}
        assert _apply(stack, people["assignee"], [op])[0]["row"]["kind"] == "checkin"

    def test_another_kind_is_still_refused(self, stack, people, asked):
        values = {"task_id": asked, "author_id": people["assignee"], "body": "x", "kind": "nudge"}
        op = {"op": "insert", "table": "task_comments", "values": values}
        _refused(stack, _apply_sql(stack, people["assignee"], [op]), "23514")


class TestSlackChannel:
    """FR-AGT-CHG-11; plan S2-R6 (the fakes do not enforce the check)."""

    def test_slack_is_accepted(self, stack, people, asked):
        values = {
            "task_id": asked,
            "author_id": people["assignee"],
            "body": "On track.",
            "kind": "checkin",
        }
        op = {"op": "insert", "table": "task_comments", "values": values}
        comment = _apply(stack, people["assignee"], [op], channel="slack")[0]["id"]
        row = stack.sql(
            f"SELECT channel FROM audit_log WHERE target_id = {stack.q(comment)} ORDER BY id DESC LIMIT 1"
        )[0]
        assert row["channel"] == "slack"

    def test_sms_is_refused(self, stack, people, asked):
        op = {"op": "update", "table": "tasks", "id": asked, "values": {"priority": "high"}}
        _refused(stack, _apply_sql(stack, people["creator"], [op], channel="sms"), "23514")


class TestSends:
    """Data-model §8.3, §8.5 `task_agent_claim` (FR-AGT-FOL-04)."""

    def test_one_per_person_and_day(self, stack, people, asked):
        first = _claim(
            stack, people["assignee"], "2026-10-20", [{"task_id": asked, "rule": "overdue"}]
        )
        assert first["send_id"] and [f["task_id"] for f in first["followups"]] == [asked]
        again = _claim(
            stack, people["assignee"], "2026-10-20", [{"task_id": asked, "rule": "overdue"}]
        )
        assert again is None
        assert (
            stack.sql(f"SELECT count(*) AS n FROM task_followups WHERE task_id = {stack.q(asked)}")[
                0
            ]["n"]
            == 1
        )
        assert _claim(stack, people["assignee"], "2026-10-21", [])["followups"] == []

    def test_the_claim_records_the_day_and_the_rule(self, stack, people, asked):
        send, followup = _one_checkin(stack, people, asked)
        row = _row(stack, "task_followups", followup)
        assert (row["person_id"], str(row["asked_on"]), row["rule"], row["send_id"]) == (
            people["assignee"],
            "2026-10-20",
            "due_soon",
            send,
        )
        assert _row(stack, "task_agent_sends", send)["sent_at"] is None

    def test_told_is_set_once(self, stack, people, asked):
        _, followup = _one_checkin(stack, people, asked)
        told = _claim(stack, people["creator"], "2026-10-21", [], [followup])
        assert _row(stack, "task_followups", followup)["told_send_id"] == told["send_id"]
        later = _claim(stack, people["creator"], "2026-10-22", [], [followup])
        assert _row(stack, "task_followups", followup)["told_send_id"] == told["send_id"]
        assert later["send_id"] != told["send_id"]

    def test_release_cascades_and_nulls_told(self, stack, people, asked):
        send, followup = _one_checkin(stack, people, asked)
        other = _task(stack, people["creator"], people["assignee"], outcome=OUTCOME)
        _, reported = _one_checkin(stack, people, other, "2026-10-19")
        told = _claim(stack, people["creator"], "2026-10-20", [], [reported])
        stack.sql(f"DELETE FROM task_agent_sends WHERE id = {stack.q(send)}")
        assert _row(stack, "task_followups", followup) is None
        stack.sql(f"DELETE FROM task_agent_sends WHERE id = {stack.q(told['send_id'])}")
        assert _row(stack, "task_followups", reported)["told_send_id"] is None

    @pytest.mark.parametrize(
        ("values", "constraint"),
        [
            ("sent_at = now()", "task_agent_sends_sent"),
            ("channel = 'slack'", "task_agent_sends_sent"),
            ("sent_at = now(), channel = 'sms'", "task_agent_sends_channel_check"),
            ("sent_at = now(), channel = 'email', slack_user_id = 'U1'", "task_agent_sends_slack"),
            (
                "sent_at = now(), channel = 'slack', slack_user_id = repeat('U', 33)",
                "slack_user_id",
            ),
        ],
    )
    def test_the_checks(self, stack, people, asked, values, constraint):
        send, _ = _one_checkin(stack, people, asked)
        message = _refused(
            stack, f"UPDATE task_agent_sends SET {values} WHERE id = {stack.q(send)}", "23514"
        )
        assert constraint in message

    def test_the_store_claims_marks_and_releases(self, stack, people, asked, local):
        claimed = store.claim_agent_send(
            people["assignee"],
            "2026-10-20",
            [{"task_id": asked, "rule": "untouched"}],
            {"followups": []},
        )
        assert (
            store.claim_agent_send(people["assignee"], "2026-10-20", [], {"followups": []}) is None
        )
        [f] = store.followups_for([asked])
        assert (f["id"], f["sent"]) == (claimed["followups"][0]["id"], False)
        assert store.open_followup(asked, people["assignee"]) is None
        store.mark_agent_sent(claimed["send_id"], AT, "slack", "U-1")
        assert store.get_followup(f["id"])["sent"] is True
        assert store.open_followup(asked, people["assignee"])["id"] == f["id"]
        assert store.get_agent_send(claimed["send_id"])["slack_user_id"] == "U-1"
        store.release_agent_send(claimed["send_id"])
        assert store.followups_for([asked]) == []

    def test_the_store_releases_stale_claims_only(self, stack, people, asked, local):
        stale = _claim(stack, people["assignee"], "2026-10-18", [])["send_id"]
        stack.sql(
            "UPDATE task_agent_sends SET claimed_at = now() - interval '1 hour' "
            f"WHERE id = {stack.q(stale)}"
        )
        fresh = _claim(stack, people["assignee"], "2026-10-19", [])["send_id"]
        sent = _claim(stack, people["assignee"], "2026-10-20", [])["send_id"]
        stack.sql(
            "UPDATE task_agent_sends SET claimed_at = now() - interval '1 hour', sent_at = now(), "
            f"channel = 'email' WHERE id = {stack.q(sent)}"
        )
        cutoff = stack.sql("SELECT (now() - interval '30 minutes')::text AS t")[0]["t"]
        assert store.release_stale_agent_sends(cutoff) >= 1
        assert _row(stack, "task_agent_sends", stale) is None
        assert _row(stack, "task_agent_sends", fresh) is not None
        assert _row(stack, "task_agent_sends", sent) is not None


class TestFollowups:
    """Data-model §8.4 — every check."""

    @pytest.mark.parametrize(
        ("values", "constraint"),
        [
            ("rule = 'late'", "task_followups_rule_check"),
            ("answer = 'maybe', answered_at = now()", "task_followups_answer_check"),
            ("answer = 'on_track'", "task_followups_answered"),
            ("answered_at = now()", "task_followups_answered"),
            ("answer = 'blocked', answered_at = now()", "task_followups_blocked_note"),
            ("answer = 'more_time', answered_at = now()", "task_followups_more_time"),
            ("answer_due_on = '2026-11-01'", "task_followups_more_time"),
            ("answer_note = '   '", "task_followups_answer_note_check"),
            ("answer_note = repeat('x', 501)", "task_followups_answer_note_check"),
        ],
    )
    def test_the_checks(self, stack, people, asked, values, constraint):
        _, followup = _one_checkin(stack, people, asked)
        message = _refused(
            stack, f"UPDATE task_followups SET {values} WHERE id = {stack.q(followup)}", "23514"
        )
        assert constraint in message

    def test_once_per_task_and_message(self, stack, people, asked):
        send, _ = _one_checkin(stack, people, asked)
        message = _refused(
            stack,
            "INSERT INTO task_followups (task_id, person_id, send_id, rule, asked_on) VALUES "
            f"({stack.q(asked)}, {stack.q(people['assignee'])}, {stack.q(send)}, 'overdue', '2026-10-20')",
            "23505",
        )
        assert "task_followups_once" in message

    def test_a_bad_rule_in_a_claim_takes_the_day_with_it(self, stack, people, asked):
        _refused(
            stack,
            _claim_sql(
                stack, people["assignee"], "2026-10-20", [{"task_id": asked, "rule": "late"}]
            ),
            "23514",
        )
        rows = stack.sql(
            f"SELECT id FROM task_agent_sends WHERE person_id = {stack.q(people['assignee'])}"
        )
        assert rows == []

    def test_a_deleted_task_takes_its_checkins(self, stack, people, asked):
        _, followup = _one_checkin(stack, people, asked)
        actor = {"kind": "system", "user_id": None, "channel": None, "workspace_id": None}
        stack.sql(
            f"SELECT set_config('crm.actor', {_j(stack, actor)}::text, true); "
            f"DELETE FROM tasks WHERE id = {stack.q(asked)}"
        )
        assert _row(stack, "task_followups", followup) is None


class TestAnswer:
    """Data-model §8.5 — `task_followup_answer`, `task_followup_unanswer`."""

    def test_once(self, stack, people, asked):
        _, followup = _one_checkin(stack, people, asked)
        assert (
            stack.sql(_answer_sql(stack, followup, people["assignee"], "on_track"))[0]["r"] is True
        )
        assert (
            stack.sql(_answer_sql(stack, followup, people["assignee"], "on_track"))[0]["r"] is False
        )
        row = _row(stack, "task_followups", followup)
        assert (row["answer"], row["answered_at"] is not None) == ("on_track", True)

    def test_the_wrong_person(self, stack, people, asked):
        _, followup = _one_checkin(stack, people, asked)
        assert (
            stack.sql(_answer_sql(stack, followup, people["creator"], "on_track"))[0]["r"] is False
        )
        assert _row(stack, "task_followups", followup)["answer"] is None

    def test_a_note_is_trimmed_and_a_date_kept(self, stack, people, asked):
        _, followup = _one_checkin(stack, people, asked)
        stack.sql(
            _answer_sql(stack, followup, people["assignee"], "more_time", "  Vendor ", "2026-11-01")
        )
        row = _row(stack, "task_followups", followup)
        assert (row["answer_note"], str(row["answer_due_on"])) == ("Vendor", "2026-11-01")

    def test_blocked_without_a_note_is_refused(self, stack, people, asked):
        _, followup = _one_checkin(stack, people, asked)
        _refused(stack, _answer_sql(stack, followup, people["assignee"], "blocked", "  "), "23514")

    def test_unanswer_only_without_a_comment(self, stack, people, asked):
        _, followup = _one_checkin(stack, people, asked)
        stack.sql(_answer_sql(stack, followup, people["assignee"], "on_track"))
        stack.sql(f"SELECT task_followup_unanswer({stack.q(followup)})")
        assert _row(stack, "task_followups", followup)["answer"] is None
        stack.sql(_answer_sql(stack, followup, people["assignee"], "on_track"))
        values = {
            "task_id": asked,
            "author_id": people["assignee"],
            "body": "On track.",
            "kind": "checkin",
        }
        comment = _apply(
            stack,
            people["assignee"],
            [{"op": "insert", "table": "task_comments", "values": values}],
        )[0]["id"]
        stack.sql(
            f"UPDATE task_followups SET comment_id = {stack.q(comment)} WHERE id = {stack.q(followup)}"
        )
        stack.sql(f"SELECT task_followup_unanswer({stack.q(followup)})")
        assert _row(stack, "task_followups", followup)["answer"] == "on_track"

    def test_the_store_answers_through_the_functions(self, stack, people, asked, local):
        _, followup = _one_checkin(stack, people, asked)
        assert (
            store.answer_followup(followup, people["assignee"], "blocked", "No DNS", None) is True
        )
        assert store.answer_followup(followup, people["assignee"], "on_track", None, None) is False
        store.unanswer_followup(followup)
        assert _row(stack, "task_followups", followup)["answer"] is None


class TestLockdown:
    """NFR-AGT-06."""

    @pytest.mark.parametrize("table", ["task_agent_sends", "task_followups"])
    def test_rls_on_and_no_browser_privilege(self, stack, table):
        row = stack.sql(
            f"SELECT relrowsecurity FROM pg_class WHERE oid = 'public.{table}'::regclass"
        )[0]
        assert row["relrowsecurity"] is True
        for role in ("anon", "authenticated"):
            privileges = " OR ".join(
                f"has_table_privilege({stack.q(role)}, 'public.{table}', '{p}')"
                for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
            )
            assert stack.sql(f"SELECT {privileges} AS any")[0]["any"] is False, (role, table)

    @pytest.mark.parametrize("function", FUNCTIONS)
    def test_functions_for_the_service_role_only(self, stack, function):
        row = stack.sql(
            f"SELECT has_function_privilege('anon', 'public.{function}', 'EXECUTE') AS anon, "
            f"has_function_privilege('authenticated', 'public.{function}', 'EXECUTE') AS authed, "
            f"has_function_privilege('service_role', 'public.{function}', 'EXECUTE') AS service"
        )[0]
        assert row == {"anon": False, "authed": False, "service": True}


class TestSetting:
    """FR-AGT-ROLL-03."""

    def test_off(self, stack):
        row = stack.sql("SELECT value FROM app_settings WHERE key = 'tasks_agent_followups'")[0]
        assert row["value"] is False
