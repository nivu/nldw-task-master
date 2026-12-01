"""The agent's switches — spec 012 FR-AGT-ROLL-02, -03, D15; plan §12.4.1,
§12.10; `services/tasks/store.switches`, `PUT /admin/settings/{key}`.

A switch is on only when `app_settings` holds JSON `true`: a stored string,
any other value or a failed read is off (`store.switches` fails closed).
An admin sets one through the settings route (or `update_setting`), which
takes `true` or `false` only and audits the change.

Acceptance criteria (spec §13, S2):
- "With `tasks_agent_followups` off (the default) ... no task shows 'Agent
  follows up'" — TestSwitches (off unless JSON true), TestTheRoute.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from test_task_rollout import PeopleFake

from app.api.deps import CurrentUser, current_user
from app.domain.tasks import outcomes
from app.main import app
from app.services import settings_store
from app.services import supabase as db
from app.services.tasks import store

KEY = "tasks_agent_followups"


class TestSwitches:
    """D15 — `store.switches()`, fail closed."""

    @pytest.fixture
    def stored(self, monkeypatch):
        values: dict = {}
        monkeypatch.setattr(
            db,
            "list_settings",
            lambda: [{"key": k, "value": v, "description": ""} for k, v in values.items()],
        )
        settings_store.invalidate()
        yield values
        settings_store.invalidate()

    def test_json_true_is_on(self, stored):
        stored[KEY] = True
        assert store.switches() == outcomes.Switches(followups=True)

    @pytest.mark.parametrize("value", [False, "true", 1, "1", None])
    def test_anything_else_is_off(self, stored, value):
        stored[KEY] = value
        assert store.switches() == outcomes.OFF

    def test_a_missing_row_is_off(self, stored):
        assert store.switches() == outcomes.OFF

    def test_a_failed_read_is_off(self, monkeypatch):
        def broken():
            raise RuntimeError("database down")

        monkeypatch.setattr(db, "list_settings", broken)
        settings_store.invalidate()
        try:
            assert store.switches() == outcomes.OFF
        finally:
            settings_store.invalidate()


@pytest.fixture
def people(monkeypatch) -> PeopleFake:
    fake = PeopleFake()
    fake.settings[KEY] = False
    for name in ("get_profile", "insert_audit", "list_settings", "update_setting"):
        monkeypatch.setattr(db, name, getattr(fake, name))
    settings_store.invalidate()
    app.dependency_overrides[current_user] = lambda: CurrentUser(fake.profiles["u-admin"])
    yield fake
    app.dependency_overrides.pop(current_user, None)
    settings_store.invalidate()


def _put(value):
    return TestClient(app).put(f"/api/v1/admin/settings/{KEY}", json={"value": value})


class TestTheRoute:
    """FR-AGT-ROLL-03 — true or false only."""

    @pytest.mark.parametrize("value", [True, False])
    def test_true_and_false_are_saved(self, people, value):
        r = _put(value)
        assert r.status_code == 200, r.text
        assert people.settings[KEY] is value

    @pytest.mark.parametrize("value", ["true", 1, None, "yes", 0])
    def test_anything_else_is_refused(self, people, value):
        r = _put(value)
        assert (r.status_code, r.json()["detail"]) == (
            422,
            "tasks_agent_followups must be true or false.",
        )
        assert people.settings[KEY] is False

    def test_the_change_is_audited(self, people):
        _put(True)
        [entry] = [a for a in people.audit if a.get("action") == "setting.updated"]
        assert entry["target_id"] == KEY
        assert entry["after"] == {"key": KEY, "value": True}

    def test_every_switch_key_is_validated(self):
        assert outcomes.SWITCH_KEYS == (KEY,)
