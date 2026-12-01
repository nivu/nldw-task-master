"""Slack delivery — FR-NOTIF-02, FR-NOTIF-04.

Written against Slack's real Web API. Two calls are involved: `users.lookupByEmail`
to turn a Nunnari email into a Slack user id, then `chat.postMessage` to open a
DM. Both are plain HTTPS with a bot token, so this needs no SDK — the constitution's
"replace a dependency with fewer than 50 lines of clear code" rule applies. A third,
`users.info`, turns the Slack user who pressed a button back into an email, because
Slack's interaction payload carries the user's id but never their email.

Scopes the bot token needs: `chat:write`, `users:read` and `users:read.email`.

FR-NOTIF-04 asks that a lead be able to approve or reject without leaving Slack.
The message below carries Block Kit buttons whose `action_id` and `value` are
read back by `POST /api/v1/slack/interactions`. Interactivity must be enabled in
the Slack app with that URL as the request URL.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Literal, NamedTuple

from app.config import settings

logger = logging.getLogger("nldw-task-master")

SLACK_API = "https://slack.com/api"
_TIMEOUT_SECONDS = 10
#: For `users.info` during a button press: Slack drops an interaction it has not
#: had a reply to within 3 seconds, so a slow lookup must give up before that.
_LOOKUP_TIMEOUT_SECONDS = 2
#: Where Slack's `response_url`s point; nothing else is posted to.
_RESPONSE_URL = "https://hooks.slack.com/"


def send(message) -> bool:  # noqa: ANN001 - app.services.notify.Message, avoids a cycle
    """Post a direct message. Returns True if Slack accepted it."""
    token = settings.SLACK_BOT_TOKEN.get_secret_value() if settings.SLACK_BOT_TOKEN else ""
    if not token:
        return False

    user_id = _lookup_user(token, message.recipient_email)
    if user_id is None:
        # A Nunnari email with no matching Slack account is normal for interns
        # who have not been invited yet. Email carries it instead.
        logger.info('{"event": "slack_user_not_found", "email": "%s"}', message.recipient_email)
        return False

    payload = {
        "channel": user_id,
        "text": message.subject,  # fallback for notifications and screen readers
        "blocks": _blocks(message),
    }
    response = _post("chat.postMessage", token, payload)
    return bool(response.get("ok"))


def post_to_channel(channel: str, text: str) -> bool:
    """Post plain mrkdwn text to a channel the bot is in — spec 006 FR-FEED-03."""
    token = settings.SLACK_BOT_TOKEN.get_secret_value() if settings.SLACK_BOT_TOKEN else ""
    if not token:
        return False
    response = _post("chat.postMessage", token, {"channel": channel, "text": text, "mrkdwn": True})
    if not response.get("ok"):
        logger.warning(
            '{"event": "slack_channel_post_failed", "error": "%s"}', response.get("error")
        )
    return bool(response.get("ok"))


def _blocks(message) -> list[dict]:  # noqa: ANN001
    blocks: list[dict] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*{message.subject}*"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": message.body}},
    ]

    if message.actionable and message.booking_id:
        blocks.append(
            {
                "type": "actions",
                "block_id": f"booking:{message.booking_id}",
                "elements": [
                    {
                        "type": "button",
                        "action_id": "booking_approve",
                        "style": "primary",
                        "text": {"type": "plain_text", "text": "Approve"},
                        "value": message.booking_id,
                    },
                    {
                        "type": "button",
                        "action_id": "booking_reject",
                        "style": "danger",
                        "text": {"type": "plain_text", "text": "Reject"},
                        "value": message.booking_id,
                    },
                ],
            }
        )
    return blocks


def lookup_email(user_id: str) -> str | None:
    """The email on a Slack user's profile, via `users.info`, or None if unavailable."""
    token = settings.SLACK_BOT_TOKEN.get_secret_value() if settings.SLACK_BOT_TOKEN else ""
    if not token or not user_id:
        return None
    query = urllib.parse.urlencode({"user": user_id})
    response = _get(f"users.info?{query}", token, timeout=_LOOKUP_TIMEOUT_SECONDS)
    if not response.get("ok"):
        return None
    return response.get("user", {}).get("profile", {}).get("email") or None


