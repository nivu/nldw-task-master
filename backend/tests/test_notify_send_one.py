"""One channel per message — spec 012 D12, FR-AGT-FOL-03, NFR-AGT-02;
plan §12.5; `services/notify.send_one`, `notify/slack.post_dm`,
`open_view`, `respond`.

Slack is driven through a fake `_execute` (what each Web API call answers),
SMTP through a fake `smtplib.SMTP`. `deliver` and `send` are unchanged and
keep their own tests.
"""

from __future__ import annotations

import json
import logging
import urllib.error

import pytest
from pydantic import SecretStr

from app.config import settings
from app.services import notify
from app.services.notify import email as email_adapter
from app.services.notify import slack

ADDRESS = "deepika@nunnarilabs.com"
SUBJECT = "Your tasks today, from the task agent"
MESSAGE = notify.Message(ADDRESS, "Deepika", SUBJECT, "body")
BLOCKS = [{"type": "section", "text": {"type": "mrkdwn", "text": "x"}}]

FOUND = {"ok": True, "user": {"id": "U-DEE"}}
NOT_FOUND = {"ok": False, "error": "users_not_found"}
POSTED = {"ok": True}
LOST = {"ok": False, "transport_failed": True}


class FakeSmtp:
    sent: list = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def ehlo(self) -> None:
        pass

    def has_extn(self, name: str) -> bool:
        return False

    def send_message(self, mail) -> None:
        FakeSmtp.sent.append(mail)


@pytest.fixture
def world(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="nldw-task-master")
    monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", SecretStr("xoxb-test"))
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    FakeSmtp.sent = []
    monkeypatch.setattr(email_adapter.smtplib, "SMTP", FakeSmtp)
    calls: list[tuple[str, dict | None]] = []
    answers: dict[str, dict] = {"users.lookupByEmail": FOUND, "chat.postMessage": POSTED}

    def execute(request, label, timeout=10):
        calls.append((label, request.data))
        return answers[label]

    monkeypatch.setattr(slack, "_execute", execute)
    return calls, answers


def _no_address(caplog) -> None:
    assert ADDRESS not in caplog.text
    assert SUBJECT not in caplog.text


class TestSlackFirst:
    def test_slack_only_when_found(self, world, caplog):
        calls, _ = world
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent("slack", "U-DEE")
        assert [c[0] for c in calls] == ["users.lookupByEmail", "chat.postMessage"]
        assert FakeSmtp.sent == []
        _no_address(caplog)

    def test_the_post_carries_the_blocks_and_the_subject(self, world):
        calls, _ = world
        notify.send_one(MESSAGE, BLOCKS)
        assert b'"channel": "U-DEE"' in calls[1][1]
        assert b'"blocks": [' in calls[1][1]

    def test_email_only_when_slack_has_no_such_user(self, world, caplog):
        _, answers = world
        answers["users.lookupByEmail"] = NOT_FOUND
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent("email")
        assert len(FakeSmtp.sent) == 1 and FakeSmtp.sent[0]["Subject"] == SUBJECT
        _no_address(caplog)

    @pytest.mark.parametrize(
        "lookup",
        [
            {"ok": False, "error": "ratelimited"},
            {"ok": False, "error": "invalid_auth"},
            {"ok": False, "transport_failed": True},
            {"ok": True, "user": {}},
        ],
    )
    def test_a_failed_lookup_sends_nothing(self, world, caplog, lookup):
        calls, answers = world
        answers["users.lookupByEmail"] = lookup
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent(None)
        assert FakeSmtp.sent == []
        assert [c[0] for c in calls] == ["users.lookupByEmail"]
        _no_address(caplog)

    def test_a_refused_post_sends_nothing(self, world, caplog):
        _, answers = world
        answers["chat.postMessage"] = {"ok": False, "error": "channel_not_found"}
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent(None)
        assert FakeSmtp.sent == []
        _no_address(caplog)

    def test_a_timed_out_post_is_unconfirmed(self, world, caplog):
        _, answers = world
        answers["chat.postMessage"] = LOST
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent("slack", "U-DEE", unconfirmed=True)
        assert FakeSmtp.sent == []
        _no_address(caplog)

    def test_an_exception_from_slack_is_not_sent(self, world, monkeypatch, caplog):
        def boom(*args):
            raise RuntimeError(ADDRESS)

        monkeypatch.setattr(slack, "post_dm", boom)
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent(None)
        _no_address(caplog)


