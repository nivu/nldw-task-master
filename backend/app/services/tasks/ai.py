"""Claude on tasks, the one call — spec 012 FR-AGT-AI-03, -04, -06, -07, D14;
plan §13.4.2.

Worker only: run by `crm_ai.task_*` jobs on `worker-crm-ai`, the one process
with the key; nothing under `app/api` and not `domain/tasks/service.py`
imports it (pinned by a test). It mirrors `services/crm/ai.py`'s `_call`
with the tasks' own gate and usage log:

1. `ai_budget.gate()` before each attempt (switch, rates, budget);
2. the system prompt is `ai_rules.PROMPT_RULES` and the job's instruction;
   each part is one quoted <data> block with phone numbers removed;
3. one structured-output call through `services/crm/claude.py`;
4. one `task_ai_usage` row per attempt: tokens, estimated cost, outcome,
   never text; an attempt cut short by the job's time limit is recorded
   `timed_out` at its upper bound, as `claude._unanswered` counts a sent
   call with no answer;
5. the answer must match the output model and pass `check`; an invalid
   answer is asked again once.

No money or link masking (P17): the text returns only to people who
already see the task. Without a key the call is `ai_budget.Skipped` "Claude
is not set up yet." with no usage row; a timeout, a failed call or a second
invalid answer is `Failed` "Claude could not answer this time." Prompts and
answers live only in local variables; no exception raised here carries one.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Any, NamedTuple

from celery.exceptions import SoftTimeLimitExceeded
from pydantic import BaseModel, ValidationError

from app.domain.crm import ai_rules as crm_rules
from app.domain.tasks import ai_rules
from app.services.crm import claude
from app.services.tasks import ai_budget, store


class Failed(Exception):
    """Claude did not answer usefully; `sentence` is FR-AGT-AI-06's."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


class Answer(NamedTuple):
    data: BaseModel
    model: str


def call(
    job: str,
    output_model: type[BaseModel],
    instruction: str,
    parts: Sequence[tuple[str, str]],
    *,
    check: Callable[[BaseModel], Any] | None = None,
) -> Answer:
    """One answer for `job`, validated against `output_model` and `check`
    (a `ValueError` from it makes the answer invalid). `parts` are
    `(label, text)` pairs, each quoted as data."""
    system = f"{ai_rules.PROMPT_RULES}\n\n{instruction}"
    user = "\n\n".join(
        crm_rules.quote_untrusted(label, crm_rules.strip_phones(text)) for label, text in parts
    )
    schema = output_model.model_json_schema()

    for attempt in (1, 2):
        rates = ai_budget.gate()
        try:
            reply, failed = _ask(job, system, user, schema)
        except SoftTimeLimitExceeded:
            sent = json.dumps([system, user, schema], ensure_ascii=False).encode("utf-8")
            _usage(job, crm_rules.CRM_AI_MODEL, len(sent), claude.MAX_TOKENS, "timed_out", rates)
            raise
        if isinstance(failed, claude.NotConfigured):
            raise ai_budget.Skipped(ai_rules.NOT_SET_UP)
        if failed is not None:
            outcome = "timed_out" if isinstance(failed, claude.ClaudeTimeout) else "failed"
            _usage(
                job,
                crm_rules.CRM_AI_MODEL,
                failed.input_tokens,
                failed.output_tokens,
                outcome,
                rates,
            )
            raise Failed(ai_rules.FAILED)
        assert reply is not None
        output = _valid(output_model, reply.data, check)
        outcome = "ok" if output is not None else "invalid_output"
        _usage(job, reply.model, reply.input_tokens, reply.output_tokens, outcome, rates)
        if output is not None:
            return Answer(output, reply.model)
        if attempt == 2:
            raise Failed(ai_rules.FAILED)
    raise AssertionError("unreachable")


def _ask(
    job: str, system: str, user: str, schema: dict[str, Any]
) -> tuple[claude.Reply | None, claude.ClaudeError | None]:
    """One call: the reply, or the client's error (whose message names a
    status or an exception type only), returned rather than raised so no
    exception raised by the caller keeps it as its context."""
    try:
        reply = claude.messages(
            model=crm_rules.CRM_AI_MODEL,
            system=system,
            user=user,
            schema=schema,
            job=job,
            workspace="tasks",
        )
    except claude.ClaudeError as exc:
        return None, exc
    return reply, None


def _valid(
    output_model: type[BaseModel], data: Any, check: Callable[[BaseModel], Any] | None
) -> BaseModel | None:
    """The answer as the job's model, or None: a validation error's text
    repeats the answer, so it goes no further than here."""
    try:
        output = output_model.model_validate(data)
        if check is not None:
            check(output)
    except (ValidationError, ValueError):
        return None
    return output


def _usage(
    job: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    outcome: str,
    rates: tuple[Decimal, Decimal],
) -> None:
    # Stamped when the call ended, so it counts in the month it was made.
    store.insert_task_ai_usage(
        {
            "job": job,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": str(crm_rules.estimate_cost(input_tokens, output_tokens, *rates)),
            "outcome": outcome,
            "at": ai_budget._now().isoformat(),
        }
    )
