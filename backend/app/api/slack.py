"""Slack interactivity — FR-NOTIF-04.

"A Slack notification SHOULD allow approve and reject without leaving Slack."

This endpoint receives the button presses from the Block Kit message in
`app.services.notify.slack`. It is the only unauthenticated route in the
application, which makes signature verification the whole of its security:
without it, anyone who learned the URL could approve their own leave.

Slack's scheme (v0) is an HMAC-SHA256 over `v0:{timestamp}:{raw body}` keyed by
the app's signing secret. The raw body matters — re-serialising the parsed form
changes the bytes and the signature will not match.

The Slack user is mapped back to a portal account by email — looked up with
`users.info`, since the interaction payload carries only the Slack user id — and
the resulting decision runs through exactly the same `bookings.decide` path as
the web UI, so FR-APPR-05 applies identically. Slack is a transport, not a trust boundary.

Spec 012 S2 (FR-AGT-FOL-03, -11, -12; contracts §7.5) adds the task agent's
check-in buttons and its two forms. A press is trusted by the Slack user the
day's message was sent to (`task_agent_sends.slack_user_id`), not by
`users.info`, so it is answered inside Slack's three seconds and a CRM-only
person answers as anyone else; the answer runs through the same
`service.answer_checkin` as the web. A refusal on a form is shown on the
form, never as an HTTP error.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import urllib.parse
import uuid
from datetime import date
from typing import Any, Final

from fastapi import APIRouter, BackgroundTasks, Request
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser
from app.api.errors import ProblemDetail
from app.config import settings
from app.domain.approval import Person
from app.domain.tasks import agent, agent_text, rollout, service
from app.domain.tasks.service import TaskActor
from app.services import bookings as booking_service
from app.services import supabase as db
from app.services.crm import CrmRefused
from app.services.notify import slack as slack_adapter
from app.services.tasks import store as task_store

logger = logging.getLogger("nldw-task-master")
router = APIRouter(prefix="/slack", tags=["slack"])

#: Slack's own guidance. A request older than this is a replay.
_MAX_SKEW_SECONDS = 60 * 5

#: 012 contracts §7.5 — the check-in buttons and their answers.
TASK_ACTIONS: Final = {
    "task_checkin_on_track": "on_track",
    "task_checkin_blocked": "blocked",
    "task_checkin_more_time": "more_time",
}
TASK_FORM: Final = agent_text.FORM
SOMEONE_ELSE: Final = "This check-in was sent to someone else."
GONE: Final = "This check-in no longer exists."
UNRECOGNISED: Final = "Unrecognised Slack action."
NOT_LINKED: Final = "That Slack account is not linked to an active portal user."


@router.post("/interactions")
async def interactions(request: Request, background: BackgroundTasks) -> dict:
    """Handle a button press or form from Slack: a leave decision, or an
    answer to a task check-in."""
    if not settings.SLACK_SIGNING_SECRET:
        # Refusing outright is the safe default: an unconfigured secret would
        # otherwise mean an unauthenticated endpoint that mutates bookings.
        raise ProblemDetail(503, "Slack interactivity is not configured.")

    raw = await request.body()
    _verify_signature(request, raw)

    payload = _parse(raw)
    if payload.get("type") == "view_submission":
        return await run_in_threadpool(_task_form, payload)
    action = (payload.get("actions") or [{}])[0]
    action_id = action.get("action_id")
    if action_id in TASK_ACTIONS:
        return await run_in_threadpool(_task_action, payload, action, background)
    booking_id = action.get("value")

    if action_id not in ("booking_approve", "booking_reject") or not booking_id:
        raise ProblemDetail(400, UNRECOGNISED)

    # `_resolve_actor` makes blocking calls (Slack's `users.info`, then the
    # profile read). This handler is `async` to read the raw body, so they run
    # in a worker thread rather than stalling every other request on the loop.
    actor = await run_in_threadpool(_resolve_actor, payload)
    approve = action_id == "booking_approve"

    try:
        booking_service.decide(
            booking_id=booking_id,
            approve=approve,
            # A Slack button carries no free text. FR-APPR-03 requires a note
            # on rejection, so one is supplied that says exactly what happened;
            # a lead wanting to say more can open the portal.
            note=None if approve else "Rejected from Slack without a note.",
            actor=actor,
        )
    except booking_service.BookingRefused as exc:
        # Replying in-channel rather than erroring: an HTTP error to Slack
        # renders as an unhelpful "something went wrong" the lead cannot act on.
        return {"response_type": "ephemeral", "replace_original": False, "text": exc.message}

    verdict = "Approved" if approve else "Rejected"
    logger.info(
        '{"event": "slack_decision", "booking_id": "%s", "verdict": "%s", "actor": "%s"}',
        booking_id,
        verdict.lower(),
        actor.id,
    )
    return {"response_type": "in_channel", "replace_original": True, "text": f"{verdict}."}


def _verify_signature(request: Request, raw: bytes) -> None:
    timestamp = request.headers.get("x-slack-request-timestamp", "")
    signature = request.headers.get("x-slack-signature", "")

    if not timestamp or not signature:
        raise ProblemDetail(401, "Missing Slack signature headers.")

    try:
        age = abs(time.time() - int(timestamp))
    except ValueError as exc:
        raise ProblemDetail(401, "Malformed Slack timestamp.") from exc

    if age > _MAX_SKEW_SECONDS:
        raise ProblemDetail(401, "Slack request is too old.")

    secret = settings.SLACK_SIGNING_SECRET.get_secret_value().encode()
    basestring = b"v0:" + timestamp.encode() + b":" + raw
    expected = "v0=" + hmac.new(secret, basestring, hashlib.sha256).hexdigest()

    # compare_digest, not ==, so the comparison does not leak the signature
    # one byte at a time through its timing.
    if not hmac.compare_digest(expected, signature):
        logger.warning('{"event": "slack_bad_signature"}')
        raise ProblemDetail(401, "Bad Slack signature.")


def _parse(raw: bytes) -> dict:
    form = urllib.parse.parse_qs(raw.decode())
    blob = (form.get("payload") or [""])[0]
    try:
        return json.loads(blob)
    except json.JSONDecodeError as exc:
        raise ProblemDetail(400, "Malformed Slack payload.") from exc


def _resolve_actor(payload: dict) -> Person:
    """Map the Slack user who pressed the button to a portal account.

    Matched on email. Slack's interaction payload carries the user's id but no
    email, so the email is fetched with `users.info`, which is why the bot needs
    `users:read` and `users:read.email`. A Slack account with no portal profile
    is refused — the button must not become a way to act without an account.
    """
    user_id = (payload.get("user") or {}).get("id")
    email = slack_adapter.lookup_email(user_id) if user_id else None
    if not email:
        # No bot token, no user id, a Slack error or a missing scope. Fail closed.
        raise ProblemDetail(
            403,
            "Could not identify you. The Slack app needs a bot token with the "
            "users:read and users:read.email scopes.",
        )

    # Ignoring case: the Slack profile's email need not be typed the way the
    # admin typed the portal one, and the outbound lookupByEmail ignores it too.
    profile = db.get_profile_by_email_ignoring_case(email)
    if profile is None or not profile["is_active"]:
        raise ProblemDetail(403, "That Slack account is not linked to an active portal user.")
    if profile.get("account_type") == "crm_only":
        # Spec 007 FR-CRM-CHG-01 — this route acts as the person without a
        # session, so it applies the refusal `deps.current_user` would.
        raise ProblemDetail(403, "This account is for the CRM only.")

    return Person(
        id=profile["id"],
        role=profile["role"],
        lead_id=profile["lead_id"],
        is_active=profile["is_active"],
    )


# ---------------------------------------------------------------------------
# Task check-ins — spec 012 contracts §7.5; FR-AGT-FOL-03, -11, -12
# ---------------------------------------------------------------------------


def _followup_id(value: Any) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise ProblemDetail(400, UNRECOGNISED) from None


def _task_actor(payload: dict, followup_id: str) -> tuple[TaskActor, dict]:
    """FR-AGT-FOL-12 — the person the check-in was sent to, pressing from
    the Slack account the message went to, active with My Tasks on. No
    `users.info` call. Refuses with `ProblemDetail(403, sentence)`."""
    followup = task_store.get_followup(followup_id)
    if followup is None:
        raise ProblemDetail(403, GONE)
    send = task_store.get_agent_send(followup["send_id"]) or {}
    presser = (payload.get("user") or {}).get("id")
    if not presser or send.get("slack_user_id") != presser:
        raise ProblemDetail(403, SOMEONE_ELSE)
    profile = db.get_profile(followup["person_id"])
    if profile is None or not profile.get("is_active"):
        raise ProblemDetail(403, NOT_LINKED)
    why = rollout.refusal(rollout.level_for(profile, task_store.default_level()), 1)
    if why:
        raise ProblemDetail(403, why)
    return TaskActor(user=CurrentUser(profile), kind="user", channel="slack"), followup


def _task_action(payload: dict, action: dict, background: BackgroundTasks) -> dict:
    """A check-in button: *Blocked* and *Need more time* open their form;
    *On track* answers at once, its confirmation sent to `response_url`
    after the response."""
    followup_id = _followup_id(action.get("value"))
    answer = TASK_ACTIONS[action["action_id"]]
    if answer != "on_track":
        slack_adapter.open_view(payload.get("trigger_id", ""), agent_text.form(followup_id, answer))
        return {}
    try:
        actor, followup = _task_actor(payload, followup_id)
        service.answer_checkin(
            actor, followup["task_id"], "on_track", None, None, followup_id=followup_id
        )
        text = "Noted: on track. Thank you."
    except (ProblemDetail, CrmRefused) as exc:
        text = exc.detail
    background.add_task(slack_adapter.respond, payload.get("response_url", ""), text)
    return {}


def _task_form(payload: dict) -> dict:
    """A submitted *Blocked* or *Need more time* form: `clear` on success, or
    the refusal shown on the form."""
    view = payload.get("view") or {}
    if view.get("callback_id") != TASK_FORM:
        raise ProblemDetail(400, UNRECOGNISED)
    try:
        meta = json.loads(view.get("private_metadata") or "")
    except json.JSONDecodeError:
        raise ProblemDetail(400, UNRECOGNISED) from None
    if not isinstance(meta, dict) or meta.get("answer") not in ("blocked", "more_time"):
        raise ProblemDetail(400, UNRECOGNISED)
    followup_id = _followup_id(meta.get("followup_id"))
    answer = meta["answer"]
    values = (view.get("state") or {}).get("values") or {}
    note = ((values.get("note") or {}).get("note_input") or {}).get("value")
    picked = ((values.get("due_on") or {}).get("due_on_input") or {}).get("selected_date")
    try:
        due_on = date.fromisoformat(picked) if picked else None
    except (TypeError, ValueError):
        return _form_errors(answer, agent.PICK_DATE)
    try:
        actor, followup = _task_actor(payload, followup_id)
        service.answer_checkin(
            actor, followup["task_id"], answer, note, due_on, followup_id=followup_id
        )
    except (ProblemDetail, CrmRefused) as exc:
        return _form_errors(answer, exc.detail)
    return {"response_action": "clear"}


def _form_errors(answer: str, detail: str) -> dict:
    block = "due_on" if answer == "more_time" and detail in agent.DATE_SENTENCES else "note"
    return {"response_action": "errors", "errors": {block: detail}}
