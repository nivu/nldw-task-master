"""Claude on tasks, the jobs — spec 012 FR-AGT-AI-01, -02, -05, -06; plan §13.6.

Run on `worker-crm-ai` by `crm_ai.task_draft` and `crm_ai.task_verdict`
(`app/tasks/task_ai.py`), from ids only, and on the default worker by
`tasks.ai_sweep`. Each job works only on a row still `queued` and ends it
`done`, `skipped` or `failed`, with the sentence people see when there is
one. Before calling Claude each re-reads what it is about to send: a draft
only of a live task with no workspace that is not private, for someone still
active who may still set its outcome at level 5; a reading only
of the submission it was queued for, with its evidence note still there,
of a task with an outcome whose requester is still active at level 5
(FR-AGT-ROLL-02). Every log line carries ids and the status only.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from celery.exceptions import SoftTimeLimitExceeded

from app.domain.tasks import ai_rules, outcomes, rollout
from app.schemas.tasks import TaskDraftOutput, TaskVerdictOutput
from app.services.tasks import ai, ai_budget, store

logger = logging.getLogger("nldw-task-master")

#: `crm_ai.task_*`'s time limits (`app/tasks/task_ai.py`).
SOFT_SECONDS: Final = 150
HARD_SECONDS: Final = 180
#: A job starting this long after it was queued could be failed by the sweep
#: while Claude answers, so it ends late without calling (FR-AGT-AI-06).
LAST_START: Final = timedelta(minutes=ai_rules.QUEUED_MINUTES, seconds=-HARD_SECONDS)


def _now() -> datetime:
    """The clock; tests fix it."""
    return datetime.now(UTC)


def _same_time(a: Any, b: Any) -> bool:
    return (
        a is not None
        and b is not None
        and datetime.fromisoformat(str(a)) == datetime.fromisoformat(str(b))
    )


def _late(row: dict[str, Any]) -> bool:
    return _now() - datetime.fromisoformat(str(row["created_at"])) >= LAST_START


def _private(task: dict[str, Any]) -> bool:
    return task.get("workspace_id") is not None or task.get("created_by") == task.get("assignee_id")


def _end_draft(draft_id: str, status: str, **values: Any) -> dict[str, Any]:
    store.finish_draft(draft_id, {"status": status, "finished_at": _now().isoformat(), **values})
    logger.info(
        '{"event": "task_ai_draft_done", "draft_id": "%s", "status": "%s"}', draft_id, status
    )
    return {"draft_id": draft_id, "status": status}


def draft(draft_id: str) -> dict[str, Any]:
    """FR-AGT-AI-01 — one queued draft: an outcome and up to five criteria
    from the task's title and notes."""
    row = store.get_draft(draft_id)
    if row is None or row["status"] != "queued":
        return {"draft_id": draft_id, "status": row["status"] if row else None}
    task = store.get_task(row["task_id"])
    if task is None or task.get("deleted_at") or _private(task):
        return _end_draft(draft_id, "skipped", error_public=ai_rules.PRIVATE)
    asker = next(iter(store.get_profiles([row["requested_by"]])), None)
    if asker is None or not asker.get("is_active"):
        return _end_draft(draft_id, "skipped")
    why = outcomes.change_refusal(
        task, row["requested_by"], rollout.level_for(asker, store.default_level())
    )
    if why:
        return _end_draft(draft_id, "skipped", error_public=why[1])
    if _late(row):
        return _end_draft(draft_id, "failed", error_public=ai_rules.LATE)
    try:
        answer = ai.call(
            "task_draft", TaskDraftOutput, ai_rules.DRAFT_INSTRUCTION, ai_rules.draft_parts(task)
        )
    except ai_budget.Skipped as exc:
        return _end_draft(draft_id, "skipped", error_public=exc.sentence)
    except ai.Failed as exc:
        return _end_draft(draft_id, "failed", error_public=exc.sentence)
    except SoftTimeLimitExceeded:
        return _end_draft(draft_id, "failed", error_public=ai_rules.LATE)
    data: Any = answer.data
    try:
        outcome, criteria = outcomes.clean(data.outcome, data.criteria)
    except ValueError:
        outcome, criteria = None, []
    if outcome is None:
        return _end_draft(draft_id, "failed", error_public=ai_rules.FAILED)
    return _end_draft(draft_id, "done", outcome=outcome, criteria=criteria)


