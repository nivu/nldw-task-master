"""Sign-off routes — spec 012 S1, contracts §3; FR-AGT-REV-02, -03, -05, -08.

HTTP only: each route takes its `TaskActor` from the phase-1 guard
(`TasksDep`) and hands the rest to `app.domain.tasks.service`. Level 1, not
5: the level decides who may ask for an outcome, never who may answer one
(FR-AGT-REV-08). Setting an outcome and approving use `PATCH /tasks/{id}`
and `POST /tasks/{id}/complete`. `{id}` is typed `UUID`; this router is
listed in `ROUTERS` before the `tasks.py` router.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter

from app.api.tasks.deps import TasksDep
from app.domain.tasks import service
from app.schemas.tasks import TaskNoteIn

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("/{id}/submit")
def submit(actor: TasksDep, id: UUID, body: TaskNoteIn) -> dict[str, Any]:
    """The assignee submits a task with an outcome for sign-off."""
    return service.submit_task(actor, str(id), body.note)


@router.post("/{id}/send-back")
def send_back(actor: TasksDep, id: UUID, body: TaskNoteIn) -> dict[str, Any]:
    """The requester sends a submitted task back with a note."""
    return service.send_back(actor, str(id), body.note)
