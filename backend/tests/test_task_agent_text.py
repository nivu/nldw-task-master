"""The agent's daily message — spec 012 FR-AGT-FOL-03, -06, -08,
FR-AGT-AUTO-01, -03; contracts §7.5, §9.8; plan §12.2.3, §14.6;
`domain/tasks/agent_text`.
"""

from __future__ import annotations

import json
from datetime import date

from app.domain.tasks import agent, agent_text
from app.domain.tasks.agent_text import Checkin

WED = date(2026, 12, 2)
BASE = "https://portal.example"
NAMES = {"dee": "Deepika", "eve": "Eve"}


def task(n: int = 1, **values) -> dict:
    return {
        "id": f"t{n}",
        "title": f"Task {n}",
        "outcome": "The site serves a valid certificate",
        "created_by": "nav",
        "assignee_id": "dee",
        "due_on": "2026-12-03",
        "submitted_at": None,
        **values,
    }


def followup(**values) -> dict:
    return {
        "id": "f1",
        "person_id": "dee",
        "asked_on": date(2026, 12, 1),
        "answer": None,
        "answer_note": None,
        "answer_due_on": None,
        **values,
    }


def compose(checkins=(), decisions=agent.Decisions(), **kwargs):
    return agent_text.compose(
        checkins=list(checkins),
        decisions=decisions,
        names=NAMES,
        base_url=BASE,
        path=kwargs.pop("path", "/tasks"),
        today=WED,
        **kwargs,
    )


def texts(blocks: list[dict]) -> list[str]:
    out = []
    for b in blocks:
        if b["type"] == "section":
            out.append(b["text"]["text"])
        elif b["type"] == "context":
            out.append(b["elements"][0]["text"])
    return out


class TestCompose:
    """Contracts §7.5 — one part per heading, in order."""

    def test_a_checkin(self):
        text, blocks = compose([Checkin(task(), "due_soon", "f1")])
        assert blocks[1] == {
            "type": "section",
            "block_id": "task:t1",
            "text": {
                "type": "mrkdwn",
                "text": f"*<{BASE}/tasks?task=t1|Task 1>*\n"
                "Outcome: The site serves a valid certificate\n_Due tomorrow_",
            },
        }
        actions = blocks[2]
        assert actions["block_id"] == "task_checkin:f1"
        assert [(e["action_id"], e["text"]["text"], e["value"]) for e in actions["elements"]] == [
            ("task_checkin_on_track", "On track", "f1"),
            ("task_checkin_blocked", "Blocked", "f1"),
            ("task_checkin_more_time", "Need more time", "f1"),
        ]
        assert actions["elements"][0]["style"] == "primary"
        assert not any("url" in e for e in actions["elements"])
        assert "Check in on\n- Task 1 (Due tomorrow)" in text
        assert f"{BASE}/tasks?task=t1" in text

    def test_each_decision_heading(self):
        d = agent.Decisions(
            waiting=(task(1, submitted_at="2026-12-01T05:00:00+00:00"),),
            blocked=(
                (task(2), followup(answer="blocked", answer_note="No access", person_id="eve")),
            ),
            more_time=((task(3), followup(answer="more_time", answer_due_on=date(2026, 12, 12))),),
            unanswered=((task(4), followup()),),
            # S4 (plan §14.6): every heading is in this message.
            approved=((task(5), {"id": "v5"}),),
            week={"approved": [task(6)], "waiting": [], "blocked": []},
        )
        text, blocks = compose(decisions=d)
        sections = texts(blocks)
        assert sections[1] == (
            f"*Waiting for your sign-off*\n• <{BASE}/tasks?task=t1|Task 1> — Deepika, submitted 1 Dec"
        )
        assert (
            sections[2] == f"*Reported blocked*\n• <{BASE}/tasks?task=t2|Task 2> — Eve: No access"
        )
        assert sections[3] == (
            f"*Asked for more time*\n• <{BASE}/tasks?task=t3|Task 3> — Deepika, until 12 Dec 2026"
        )
        assert sections[4] == (
            f"*No answer to two check-ins*\n• <{BASE}/tasks?task=t4|Task 4> — Deepika, asked on 1 Dec"
        )
        order = [text.index(h) for h in list(agent_text.HEADINGS.values())[1:]]
        assert order == sorted(order)

    def test_checkins_capped_with_more(self):
        many = [Checkin(task(n), "overdue", f"f{n}") for n in range(12)]
        text, blocks = compose(many)
        assert sum(b["type"] == "actions" for b in blocks) == agent.MAX_CHECKINS
        assert agent_text.MORE in texts(blocks)
        assert agent_text.MORE in text

    def test_more_checkins_left_out_by_the_job(self):
        _, blocks = compose([Checkin(task(), "overdue", "f1")], more_checkins=True)
        assert agent_text.MORE in texts(blocks)

    def test_decisions_capped_across_parts(self):
        d = agent.Decisions(
            waiting=tuple(task(n, submitted_at="2026-12-01T05:00:00+00:00") for n in range(15)),
            blocked=tuple(
                (task(n), followup(answer="blocked", answer_note="x")) for n in range(15, 25)
            ),
        )
        text, blocks = compose(decisions=d)
        assert text.count("\n- ") == agent.MAX_DECISIONS
        assert text.count(agent_text.MORE) == 1
        assert "Reported blocked" in text
        assert len(blocks) <= 50

    def test_a_crm_only_path(self):
        text, _ = compose([Checkin(task(), "overdue", "f1")], path="/crm")
        assert f"{BASE}/crm?task=t1" in text

    def test_an_outcome_is_cut(self):
        _, blocks = compose([Checkin(task(outcome="x" * 400), "overdue", "f1")])
        line = blocks[1]["text"]["text"].split("\n")[1]
        assert len(line) == len("Outcome: ") + agent_text.OUTCOME_CUT

    def test_a_long_part_is_split_into_sections(self):
        d = agent.Decisions(
            blocked=tuple(
                (task(n, title="&" * 200), followup(answer="blocked", answer_note="<" * 500))
                for n in range(6)
            )
        )
        _, blocks = compose(decisions=d)
        assert all(len(t) <= 3000 for t in texts(blocks))


