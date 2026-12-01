"""Goal routes — spec 012 S4, contracts §9.5; FR-AGT-AUTO-02.

HTTP only: each route takes its `TaskActor` from the phase-1 guard
(`TasksDep`) and hands the rest to `app.services.tasks.goals`, which queues
the goal for `worker-crm-ai`; the API never calls Claude (FR-AGT-AI-03).
`{goal_id}` is typed `UUID`; this router is listed in `ROUTERS` before the
`tasks.py` router.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter

from app.api.tasks.deps import TasksDep
from app.schemas.tasks import TaskGoalConfirmIn, TaskGoalDropIn, TaskGoalIn
from app.services.tasks import goals

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("/goals", status_code=202)
def create(actor: TasksDep, body: TaskGoalIn) -> dict[str, Any]:
    """Claude proposes tasks from a goal; nothing is created yet."""
    return goals.create(actor, body.goal)


@router.get("/goals/{goal_id}")
def read(actor: TasksDep, goal_id: UUID) -> dict[str, Any]:
    """The caller's own goal and its proposals."""
    return goals.read(actor, str(goal_id))


@router.post("/goals/{goal_id}/confirm")
def confirm(actor: TasksDep, goal_id: UUID, body: TaskGoalConfirmIn) -> dict[str, Any]:
    """Creates one proposal, as proposed or as edited, as a task with its outcome."""
    return goals.confirm(actor, str(goal_id), body.index, body.draft)


@router.post("/goals/{goal_id}/drop")
def drop(actor: TasksDep, goal_id: UUID, body: TaskGoalDropIn) -> dict[str, bool]:
    """Drops one proposal; nothing is saved."""
    return goals.drop(actor, str(goal_id), body.index)
