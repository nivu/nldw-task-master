"""The agent's daily message — spec 012 FR-AGT-FOL-03, -06, -08; contracts
§7.5; plan §12.2.3.

One message per person per day: the tasks they are asked to check in on,
each with three buttons on Slack and a link by email, then their decisions
as a requester. It opens by saying it is from the task agent and ends by
saying how to stop it; its subject never carries a title (FR-AGT-FOL-08).

Pure: the job passes the tasks, the check-ins it claimed, the people's
names and the portal's address.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from app.domain.tasks.agent import MAX_CHECKINS, MAX_DECISIONS, NOTE_MAX, Decisions, why

SUBJECT: Final = "Your tasks today, from the task agent"
OPENING: Final = "From the portal's task agent"
STOP: Final = (
    "To stop check-ins on a task, the person who asked for it turns off "
    "“Agent follows up” on the task."
)
MORE: Final = "More are in the portal."
HEADINGS: Final = {
    "checkins": "Check in on",
    "waiting": "Waiting for your sign-off",
    "blocked": "Reported blocked",
    "more_time": "Asked for more time",
    "unanswered": "No answer to two check-ins",
}
OUTCOME_CUT: Final = 300
#: Slack's limit on a section's text.
_SECTION_MAX: Final = 3000
FORM: Final = "task_checkin_form"
_BUTTONS: Final = (
    ("task_checkin_on_track", "On track"),
    ("task_checkin_blocked", "Blocked"),
    ("task_checkin_more_time", "Need more time"),
)


@dataclass(frozen=True)
class Checkin:
    task: dict[str, Any]
    rule: str
    followup_id: str


def escape(text: str) -> str:
    """Slack mrkdwn's three control characters."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def task_url(base_url: str, path: str, task_id: str) -> str:
    return f"{base_url}{path}?task={task_id}"


def _cut(text: str) -> str:
    return text if len(text) <= OUTCOME_CUT else text[: OUTCOME_CUT - 1] + "…"


def _short(value: Any) -> str:
    day = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    return f"{day.day} {day:%b}"


def _long(value: Any) -> str:
    day = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    return f"{day.day} {day:%b %Y}"


def _detail(part: str, item: Any, names: dict[str, str]) -> tuple[str, str]:
    """(who and what, a note or "") of one decision."""
    if part == "waiting":
        name = names.get(item.get("assignee_id"), "Someone")
        return f"{name}, submitted {_short(item['submitted_at'])}", ""
    _, followup = item
    name = names.get(followup.get("person_id"), "Someone")
    if part == "blocked":
        return name, followup.get("answer_note") or ""
    if part == "more_time":
        return f"{name}, until {_long(followup['answer_due_on'])}", followup.get(
            "answer_note"
        ) or ""
    return f"{name}, asked on {_short(followup['asked_on'])}", ""


def _sections(lines: list[str]) -> list[dict[str, Any]]:
    """Lines packed into sections of at most Slack's length."""
    out: list[dict[str, Any]] = []
    text = ""
    for line in lines:
        joined = f"{text}\n{line}" if text else line
        if text and len(joined) > _SECTION_MAX:
            out.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
            joined = line
        text = joined
    if text:
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
    return out


def compose(
    *,
    checkins: list[Checkin],
    decisions: Decisions,
    names: dict[str, str],
    base_url: str,
    path: str,
    today: date,
    more_checkins: bool = False,
) -> tuple[str, list[dict[str, Any]]]:
    """Contracts §7.5 — (the email's plain text, the Slack blocks). Check-ins
    are capped at `MAX_CHECKINS` and decisions at `MAX_DECISIONS` in all,
    each capped part ending with `MORE`; `more_checkins` says the job left
    some out."""
    text = [OPENING]
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*{OPENING}*"}}
    ]

    if checkins:
        text += ["", HEADINGS["checkins"]]
        for c in checkins[:MAX_CHECKINS]:
            url = task_url(base_url, path, c.task["id"])
            reason = why(c.rule, c.task, today)
            outcome = _cut(c.task.get("outcome") or "")
            text += [f"- {c.task['title']} ({reason})", f"  Outcome: {outcome}", f"  {url}"]
            blocks.append(
                {
                    "type": "section",
                    "block_id": f"task:{c.task['id']}",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"*<{url}|{escape(c.task['title'])}>*\n"
                        f"Outcome: {escape(outcome)}\n_{reason}_",
                    },
                }
            )
            blocks.append(
                {
                    "type": "actions",
                    "block_id": f"task_checkin:{c.followup_id}",
                    "elements": [
                        {
                            "type": "button",
                            "action_id": action_id,
                            **({"style": "primary"} if action_id.endswith("on_track") else {}),
                            "text": {"type": "plain_text", "text": label},
                            "value": c.followup_id,
                        }
                        for action_id, label in _BUTTONS
                    ],
                }
            )
        if more_checkins or len(checkins) > MAX_CHECKINS:
            text.append(MORE)
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": MORE}})

    room = MAX_DECISIONS
    for part in ("waiting", "blocked", "more_time", "unanswered"):
        items = list(getattr(decisions, part))
        if not items:
            continue
        shown, items = items[:room], items[room:]
        room -= len(shown)
        text += ["", HEADINGS[part]]
        lines = [f"*{HEADINGS[part]}*"]
        for item in shown:
            task = item if part == "waiting" else item[0]
            url = task_url(base_url, path, task["id"])
            who, note = _detail(part, item, names)
            text += [f"- {task['title']} — {who}" + (f": {note}" if note else ""), f"  {url}"]
            lines.append(
                f"• <{url}|{escape(task['title'])}> — {escape(who)}"
                + (f": {escape(_cut(note))}" if note else "")
            )
        if items:
            text.append(MORE)
            lines.append(MORE)
        blocks += _sections(lines)

    text += ["", STOP]
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": STOP}]})
    return "\n".join(text), blocks


def form(followup_id: str, answer: str) -> dict[str, Any]:
    """Contracts §7.5 — the *Blocked* or *Need more time* form."""
    note = {
        "type": "input",
        "block_id": "note",
        "label": {"type": "plain_text", "text": "What is in the way?"},
        "element": {
            "type": "plain_text_input",
            "action_id": "note_input",
            "multiline": True,
            "max_length": NOTE_MAX,
        },
    }
    if answer == "more_time":
        blocks = [
            {
                "type": "input",
                "block_id": "due_on",
                "label": {"type": "plain_text", "text": "The date you need"},
                "element": {"type": "datepicker", "action_id": "due_on_input"},
            },
            {
                **note,
                "optional": True,
                "label": {"type": "plain_text", "text": "Anything to add?"},
            },
        ]
    else:
        blocks = [note]
    return {
        "type": "modal",
        "callback_id": FORM,
        "private_metadata": json.dumps(
            {"followup_id": followup_id, "answer": answer}, separators=(",", ":")
        ),
        "title": {
            "type": "plain_text",
            "text": "Need more time" if answer == "more_time" else "Blocked",
        },
        "submit": {"type": "plain_text", "text": "Send"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": blocks,
    }
