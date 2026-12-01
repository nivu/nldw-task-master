"""The tasks budget's gate — spec 012 FR-AGT-AI-04, -06, D14; plan §13.4.1.

Run before every Claude call on tasks, and by `POST /tasks/{id}/draft-outcome`
before it queues one, so a refusal is said at once (FR-AGT-AI-04). In order:
`tasks_ai` must be on; the price rates shared with the CRM
(`CRM_AI_*_USD_PER_MTOK`, S3-R3) must be set; and this Asia/Kolkata month's
spend in `task_ai_usage` must be under `tasks_ai_budget_usd`. Each refusal is
`Skipped` with the sentence people see.

Imports no Claude client: the API loads this module (S3-R5).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.config import settings
from app.domain.crm import ai_rules as crm_rules
from app.domain.tasks import ai_rules
from app.services import settings_store
from app.services.tasks import store


class Skipped(Exception):
    """Claude was not asked, for the reason in `sentence`."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


def _now() -> datetime:
    """The clock; tests fix it."""
    return datetime.now(UTC)


def gate() -> tuple[Decimal, Decimal]:
    """The rates `(input, output)` when a call may be made, else `Skipped`."""
    if not store.switches().ai:
        raise Skipped(ai_rules.AI_OFF)
    rates = crm_rules.rates(settings.CRM_AI_INPUT_USD_PER_MTOK, settings.CRM_AI_OUTPUT_USD_PER_MTOK)
    if rates is None:
        raise Skipped(ai_rules.RATES_UNSET)
    spend = Decimal(str(store.task_ai_spend(crm_rules.ist_month_start(_now()))["total_usd"]))
    budget = ai_rules.budget_of(settings_store.get("tasks_ai_budget_usd", "0"))
    if spend >= budget:
        raise Skipped(ai_rules.BUDGET_SPENT)
    return rates
