"""Outcomes and sign-off — spec 012 FR-AGT-OUT-01 to -03, FR-AGT-REV-01 to
-09; data-model §2, §4; plan §5.2.

A task with no workspace may say what will be true when it is finished (an
outcome and up to five acceptance criteria), set by its requester, the
task's creator. Such a task **needs sign-off** when someone else is doing it
and the requester still has an active account: its assignee submits it, and
only the requester marks it Done.

- **Submitted** is stored as status Waiting on the requester plus
  `submitted_at`; nothing else is stored. "Needs sign-off" is computed on
  read.
- A refusal is `(status, sentence)`, the sentence safe to show; `None` when
  the action is allowed.

Pure: the service passes the task row, the actor's id and level, and whether
the requester's account is active.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from app.domain.tasks import rules
from app.domain.tasks.delegation import NOT_ASSIGNEE

#: FR-AGT-ROLL-01 — the level that may ask for an outcome.
LEVEL: Final = 5
MAX_OUTCOME: Final = 500
MAX_CRITERIA: Final = 5
MAX_CRITERION: Final = 200
#: FR-AGT-REV-02, -05 — the comment kinds that hold a sign-off note.
NOTE_KINDS: Final = ("evidence", "sent_back")

Refusal = tuple[int, str]

CRM_TASK: Final = "A CRM task cannot carry an outcome yet."
UNLINK_FIRST: Final = "Remove the outcome before linking a CRM record."
REQUESTER_SETS: Final = "Only the person who asked for this task can set its outcome."
NOT_ON: Final = "Outcomes are not switched on for you yet."
CLOSED: Final = "This task is closed."
SEND_BACK_FIRST: Final = "Send this task back before changing its outcome."
NEEDS_OUTCOME: Final = "Criteria need an outcome."
SUBMIT_INSTEAD: Final = "This task has an outcome. Submit it for sign-off instead."
NO_SIGN_OFF: Final = "This task needs no sign-off; mark it done."
ALREADY: Final = "This task is already waiting for sign-off."
WAITING_SIGN_OFF: Final = "This task is waiting for sign-off."
REQUESTER_ONLY: Final = "Only the person who asked for this task can do that."
NOT_SUBMITTED: Final = "This task is not waiting for sign-off."
FOLLOW_REQUESTER: Final = (
    "Only the person who asked for this task can change whether the agent follows it."
)
ROUTINE_SWITCH_OFF: Final = "The agent's approvals are not switched on."
ROUTINE_NEEDS_OUTCOME: Final = "Give this task an outcome before marking it routine."
PLAN_OFF: Final = "Planning with the agent is not switched on."


@dataclass(frozen=True)
class Switches:
    """D15 — the settings of S2 to S4, read once per request or run."""

    followups: bool = False
    ai: bool = False
    approvals: bool = False


OFF: Final = Switches()
#: The app_settings keys that take only true or false (FR-AGT-ROLL-03).
SWITCH_KEYS: Final = ("tasks_agent_followups", "tasks_ai", "tasks_agent_approvals")


def clean(outcome: Any, criteria: Any) -> tuple[str | None, list[str]]:
    """FR-AGT-OUT-01 — the outcome trimmed (blank is none) and each criterion
    trimmed with an exact repeat dropped. Raises ValueError with a sentence
    safe to show."""
    text = str(outcome).strip() if outcome is not None else ""
    if len(text) > MAX_OUTCOME:
        raise ValueError(f"An outcome can be at most {MAX_OUTCOME} characters.")
    kept: list[str] = []
    for criterion in criteria or []:
        line = str(criterion).strip()
        if not line:
            raise ValueError("A criterion cannot be empty.")
        if len(line) > MAX_CRITERION:
            raise ValueError(f"A criterion can be at most {MAX_CRITERION} characters.")
        if line not in kept:
            kept.append(line)
    if len(kept) > MAX_CRITERIA:
        raise ValueError(f"A task can have at most {MAX_CRITERIA} criteria.")
    if kept and not text:
        raise ValueError(NEEDS_OUTCOME)
    return text or None, kept


def merged(task: dict[str, Any], sent: dict[str, Any]) -> dict[str, Any]:
    """The outcome and criteria a change leaves, from the task as stored and
    the fields `sent` (either or both): removing the outcome removes its
    criteria unless criteria were sent too. ValueError as `clean`."""
    outcome = sent["outcome"] if "outcome" in sent else task.get("outcome")
    if "criteria" in sent:
        criteria = sent["criteria"]
    elif outcome is None or not str(outcome).strip():
        criteria = []
    else:
        criteria = task.get("criteria")
    outcome, criteria = clean(outcome, criteria)
    return {"outcome": outcome, "criteria": criteria}


def _signed_by_another(task: dict[str, Any]) -> bool:
    """An outcome, and a requester who is not the person doing the task."""
    requester = task.get("created_by")
    return (
        bool(task.get("outcome")) and requester is not None and requester != task.get("assignee_id")
    )


def requester_matters(task: dict[str, Any]) -> bool:
    """Whether the requester's account must be looked up at all."""
    return _signed_by_another(task)