def _lookup_user(token: str, email: str) -> str | None:
    query = urllib.parse.urlencode({"email": email})
    response = _get(f"users.lookupByEmail?{query}", token)
    if not response.get("ok"):
        return None
    return response.get("user", {}).get("id")


class DmResult(NamedTuple):
    """Spec 012 plan §12.5 — how a direct message went: `sent`; `unknown`
    (the post met a network error, timeout or unreadable answer, so it may
    have arrived); `refused` (Slack answered the post with an error);
    `lookup_failed` (the user lookup failed for any reason but no such
    user); `no_account` (Slack has no user with that email)."""

    state: Literal["sent", "unknown", "refused", "lookup_failed", "no_account"]
    user_id: str | None


def post_dm(email: str, text: str, blocks: list[dict]) -> DmResult:
    """Spec 012 D12 — a direct message to the Slack user with this email.
    Never logs the address."""
    token = settings.SLACK_BOT_TOKEN.get_secret_value() if settings.SLACK_BOT_TOKEN else ""
    query = urllib.parse.urlencode({"email": email})
    found = _get(f"users.lookupByEmail?{query}", token, label="users.lookupByEmail")
    if not found.get("ok"):
        if found.get("error") == "users_not_found":
            logger.info('{"event": "slack_user_not_found"}')
            return DmResult("no_account", None)
        return DmResult("lookup_failed", None)
    user_id = found.get("user", {}).get("id")
    if not user_id:
        return DmResult("lookup_failed", None)
    response = _post(
        "chat.postMessage", token, {"channel": user_id, "text": text, "blocks": blocks}
    )
    if response.get("ok"):
        return DmResult("sent", user_id)
    if response.get("transport_failed"):
        return DmResult("unknown", user_id)
    return DmResult("refused", user_id)


def open_view(trigger_id: str, view: dict) -> bool:
    """Spec 012 contracts §7.5 — opens a form for the person who pressed a
    button; inside Slack's three seconds."""
    token = settings.SLACK_BOT_TOKEN.get_secret_value() if settings.SLACK_BOT_TOKEN else ""
    if not token:
        return False
    response = _post(
        "views.open",
        token,
        {"trigger_id": trigger_id, "view": view},
        timeout=_LOOKUP_TIMEOUT_SECONDS,
    )
    return bool(response.get("ok"))


def respond(response_url: str, text: str) -> bool:
    """Spec 012 contracts §7.5 — a reply only the presser sees, to a button
    press's `response_url`, which must be Slack's."""
    if not response_url.startswith(_RESPONSE_URL):
        return False
    request = urllib.request.Request(
        response_url,
        data=json.dumps(
            {"response_type": "ephemeral", "replace_original": False, "text": text}
        ).encode(),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, TimeoutError) as exc:
        logger.warning(
            '{"event": "slack_call_failed", "method": "response_url", "error": "%s"}', exc
        )
        return False


def _post(method: str, token: str, payload: dict, *, timeout: float = _TIMEOUT_SECONDS) -> dict:
    request = urllib.request.Request(
        f"{SLACK_API}/{method}",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    return _execute(request, method, timeout)


def _get(
    path: str, token: str, *, timeout: float = _TIMEOUT_SECONDS, label: str | None = None
) -> dict:
    request = urllib.request.Request(
        f"{SLACK_API}/{path}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    return _execute(request, label or path, timeout)


def _execute(
    request: urllib.request.Request, label: str, timeout: float = _TIMEOUT_SECONDS
) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        # Slack answered (a rate limit is HTTP 429), so the call was refused,
        # not lost.
        logger.warning(
            '{"event": "slack_call_failed", "method": "%s", "status": %d}', label, exc.code
        )
        return {"ok": False, "error": f"http_{exc.code}"}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        logger.warning('{"event": "slack_call_failed", "method": "%s", "error": "%s"}', label, exc)
        return {"ok": False, "transport_failed": True}

    if not body.get("ok"):
        # Slack returns HTTP 200 with ok:false for application errors, so this
        # is the only place a bad token or missing scope becomes visible.
        logger.warning(
            '{"event": "slack_error", "method": "%s", "error": "%s"}',
            label,
            body.get("error"),
        )
    return body