class TestEscape:
    def test_the_three_characters(self):
        assert agent_text.escape("a & <b> c") == "a &amp; &lt;b&gt; c"

    def test_titles_and_notes_are_escaped(self):
        d = agent.Decisions(
            blocked=((task(title="R&D <x>"), followup(answer="blocked", answer_note="a>b")),)
        )
        _, blocks = compose([Checkin(task(title="<@U1>"), "overdue", "f1")], decisions=d)
        joined = "\n".join(texts(blocks))
        assert "&lt;@U1&gt;" in joined and "<@U1>" not in joined
        assert "R&amp;D &lt;x&gt;" in joined and "a&gt;b" in joined


class TestForm:
    """Contracts §7.5 — the two forms."""

    def test_blocked(self):
        view = agent_text.form("f1", "blocked")
        assert view["callback_id"] == "task_checkin_form"
        assert json.loads(view["private_metadata"]) == {"followup_id": "f1", "answer": "blocked"}
        assert view["title"]["text"] == "Blocked"
        assert view["submit"]["text"] == "Send"
        [note] = view["blocks"]
        assert note["block_id"] == "note" and not note.get("optional")
        assert note["element"]["action_id"] == "note_input"
        assert note["element"]["max_length"] == 500

    def test_more_time(self):
        view = agent_text.form("f1", "more_time")
        assert view["title"]["text"] == "Need more time"
        due, note = view["blocks"]
        assert due["block_id"] == "due_on"
        assert due["element"] == {"type": "datepicker", "action_id": "due_on_input"}
        assert note["block_id"] == "note" and note["optional"] is True
        assert note["label"]["text"] == "Anything to add?"


class TestText:
    """FR-AGT-FOL-08."""

    def test_opens_and_ends_as_the_agent(self):
        text, blocks = compose([Checkin(task(), "overdue", "f1")])
        assert text.startswith("From the portal's task agent")
        assert text.endswith(agent_text.STOP)
        assert blocks[0]["text"]["text"] == "*From the portal's task agent*"
        assert blocks[-1] == {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": agent_text.STOP}],
        }

    def test_the_stop_line(self):
        assert agent_text.STOP == (
            "To stop check-ins on a task, the person who asked for it turns off “Agent follows up” on the task."
        )

    def test_the_subject_carries_no_title(self):
        assert agent_text.SUBJECT == "Your tasks today, from the task agent"


class TestApprovedAndWeek:
    """S4 — "Approved by the agent" names the task and its assignee; "Last
    week" names tasks only, by list, and nobody is counted."""

    def test_approved_by_the_agent(self):
        d = agent.Decisions(approved=((task(1), {"id": "v1"}),))
        text, blocks = compose(decisions=d)
        assert texts(blocks)[1] == (
            f"*Approved by the agent*\n• <{BASE}/tasks?task=t1|Task 1> — Deepika"
        )
        assert "Approved by the agent\n- Task 1 — Deepika" in text

    def test_the_week_lists_titles_only(self):
        week = {
            "approved": [task(1)],
            "waiting": [task(2, submitted_at="2026-12-01T05:00:00+00:00")],
            "blocked": [task(3)],
        }
        text, blocks = compose(decisions=agent.Decisions(week=week))
        assert texts(blocks)[1] == (
            "*Last week*\n_Approved_\n"
            f"• <{BASE}/tasks?task=t1|Task 1>\n_Waiting for you_\n"
            f"• <{BASE}/tasks?task=t2|Task 2>\n_Reported blocked_\n"
            f"• <{BASE}/tasks?task=t3|Task 3>"
        )
        part = text.split("Last week\n")[1].split("\n\n")[0]
        assert part == (
            f"Approved\n- Task 1\n  {BASE}/tasks?task=t1\n"
            f"Waiting for you\n- Task 2\n  {BASE}/tasks?task=t2\n"
            f"Reported blocked\n- Task 3\n  {BASE}/tasks?task=t3"
        )

    def test_an_empty_list_has_no_label(self):
        week = {"approved": [], "waiting": [task(2)], "blocked": []}
        text, _ = compose(decisions=agent.Decisions(week=week))
        assert "Waiting for you" in text
        assert "Approved\n" not in text and "Reported blocked" not in text

    def test_empty_only_without_approvals_and_week(self):
        assert agent.Decisions().empty()
        assert not agent.Decisions(approved=((task(1), {}),)).empty()
        assert not agent.Decisions(
            week={"approved": [], "waiting": [task(1)], "blocked": []}
        ).empty()