def needs_sign_off(task: dict[str, Any], requester_active: bool) -> bool:
    """FR-AGT-REV-01, -07 — an outcome, someone else doing it, and a requester
    who is still here to sign it off."""
    return _signed_by_another(task) and requester_active


def change_refusal(
    task: dict[str, Any], actor_id: str, level: int, *, removing: bool = False
) -> Refusal | None:
    """FR-AGT-OUT-02, -03 — who may set, change or remove the outcome, and
    when. Removing one needs no level, so a requester whose level was
    lowered can still take it off."""
    if task.get("workspace_id") is not None:
        return 422, CRM_TASK
    if task.get("created_by") != actor_id:
        return 403, REQUESTER_SETS
    if level < LEVEL and not removing:
        return 403, NOT_ON
    if task.get("status") not in rules.OPEN:
        return 422, CLOSED
    if task.get("submitted_at"):
        return 422, SEND_BACK_FIRST
    return None


def done_refusal(task: dict[str, Any], actor_id: str, requester_active: bool) -> Refusal | None:
    """FR-AGT-REV-01 — only its requester marks Done a task that needs
    sign-off."""
    if needs_sign_off(task, requester_active) and task.get("created_by") != actor_id:
        return 422, SUBMIT_INSTEAD
    return None


def is_approval(task: dict[str, Any], actor_id: str) -> bool:
    """FR-AGT-REV-04 — Done, by the requester of a task someone else did, is
    the sign-off."""
    return _signed_by_another(task) and task.get("created_by") == actor_id


def submit_refusal(task: dict[str, Any], actor_id: str, requester_active: bool) -> Refusal | None:
    """FR-AGT-REV-03."""
    if task.get("assignee_id") != actor_id:
        return 403, NOT_ASSIGNEE
    if task.get("status") not in rules.OPEN:
        return 422, CLOSED
    if not needs_sign_off(task, requester_active):
        return 422, NO_SIGN_OFF
    if task.get("submitted_at"):
        return 422, ALREADY
    return None


def send_back_refusal(task: dict[str, Any], actor_id: str) -> Refusal | None:
    """FR-AGT-REV-05."""
    if task.get("created_by") != actor_id:
        return 403, REQUESTER_ONLY
    if not task.get("submitted_at"):
        return 422, NOT_SUBMITTED
    return None


