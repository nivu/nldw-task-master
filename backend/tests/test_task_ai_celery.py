"""Claude on tasks, the Celery wiring — spec 012 FR-AGT-AI-03, D14; contracts
§8.6; plan §13.7, §15.

`crm_ai.task_draft` and `crm_ai.task_verdict` go to the `crm-ai` queue
(`worker-crm-ai`, the one process with the key), take one id and keep no
result; `tasks.ai_sweep` runs on the default queue every 30 minutes.
"""

from __future__ import annotations

import inspect

from celery.schedules import crontab

from app.tasks import task_ai, task_jobs
from app.worker import CRM_AI_QUEUE, celery_app


class TestRouting:
    def test_the_jobs_go_to_crm_ai(self):
        router = celery_app.amqp.router
        assert router.route({}, "crm_ai.task_draft")["queue"].name == CRM_AI_QUEUE
        assert router.route({}, "crm_ai.task_verdict")["queue"].name == CRM_AI_QUEUE

    def test_the_sweep_stays_on_the_default_queue(self):
        assert celery_app.amqp.router.route({}, "tasks.ai_sweep")["queue"].name == "celery"


class TestRegistration:
    def test_registered(self):
        for name in ("crm_ai.task_draft", "crm_ai.task_verdict", "tasks.ai_sweep"):
            assert name in celery_app.tasks

    def test_no_result_is_kept_and_a_time_limit_is_set(self):
        for task in (task_ai.task_draft, task_ai.task_verdict):
            assert task.ignore_result is True
            assert (task.soft_time_limit, task.time_limit) == (150, 180)


class TestIdsOnly:
    """FR-AGT-AI-03 — an id, never text."""

    def test_one_id_each(self):
        assert list(inspect.signature(task_ai.task_draft.run).parameters) == ["draft_id"]
        assert list(inspect.signature(task_ai.task_verdict.run).parameters) == ["verdict_id"]
        assert list(inspect.signature(task_jobs.ai_sweep.run).parameters) == []


class TestBeat:
    def test_every_30_minutes(self):
        entry = celery_app.conf.beat_schedule["tasks-ai-sweep"]
        assert entry["task"] == "tasks.ai_sweep"
        assert entry["schedule"] == crontab(minute="*/30")

    def test_no_beat_entry_calls_claude_directly(self):
        tasks = {v["task"] for v in celery_app.conf.beat_schedule.values()}
        assert not tasks & {"crm_ai.task_draft", "crm_ai.task_verdict"}