class TestTransport:
    """The real `_execute`: Slack limiting or refusing the post with an HTTP
    error is an answer, so nothing was sent (FR-AGT-FOL-03); only a lost
    answer keeps the day."""

    @pytest.fixture
    def post_fails(self, monkeypatch, caplog):
        caplog.set_level(logging.DEBUG, logger="nldw-task-master")
        monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", SecretStr("xoxb-test"))
        monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
        FakeSmtp.sent = []
        monkeypatch.setattr(email_adapter.smtplib, "SMTP", FakeSmtp)
        failure: list[Exception] = []

        class Answer:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            def read(self):
                return json.dumps(FOUND).encode()

        def urlopen(request, timeout):
            if "users.lookupByEmail" in request.full_url:
                return Answer()
            raise failure[0]

        monkeypatch.setattr(slack.urllib.request, "urlopen", urlopen)
        return failure

    @pytest.mark.parametrize("code", [429, 503])
    def test_an_http_error_on_the_post_sends_nothing(self, post_fails, caplog, code):
        post_fails.append(
            urllib.error.HTTPError(
                f"{slack.SLACK_API}/chat.postMessage", code, "No", {"Retry-After": "30"}, None
            )
        )
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent(None)
        assert FakeSmtp.sent == []
        _no_address(caplog)

    @pytest.mark.parametrize(
        "error", [urllib.error.URLError(TimeoutError("timed out")), TimeoutError("timed out")]
    )
    def test_a_lost_answer_is_unconfirmed(self, post_fails, caplog, error):
        post_fails.append(error)
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent("slack", "U-DEE", unconfirmed=True)
        assert FakeSmtp.sent == []
        _no_address(caplog)


class TestEmail:
    def test_email_when_slack_is_off(self, world, monkeypatch, caplog):
        monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", None)
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent("email")
        assert "email_sent" in caplog.text
        _no_address(caplog)

    def test_neither_configured(self, world, monkeypatch):
        monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", None)
        monkeypatch.setattr(settings, "SMTP_HOST", "")
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent(None)

    def test_an_smtp_failure_is_not_sent(self, world, monkeypatch, caplog):
        monkeypatch.setattr(settings, "SLACK_BOT_TOKEN", None)

        def refuse(self, mail):
            raise OSError(f"refused {ADDRESS}")

        monkeypatch.setattr(FakeSmtp, "send_message", refuse)
        assert notify.send_one(MESSAGE, BLOCKS) == notify.Sent(None)
        _no_address(caplog)

    def test_send_still_logs_the_address_for_deliver(self, world, caplog):
        assert email_adapter.send(MESSAGE)
        assert ADDRESS in caplog.text


class TestOpenView:
    def test_views_open_with_the_trigger(self, world):
        calls, answers = world
        answers["views.open"] = {"ok": True}
        assert slack.open_view("trig-1", {"type": "modal"})
        assert calls[0][0] == "views.open"
        assert b'"trigger_id": "trig-1"' in calls[0][1]


class TestRespond:
    def test_refuses_a_url_that_is_not_slacks(self, monkeypatch):
        def never(*args, **kwargs):
            raise AssertionError("no request")

        monkeypatch.setattr(slack.urllib.request, "urlopen", never)
        assert not slack.respond("https://evil.example/hook", "x")
        assert not slack.respond("http://hooks.slack.com/x", "x")

    def test_posts_an_ephemeral_reply(self, monkeypatch):
        sent = []

        class Answer:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

        def urlopen(request, timeout):
            sent.append(request)
            return Answer()

        monkeypatch.setattr(slack.urllib.request, "urlopen", urlopen)
        assert slack.respond("https://hooks.slack.com/actions/T/1/x", "Noted.")
        assert b'"response_type": "ephemeral"' in sent[0].data
        assert b'"replace_original": false' in sent[0].data
