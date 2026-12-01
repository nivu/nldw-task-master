"""Goals — spec 012 FR-AGT-AUTO-02, D4; contracts §9.5; plan §14.7.

The request side: a requester at level 5 types a goal, Claude proposes up to
eight tasks on `worker-crm-ai` (`crm_ai.task_goal`, `ai_jobs.goal`), and the
requester confirms, edits or drops each proposal. Nothing is created until a
proposal is confirmed, and then as a task the requester created, with its
outcome. As voice notes do, a proposal is marked handled before the task is
created (`task_goal_mark`) and unmarked if that is refused; the goal closes,
its text and proposals cleared, only once every proposal is handled
(`task_goal_finish`). Only the goal's author reads it: anyone else gets 404.
The API never calls Claude (FR-AGT-AI-03).
"""

from __future__ import annotations

from typing import Any

from app.domain.tasks import ai_rules, outcomes, rollout
from app.domain.tasks.errors import TaskRefused
from app.domain.tasks.service import TaskActor
from app.schemas.tasks import TaskCreate, TaskGoalDraftIn, TaskPatch
from app.services.tasks import ai_budget, store


def create(actor: TaskActor, goal: str) -> dict[str, Any]:
    """Contracts §9.5 `POST /tasks/goals` — queues Claude's proposals."""
    level = rollout.level_for(actor.user.profile, store.default_level())
    why = outcomes.plan_refusal(level, store.switches())
    if why:
        raise TaskRefused(*why)
    try:
        ai_budget.gate()
    except ai_budget.Skipped as exc:
        raise TaskRefused(422, exc.sentence) from None
    row = store.create_goal(actor.user.id, goal)
    if row is None:
        raise TaskRefused(422, ai_rules.GOAL_BUSY)
    from app.services.dispatch import fire_and_forget
    from app.tasks import task_ai

    fire_and_forget(task_ai.task_goal, row["id"], label="tasks:goal")
    return {"goal_id": row["id"], "status": "queued"}


def _own(actor: TaskActor, goal_id: str) -> dict[str, Any]:
    row = store.get_goal(goal_id)
    if row is None or row["user_id"] != actor.user.id:
        raise TaskRefused(404, ai_rules.NO_SUCH_GOAL)
    return row


def read(actor: TaskActor, goal_id: str) -> dict[str, Any]:
    """Contracts §9.5 `GET /tasks/goals/{goal_id}` — the author's own goal,
    each proposal with the person it suggests by name."""
    row = _own(actor, goal_id)
    candidates = (row.get("candidates") or []) if row["status"] == "ready" else []
    ids = sorted({c["assignee_id"] for c in candidates if c.get("assignee_id")})
    names = {p["id"]: p["display_name"] for p in store.get_profiles(ids)} if ids else {}
    return {
        "status": row["status"],
        "candidates": [
            {
                "index": c["index"],
                "title": c["title"],
                "outcome": c["outcome"],
                "criteria": list(c.get("criteria") or []),
                "assignee": {"id": c["assignee_id"], "name": names[c["assignee_id"]]}
                if c.get("assignee_id") in names
                else None,
                "handled": c["handled"],
            }
            for c in candidates
        ],
        "error": row.get("error_public"),
    }


def _candidate(row: dict[str, Any], index: int) -> dict[str, Any]:
    if row["status"] != "ready":
        raise TaskRefused(422, ai_rules.NOT_READY)
    found = next((c for c in row.get("candidates") or [] if c["index"] == index), None)
    if found is None:
        raise TaskRefused(422, ai_rules.NO_SUCH_PROPOSAL)
    if found["handled"]:
        raise TaskRefused(422, ai_rules.HANDLED)
    return found


def confirm(
    actor: TaskActor, goal_id: str, index: int, draft: TaskGoalDraftIn | None
) -> dict[str, Any]:
    """Contracts §9.5 `POST /tasks/goals/{goal_id}/confirm` — creates the
    proposal, as Claude wrote it or as edited, as a task the requester
    created, then gives it its outcome (risk S4-R5: a refusal of that second
    write leaves an ordinary task)."""
    row = _own(actor, goal_id)
    candidate = _candidate(row, index)
    if draft is not None:
        title, outcome, criteria = draft.title, draft.outcome, draft.criteria
        assignee_id, due_on = draft.assignee_id, draft.due_on
    else:
        title, outcome, criteria = candidate["title"], candidate["outcome"], candidate["criteria"]
        assignee_id, due_on = candidate.get("assignee_id"), None
    try:
        outcome, criteria = outcomes.clean(outcome, criteria)
    except ValueError as exc:
        raise TaskRefused(422, str(exc)) from None
    if not store.mark_goal_candidate(goal_id, index, True):
        raise TaskRefused(422, ai_rules.HANDLED)
    from app.domain.tasks import service

    try:
        created = service.create_task(
            actor,
            TaskCreate(
                title=title, assignee_id=assignee_id or None, due_on=due_on, source="manual"
            ),
        )
    except BaseException:
        store.mark_goal_candidate(goal_id, index, False)
        raise
    try:
        return service.update_task(
            actor, created["id"], TaskPatch(outcome=outcome, criteria=criteria)
        )
    finally:
        store.close_goal(goal_id)


def drop(actor: TaskActor, goal_id: str, index: int) -> dict[str, bool]:
    """Contracts §9.5 `POST /tasks/goals/{goal_id}/drop` — nothing is saved."""
    row = _own(actor, goal_id)
    _candidate(row, index)
    if not store.mark_goal_candidate(goal_id, index, True):
        raise TaskRefused(422, ai_rules.HANDLED)
    store.close_goal(goal_id)
    return {"dropped": True}