def withdrawn(task: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """FR-AGT-REV-06 — what else a change to a submitted task writes: once
    its status or what it waits on changes (`values`, the changes only),
    nothing is submitted any more, and a task that stops Waiting no longer
    waits on its requester."""
    if not task.get("submitted_at") or not {"status", "waiting_on_id", "waiting_on_text"} & set(
        values
    ):
        return {}
    out: dict[str, Any] = {"submitted_at": None}
    if values.get("status", "waiting") != "waiting":
        out.update({k: None for k in ("waiting_on_id", "waiting_on_text") if k not in values})
    return out


def follow_refusal(task: dict[str, Any], actor_id: str) -> Refusal | None:
    """FR-AGT-FOL-10 — only the requester turns "Agent follows up" on or
    off, at any level, on a task with no workspace."""
    if task.get("workspace_id") is not None:
        return 422, CRM_TASK
    if task.get("created_by") != actor_id:
        return 403, FOLLOW_REQUESTER
    return None


def routine_refusal(
    task: dict[str, Any],
    actor_id: str,
    level: int,
    switches: Switches,
    *,
    turning_on: bool,
    outcome_after: str | None,
) -> Refusal | None:
    """FR-AGT-AUTO-05 — only the requester changes "Routine"; turning it off
    is allowed at any level and any time, turning it on needs level 5, the
    agent's approvals switched on and an outcome, on a task whose outcome
    could change now."""
    if task.get("workspace_id") is not None:
        return 422, CRM_TASK
    if task.get("created_by") != actor_id:
        return 403, REQUESTER_SETS
    if not turning_on:
        return None
    if level < LEVEL:
        return 403, NOT_ON
    if not switches.approvals:
        return 403, ROUTINE_SWITCH_OFF
    if not outcome_after:
        return 422, ROUTINE_NEEDS_OUTCOME
    if task.get("status") not in rules.OPEN:
        return 422, CLOSED
    if task.get("submitted_at"):
        return 422, SEND_BACK_FIRST
    return None


def may_plan(level: int, switches: Switches) -> bool:
    """FR-AGT-AUTO-02 — `/me` `tasks.goals`: level 5, Claude and the agent's
    approvals on."""
    return level >= LEVEL and switches.ai and switches.approvals


def plan_refusal(level: int, switches: Switches) -> Refusal | None:
    """FR-AGT-AUTO-02 — who may ask for proposals from a goal."""
    if level < LEVEL:
        return 403, NOT_ON
    if not (switches.ai and switches.approvals):
        return 403, PLAN_OFF
    return None


def follows(
    task: dict[str, Any], requester_active: bool, requester_level: int, switches: Switches
) -> bool:
    """FR-AGT-FOL-01 — whether the agent follows the task now."""
    return (
        switches.followups
        and task.get("follow") is not False
        and needs_sign_off(task, requester_active)
        and task.get("status") in rules.OPEN
        and requester_level >= LEVEL
    )


def state(
    task: dict[str, Any],
    viewer_id: str,
    level: int,
    requester_active: bool,
    *,
    requester_level: int = 0,
    switches: Switches = OFF,
) -> dict[str, Any]:
    """FR-AGT-REV-09, FR-AGT-FOL-10, FR-AGT-AI-01, FR-AGT-AUTO-05 —
    `TaskOut.sign_off`: whether the task needs sign-off, since when it is
    submitted, whether the agent follows it, whether it is routine, and what
    this reader may do now."""
    needed = needs_sign_off(task, requester_active)
    is_open = task.get("status") in rules.OPEN
    mine = task.get("created_by") == viewer_id
    submitted = task.get("submitted_at")
    set_outcome = change_refusal(task, viewer_id, level) is None
    return {
        "needed": needed,
        "submitted_at": submitted,
        "follow": task.get("follow") is not False,
        "following": follows(task, requester_active, requester_level, switches),
        "routine": bool(task.get("routine")),
        "may": {
            "set_outcome": set_outcome,
            "submit": needed and is_open and not submitted and task.get("assignee_id") == viewer_id,
            "approve": needed and is_open and mine,
            "send_back": needed and mine and bool(submitted),
            "set_follow": switches.followups and mine and needed and is_open,
            "draft": switches.ai
            and set_outcome
            and task.get("assignee_id") != task.get("created_by"),
            "set_routine": (bool(task.get("routine")) and mine and task.get("workspace_id") is None)
            or (switches.approvals and switches.ai and bool(task.get("outcome")) and set_outcome),
        },
    }
