"""Claude on tasks in the real database — spec 012 S3: FR-AGT-AI-01, -02, -04,
FR-AGT-ROLL-03, NFR-AGT-06; data-model §9; migration 079.

What only Postgres can prove: every check of `task_ai_usage`, `task_drafts`
and `task_verdicts`; `task_ai_spend` sums by month and by job, and a quiet
month is zero; one queued draft per task and requester
(`task_drafts_one_queued`), and one reading per submission
(`task_verdicts_once`); the three tables and the function are closed to the
browser; the two settings' values. The store's own requests run here too
(`create_draft`, `claim_verdict`, `get_verdict`, `expire_queued`, …), so
their PostgREST syntax is proved.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal

import pytest
from supabase import create_client

from app.services import supabase as db
from app.services.tasks import store

pytestmark = pytest.mark.db

OUTCOME = "The site serves a valid certificate"
SUBMITTED = "2026-10-20T06:30:00+00:00"
TABLES = ("task_ai_usage", "task_drafts", "task_verdicts")
#: A month no other test writes in, so its spend is this file's alone.
MONTH = "2031-03"


def _j(stack, value) -> str:
    return f"{stack.q(json.dumps(value))}::jsonb"


def _apply(stack, user: str, ops: list[dict]) -> list[dict]:
    actor = {"user_id": user, "kind": "user", "channel": "web"}
    return stack.sql(f"SELECT task_apply({_j(stack, actor)}, {_j(stack, ops)}) AS r")[0]["r"]


def _refused(stack, query: str, code: str) -> str:
    with pytest.raises(stack.SqlError) as raised:
        stack.sql(query)
    assert raised.value.code == code, raised.value.message
    return raised.value.message


def _row(stack, table: str, row_id: str) -> dict | None:
    rows = stack.sql(f"SELECT * FROM {table} WHERE id = {stack.q(row_id)}")
    return rows[0] if rows else None


def _usage_sql(stack, **values) -> str:
    row = {
        "job": "task_draft",
        "model": "claude-sonnet-5-5",
        "input_tokens": 1000,
        "output_tokens": 200,
        "cost_usd": "0.006",
        "outcome": "ok",
        **values,
    }
    cols = ", ".join(row)
    vals = ", ".join(stack.q(str(v)) for v in row.values())
    return f"INSERT INTO task_ai_usage ({cols}) VALUES ({vals}) RETURNING id"


def _draft(stack, task: str, person: str) -> str:
    return stack.sql(
        f"INSERT INTO task_drafts (task_id, requested_by) "
        f"VALUES ({stack.q(task)}, {stack.q(person)}) RETURNING id"
    )[0]["id"]


def _verdict(stack, task: str, submitted: str = SUBMITTED) -> str:
    return stack.sql(
        "INSERT INTO task_verdicts (task_id, submitted_at, task_updated_at) "
        f"VALUES ({stack.q(task)}, {stack.q(submitted)}, now()) RETURNING id"
    )[0]["id"]


@pytest.fixture
def people(make_profile) -> dict[str, str]:
    return {name: make_profile(keep=True) for name in ("creator", "assignee")}


@pytest.fixture
def asked(stack, people) -> str:
    row = {
        "title": "Renew the cert",
        "assignee_id": people["assignee"],
        "bucket": "later",
        "outcome": OUTCOME,
    }
    op = {"op": "insert", "table": "tasks", "values": row}
    return _apply(stack, people["creator"], [op])[0]["id"]


@pytest.fixture
def local(stack, monkeypatch) -> None:
    monkeypatch.setattr(db, "supabase", create_client(stack.url, stack.service_key))


@pytest.fixture
def month(stack):
    """Usage rows of `MONTH`, removed afterwards."""
    yield
    stack.sql(f"DELETE FROM task_ai_usage WHERE at >= '{MONTH}-01'::timestamptz")


class TestUsageChecks:
    """Data-model §9.1."""

    def test_a_row(self, stack):
        row = _row(stack, "task_ai_usage", stack.sql(_usage_sql(stack))[0]["id"])
        assert (row["job"], row["outcome"]) == ("task_draft", "ok")
        assert Decimal(str(row["cost_usd"])) == Decimal("0.006")
        assert row["at"] is not None

    @pytest.mark.parametrize("job", ["task_draft", "task_verdict", "task_goal"])
    def test_the_jobs(self, stack, job):
        assert stack.sql(_usage_sql(stack, job=job))

    @pytest.mark.parametrize(
        ("values", "constraint"),
        [
            ({"job": "summaries"}, "task_ai_usage_job_check"),
            ({"model": "m" * 101}, "task_ai_usage_model_check"),
            ({"input_tokens": -1}, "task_ai_usage_input_tokens_check"),
            ({"output_tokens": -1}, "task_ai_usage_output_tokens_check"),
            ({"cost_usd": "-0.000001"}, "task_ai_usage_cost_usd_check"),
            ({"outcome": "skipped"}, "task_ai_usage_outcome_check"),
        ],
    )
    def test_the_checks(self, stack, values, constraint):
        assert constraint in _refused(stack, _usage_sql(stack, **values), "23514")

    def test_no_task_person_or_text_column(self, stack):
        cols = {
            r["column_name"]
            for r in stack.sql(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'task_ai_usage'"
            )
        }
        assert cols == {
            "id",
            "job",
            "model",
            "input_tokens",
            "output_tokens",
            "cost_usd",
            "outcome",
            "at",
        }


class TestSpend:
    """Data-model §9.2."""

    def test_sums_by_month_and_job(self, stack, month):
        stack.sql(_usage_sql(stack, cost_usd="1.25", at=f"{MONTH}-05T10:00:00+05:30"))
        stack.sql(_usage_sql(stack, cost_usd="0.75", at=f"{MONTH}-20T10:00:00+05:30"))
        stack.sql(_usage_sql(stack, job="task_verdict", cost_usd="2", at=f"{MONTH}-21T10:00:00Z"))
        stack.sql(_usage_sql(stack, cost_usd="9", at="2031-02-27T10:00:00Z"))
        spend = stack.sql(f"SELECT task_ai_spend('{MONTH}-01T00:00:00+05:30') AS r")[0]["r"]
        assert spend == {
            "total_usd": "4.000000",
            "by_job": {"task_draft": "2.000000", "task_verdict": "2.000000"},
        }

    def test_a_quiet_month_is_zero(self, stack):
        assert stack.sql("SELECT task_ai_spend('2099-01-01T00:00:00Z') AS r")[0]["r"] == {
            "total_usd": "0",
            "by_job": {},
        }

    def test_the_store_records_and_reads_it(self, stack, local, month):
        store.insert_task_ai_usage(
            {
                "job": "task_verdict",
                "model": "claude-sonnet-5-5",
                "input_tokens": 10,
                "output_tokens": 2,
                "cost_usd": "0.5",
                "outcome": "invalid_output",
                "at": f"{MONTH}-10T00:00:00+00:00",
            }
        )
        spend = store.task_ai_spend(datetime.fromisoformat(f"{MONTH}-01T00:00:00+00:00"))
        assert spend == {"total_usd": "0.500000", "by_job": {"task_verdict": "0.500000"}}


class TestDraftChecks:
    """Data-model §9.3."""

    @pytest.mark.parametrize(
        ("values", "constraint"),
        [
            ("status = 'running', finished_at = now()", "task_drafts_status_check"),
            ("outcome = '   '", "task_drafts_outcome_check"),
            ("outcome = repeat('x', 501)", "task_drafts_outcome_check"),
            ("criteria = ARRAY['a','b','c','d','e','f']", "task_drafts_criteria_check"),
            ("criteria = ARRAY[repeat('x', 201)]", "task_drafts_criteria_check"),
            ("error_public = repeat('x', 501)", "task_drafts_error_public_check"),
            ("finished_at = now()", "task_drafts_finished"),
            ("status = 'failed'", "task_drafts_finished"),
            ("status = 'done', finished_at = now()", "task_drafts_done"),
        ],
    )
    def test_the_checks(self, stack, people, asked, values, constraint):
        draft = _draft(stack, asked, people["creator"])
        message = _refused(
            stack, f"UPDATE task_drafts SET {values} WHERE id = {stack.q(draft)}", "23514"
        )
        assert constraint in message

    def test_one_queued_per_task_and_requester(self, stack, people, asked):
        first = _draft(stack, asked, people["creator"])
        message = _refused(
            stack,
            f"INSERT INTO task_drafts (task_id, requested_by) "
            f"VALUES ({stack.q(asked)}, {stack.q(people['creator'])})",
            "23505",
        )
        assert "task_drafts_one_queued" in message
        assert _draft(stack, asked, people["assignee"])
        stack.sql(
            "UPDATE task_drafts SET status = 'failed', finished_at = now() "
            f"WHERE id = {stack.q(first)}"
        )
        assert _draft(stack, asked, people["creator"]) != first

    def test_the_store(self, stack, people, asked, local):
        draft, new = store.create_draft(asked, people["creator"])
        assert (new, draft["status"]) == (True, "queued")
        again, new = store.create_draft(asked, people["creator"])
        assert (again["id"], new) == (draft["id"], False)
        store.finish_draft(
            draft["id"],
            {
                "status": "done",
                "outcome": "Renewed",
                "criteria": ["No warning"],
                "finished_at": SUBMITTED,
            },
        )
        store.finish_draft(draft["id"], {"status": "failed", "finished_at": SUBMITTED})
        got = store.get_draft(draft["id"])
        assert (got["status"], got["outcome"], got["criteria"]) == (
            "done",
            "Renewed",
            ["No warning"],
        )
        assert store.create_draft(asked, people["creator"])[1] is True

    def test_the_store_expires_and_deletes(self, stack, people, asked, local):
        old = _draft(stack, asked, people["creator"])
        stack.sql(
            "UPDATE task_drafts SET created_at = now() - interval '2 days' "
            f"WHERE id = {stack.q(old)}"
        )
        fresh = _draft(stack, asked, people["assignee"])
        cutoff = stack.sql("SELECT (now() - interval '30 minutes')::text AS t")[0]["t"]
        assert store.expire_queued(cutoff)["drafts"] >= 1
        row = _row(stack, "task_drafts", old)
        assert (row["status"], row["error_public"]) == ("failed", "Claude did not answer in time.")
        assert row["finished_at"] is not None
        assert _row(stack, "task_drafts", fresh)["status"] == "queued"
        day = stack.sql("SELECT (now() - interval '24 hours')::text AS t")[0]["t"]
        assert store.delete_drafts_before(day) >= 1
        assert _row(stack, "task_drafts", old) is None
        assert _row(stack, "task_drafts", fresh) is not None

    def test_a_deleted_task_takes_its_drafts(self, stack, people, asked):
        draft = _draft(stack, asked, people["creator"])
        actor = {"kind": "system", "user_id": None, "channel": None, "workspace_id": None}
        stack.sql(
            f"SELECT set_config('crm.actor', {_j(stack, actor)}::text, true); "
            f"DELETE FROM tasks WHERE id = {stack.q(asked)}"
        )
        assert _row(stack, "task_drafts", draft) is None


class TestVerdictChecks:
    """Data-model §9.4."""

    def test_one_per_submission(self, stack, asked):
        _verdict(stack, asked)
        message = _refused(
            stack,
            "INSERT INTO task_verdicts (task_id, submitted_at, task_updated_at) "
            f"VALUES ({stack.q(asked)}, {stack.q(SUBMITTED)}, now())",
            "23505",
        )
        assert "task_verdicts_once" in message
        assert _verdict(stack, asked, "2026-10-21T06:30:00+00:00")

    @pytest.mark.parametrize(
        ("values", "constraint"),
        [
            ("status = 'running'", "task_verdicts_status_check"),
            ("results = '{}'::jsonb", "task_verdicts_results_check"),
            ("results = '[]'::jsonb", "task_verdicts_results_check"),
            (
                "results = '[1,2,3,4,5,6]'::jsonb, status = 'done', model = 'm', "
                "generated_at = now()",
                "task_verdicts_results_check",
            ),
            ("model = repeat('m', 101)", "task_verdicts_model_check"),
            ("error_public = repeat('x', 501)", "task_verdicts_error_public_check"),
            ("status = 'done'", "task_verdicts_done"),
            ("status = 'done', results = '[{}]'::jsonb, model = 'm'", "task_verdicts_done"),
            (
                "results = '[{}]'::jsonb, model = 'm', generated_at = now()",
                "task_verdicts_done",
            ),
        ],
    )
    def test_the_checks(self, stack, asked, values, constraint):
        verdict = _verdict(stack, asked)
        message = _refused(
            stack, f"UPDATE task_verdicts SET {values} WHERE id = {stack.q(verdict)}", "23514"
        )
        assert constraint in message

    def test_the_store(self, stack, people, asked, local):
        comment = _apply(
            stack,
            people["assignee"],
            [
                {
                    "op": "insert",
                    "table": "task_comments",
                    "values": {
                        "task_id": asked,
                        "author_id": people["assignee"],
                        "body": "Renewed.",
                        "kind": "evidence",
                    },
                }
            ],
        )[0]["id"]
        claimed = store.claim_verdict(asked, SUBMITTED, comment, SUBMITTED)
        assert (claimed["status"], claimed["evidence_id"]) == ("queued", comment)
        assert store.claim_verdict(asked, SUBMITTED, comment, SUBMITTED) is None
        assert store.get_verdict(asked, SUBMITTED)["id"] == claimed["id"]
        assert store.get_verdict(asked, "2026-10-21T06:30:00+00:00") is None
        results = [{"index": 0, "result": "met", "reason": "Yes."}]
        store.finish_verdict(
            claimed["id"],
            {"status": "done", "results": results, "model": "m", "generated_at": SUBMITTED},
        )
        store.finish_verdict(claimed["id"], {"status": "failed", "error_public": "x"})
        got = store.get_verdict_by_id(claimed["id"])
        assert (got["status"], got["results"]) == ("done", results)

    def test_the_store_expires_a_queued_reading(self, stack, asked, local):
        verdict = _verdict(stack, asked)
        stack.sql(
            "UPDATE task_verdicts SET created_at = now() - interval '1 hour' "
            f"WHERE id = {stack.q(verdict)}"
        )
        cutoff = stack.sql("SELECT (now() - interval '30 minutes')::text AS t")[0]["t"]
        assert store.expire_queued(cutoff)["verdicts"] >= 1
        row = _row(stack, "task_verdicts", verdict)
        assert (row["status"], row["error_public"]) == ("failed", "Claude did not answer in time.")


class TestLockdown:
    """NFR-AGT-06."""

    @pytest.mark.parametrize("table", TABLES)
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

    def test_the_spend_for_the_service_role_only(self, stack):
        function = "task_ai_spend(timestamptz)"
        row = stack.sql(
            f"SELECT has_function_privilege('anon', 'public.{function}', 'EXECUTE') AS anon, "
            f"has_function_privilege('authenticated', 'public.{function}', 'EXECUTE') AS authed, "
            f"has_function_privilege('service_role', 'public.{function}', 'EXECUTE') AS service"
        )[0]
        assert row == {"anon": False, "authed": False, "service": True}


class TestSettings:
    """FR-AGT-ROLL-03, FR-AGT-AI-04."""

    def test_off_with_a_budget_of_25(self, stack):
        rows = {
            r["key"]: r["value"]
            for r in stack.sql(
                "SELECT key, value FROM app_settings WHERE key IN ('tasks_ai', 'tasks_ai_budget_usd')"
            )
        }
        assert rows == {"tasks_ai": False, "tasks_ai_budget_usd": "25.00"}