def _end_verdict(verdict_id: str, status: str, **values: Any) -> dict[str, Any]:
    store.finish_verdict(verdict_id, {"status": status, **values})
    logger.info(
        '{"event": "task_ai_verdict_done", "verdict_id": "%s", "status": "%s"}',
        verdict_id,
        status,
    )
    return {"verdict_id": verdict_id, "status": status}


def verdict(verdict_id: str) -> dict[str, Any]:
    """FR-AGT-AI-02 — one queued reading of a submission's evidence note
    against each check."""
    row = store.get_verdict_by_id(verdict_id)
    if row is None or row["status"] != "queued":
        return {"verdict_id": verdict_id, "status": row["status"] if row else None}
    task = store.get_task(row["task_id"])
    if (
        task is None
        or task.get("deleted_at")
        or not _same_time(task.get("submitted_at"), row["submitted_at"])
    ):
        return _end_verdict(verdict_id, "skipped")
    comment = store.get_comment(row["evidence_id"]) if row.get("evidence_id") else None
    if comment is None or comment.get("deleted_at") or comment["kind"] != "evidence":
        return _end_verdict(verdict_id, "skipped")
    if not task.get("outcome") or _private(task):
        return _end_verdict(verdict_id, "skipped", error_public=ai_rules.PRIVATE)
    requester = next(iter(store.get_profiles([task["created_by"]])), None)
    if (
        requester is None
        or not requester.get("is_active")
        or rollout.level_for(requester, store.default_level()) < outcomes.LEVEL
    ):
        return _end_verdict(verdict_id, "skipped")
    if _late(row):
        return _end_verdict(verdict_id, "failed", error_public=ai_rules.LATE)
    n = len(ai_rules.checks(task))
    try:
        answer = ai.call(
            "task_verdict",
            TaskVerdictOutput,
            ai_rules.VERDICT_INSTRUCTION,
            ai_rules.verdict_parts(task, comment["body"]),
            check=lambda o: ai_rules.verdict_results(o, n),
        )
    except ai_budget.Skipped as exc:
        return _end_verdict(verdict_id, "skipped", error_public=exc.sentence)
    except ai.Failed as exc:
        return _end_verdict(verdict_id, "failed", error_public=exc.sentence)
    except SoftTimeLimitExceeded:
        return _end_verdict(verdict_id, "failed", error_public=ai_rules.LATE)
    return _end_verdict(
        verdict_id,
        "done",
        results=ai_rules.verdict_results(answer.data, n),
        model=answer.model,
        generated_at=_now().isoformat(),
    )


def sweep(now: datetime | None = None) -> dict[str, int]:
    """FR-AGT-AI-06 — what is still queued after 30 minutes fails "Claude did
    not answer in time."; drafts go 24 hours after they were asked for."""
    now = now or _now()
    expired = store.expire_queued((now - timedelta(minutes=ai_rules.QUEUED_MINUTES)).isoformat())
    deleted = store.delete_drafts_before((now - timedelta(hours=ai_rules.KEEP_HOURS)).isoformat())
    out = {
        "expired_drafts": expired["drafts"],
        "expired_verdicts": expired["verdicts"],
        "deleted_drafts": deleted,
    }
    logger.info(
        '{"event": "task_ai_sweep_done", "expired_drafts": %d, "expired_verdicts": %d, '
        '"deleted_drafts": %d}',
        out["expired_drafts"],
        out["expired_verdicts"],
        out["deleted_drafts"],
    )
    return out
