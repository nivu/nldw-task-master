"""Check-in routes — spec 012 S2, contracts §7.4; FR-AGT-FOL-11.

HTTP only: the route takes its `TaskActor` from the phase-1 guard
(`TasksDep`) and hands the rest to `app.domain.tasks.service`, which answers
only the reader's own open check-in. `{id}` is typed `UUID`; this router is
listed in `ROUTERS` before the `tasks.py` router.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter

from app.api.tasks.deps import TasksDep
from app.domain.tasks import service
from app.schemas.tasks import TaskCheckinIn

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("/{id}/checkin")
def checkin(actor: TasksDep, id: UUID, body: TaskCheckinIn) -> dict[str, Any]:
    """The person a check-in was sent to answers it."""
    return service.answer_checkin(actor, str(id), body.answer, body.note, body.due_on)
