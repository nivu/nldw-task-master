"""Draft routes — spec 012 S3, contracts §8.3, §8.4; FR-AGT-AI-01.

HTTP only: the route takes its `TaskActor` from the phase-1 guard
(`TasksDep`) and hands the rest to `app.domain.tasks.service`, which queues
the draft for `worker-crm-ai`; the API never calls Claude (FR-AGT-AI-03).
`{id}` and `{draft_id}` are typed `UUID`; this router is listed in
`ROUTERS` before the `tasks.py` router.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter

from app.api.tasks.deps import TasksDep
from app.domain.tasks import service

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("/{id}/draft-outcome", status_code=202)
def draft(actor: TasksDep, id: UUID) -> dict[str, Any]:
    """Claude drafts an outcome and criteria from the title and notes."""
    return service.request_draft(actor, str(id))


@router.get("/{id}/draft-outcome/{draft_id}")
def read(actor: TasksDep, id: UUID, draft_id: UUID) -> dict[str, Any]:
    """The caller's own draft: queued, done, failed or skipped."""
    return service.read_draft(actor, str(id), str(draft_id))
