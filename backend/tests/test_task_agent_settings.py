"""The agent's switches — spec 012 FR-AGT-ROLL-02, -03, D15; plan §12.4.1,
§12.10; `services/tasks/store.switches`, `PUT /admin/settings/{key}`.

A switch is on only when `app_settings` holds JSON `true`: a stored string,
any other value or a failed read is off (`store.switches` fails closed).
An admin sets one through the settings route (or `update_setting`), which
takes `true` or `false` only and audits the change.

S3 adds `tasks_ai`, read and validated the same way, and the budget
`tasks_ai_budget_usd`, an amount of US dollars from 0 to 10000 stored as text
with two decimals (FR-AGT-AI-04). S4 adds `tasks_agent_approvals`, read and
validated the same way (FR-AGT-ROLL-03).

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

    def test_tasks_ai_is_read_the_same_way(self, stored):
        # 012 S3 (plan §13.2): `tasks_ai`, off unless JSON true.
        stored["tasks_ai"] = True
        assert store.switches() == outcomes.Switches(ai=True)
        stored["tasks_ai"] = "true"
        settings_store.invalidate()
        assert store.switches() == outcomes.OFF

    def test_tasks_agent_approvals_is_read_the_same_way(self, stored):
        # 012 S4 (plan §14.3): `tasks_agent_approvals`, off unless JSON true.
        stored["tasks_agent_approvals"] = True
        assert store.switches() == outcomes.Switches(approvals=True)
        stored["tasks_agent_approvals"] = "true"
        settings_store.invalidate()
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
        # 012 S3 adds `tasks_ai` (plan §13.9); S4 `tasks_agent_approvals`.
        assert outcomes.SWITCH_KEYS == (KEY, "tasks_ai", "tasks_agent_approvals")


class TestTheBudget:
    """FR-AGT-AI-04, FR-AGT-ROLL-03 — `tasks_ai_budget_usd`."""

    BUDGET = "tasks_ai_budget_usd"

    @pytest.fixture
    def budget(self, people):
        people.settings[self.BUDGET] = "25.00"
        return people

    def _put(self, value):
        return TestClient(app).put(f"/api/v1/admin/settings/{self.BUDGET}", json={"value": value})

    @pytest.mark.parametrize(
        ("value", "stored"), [(25, "25.00"), ("25.5", "25.50"), (0, "0.00"), (10000, "10000.00")]
    )
    def test_an_amount_is_saved_as_text(self, budget, value, stored):
        r = self._put(value)
        assert (r.status_code, r.json()["value"]) == (200, stored), r.text
        assert budget.settings[self.BUDGET] == stored

    @pytest.mark.parametrize("value", [-1, 10001, True, "abc"])
    def test_anything_else_is_refused(self, budget, value):
        r = self._put(value)
        assert (r.status_code, r.json()["detail"]) == (
            422,
            "tasks_ai_budget_usd must be an amount of US dollars from 0 to 10000.",
        )
        assert budget.settings[self.BUDGET] == "25.00"

    def test_the_change_is_audited(self, budget):
        self._put(30)
        [entry] = [a for a in budget.audit if a.get("action") == "setting.updated"]
        assert entry["after"] == {"key": self.BUDGET, "value": "30.00"}


class TestTheAiSwitch:
    """FR-AGT-ROLL-03 — `tasks_ai` takes true or false only."""

    @pytest.fixture
    def switch(self, people):
        people.settings["tasks_ai"] = False
        return people

    def test_true_is_saved(self, switch):
        r = TestClient(app).put("/api/v1/admin/settings/tasks_ai", json={"value": True})
        assert r.status_code == 200, r.text
        assert switch.settings["tasks_ai"] is True

    @pytest.mark.parametrize("value", ["true", 1, None])
    def test_anything_else_is_refused(self, switch, value):
        r = TestClient(app).put("/api/v1/admin/settings/tasks_ai", json={"value": value})
        assert (r.status_code, r.json()["detail"]) == (422, "tasks_ai must be true or false.")


class TestTheApprovalsSwitch:
    """FR-AGT-ROLL-03 — `tasks_agent_approvals` takes true or false only."""

    APPROVALS = "tasks_agent_approvals"

    @pytest.fixture
    def switch(self, people):
        people.settings[self.APPROVALS] = False
        return people

    def _put(self, value):
        return TestClient(app).put(
            f"/api/v1/admin/settings/{self.APPROVALS}", json={"value": value}
        )

    @pytest.mark.parametrize("value", [True, False])
    def test_true_and_false_are_saved(self, switch, value):
        r = self._put(value)
        assert r.status_code == 200, r.text
        assert switch.settings[self.APPROVALS] is value

    @pytest.mark.parametrize("value", ["true", 1, None])
    def test_anything_else_is_refused(self, switch, value):
        r = self._put(value)
        assert (r.status_code, r.json()["detail"]) == (
            422,
            "tasks_agent_approvals must be true or false.",
        )
        assert switch.settings[self.APPROVALS] is False

    def test_the_change_is_audited(self, switch):
        self._put(True)
        [entry] = [a for a in switch.audit if a.get("action") == "setting.updated"]
        assert entry["after"] == {"key": self.APPROVALS, "value": True}
