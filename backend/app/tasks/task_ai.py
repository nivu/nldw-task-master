"""Spec 012 S3 — Claude on tasks, FR-AGT-AI-01 to -03, D14; plan §13.7.

Named `crm_ai.task_*`, so the `crm_ai.*` route (`app/worker.py`) sends them
to the `crm-ai` queue on `worker-crm-ai`, the one process with the key.
Ids only, never text; no result kept (`ignore_result=True`).

| Task | Beat | Notes |
|---|---|---|
| `crm_ai.task_draft` | enqueued by `POST /tasks/{id}/draft-outcome` | one draft (FR-AGT-AI-01) |
| `crm_ai.task_verdict` | enqueued by a submission | one reading (FR-AGT-AI-02) |
| `crm_ai.task_goal` | enqueued by `POST /tasks/goals` | one goal's proposals (FR-AGT-AUTO-02) |
"""

from __future__ import annotations

from app.services.tasks import ai_jobs
from app.worker import celery_app


@celery_app.task(
    name="crm_ai.task_draft",
    ignore_result=True,
    soft_time_limit=ai_jobs.SOFT_SECONDS,
    time_limit=ai_jobs.HARD_SECONDS,
)
def task_draft(draft_id: str) -> dict:
    """FR-AGT-AI-01 — one queued draft, from its id."""
    return ai_jobs.draft(draft_id)


@celery_app.task(
    name="crm_ai.task_verdict",
    ignore_result=True,
    soft_time_limit=ai_jobs.SOFT_SECONDS,
    time_limit=ai_jobs.HARD_SECONDS,
)
def task_verdict(verdict_id: str) -> dict:
    """FR-AGT-AI-02 — one queued reading of a submission, from its id."""
    return ai_jobs.verdict(verdict_id)


@celery_app.task(
    name="crm_ai.task_goal",
    ignore_result=True,
    soft_time_limit=ai_jobs.SOFT_SECONDS,
    time_limit=ai_jobs.HARD_SECONDS,
)
def task_goal(goal_id: str) -> dict:
    """FR-AGT-AUTO-02 — one queued goal's proposals, from its id."""
    return ai_jobs.goal(goal_id)
