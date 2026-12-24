"""Isolated fixtures for Mission 14 Personal Goals tests.

Every test uses temporary stores under ``tmp_path``; the real user's
``~/.openjarvis`` directory is never opened or modified.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from openjarvis.context import ContextEngine
from openjarvis.goals import GoalService, GoalStore
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.store import LocalFactStore
from openjarvis.tasks.service import TaskService, build_default_tools
from openjarvis.tasks.store import TaskStore


class Clock:
    def __init__(self, value: float = 1_800_000_000.0) -> None:
        self.value = float(value)

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> float:
        self.value += float(seconds)
        return self.value


@pytest.fixture
def env(tmp_path: Path):
    facts_path = tmp_path / "facts.jsonl"
    projects_path = tmp_path / "projects.json"
    task_db = tmp_path / "tasks.db"
    goals_path = tmp_path / "goals.json"
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    fact_store = LocalFactStore(facts_path)
    project_store = ProjectStore(projects_path)
    engine = ContextEngine(
        store=fact_store,
        projects=project_store,
        task_db_path=task_db,
    )
    task_store = TaskStore(task_db)
    task_service = TaskService(
        store=task_store,
        tools=build_default_tools([str(allowed)]),
        context_engine=engine,
        auto_recover=False,
    )
    clock = Clock()
    service = GoalService(
        store=GoalStore(goals_path),
        task_service=task_service,
        context_engine=engine,
        now=clock,
    )

    def make_goal(title: str = "Ship the goal engine", **kwargs):
        return service.create_goal(title=title, **kwargs)

    def verified_task(expression: str = "6 * 7", *, project: str = "demo", task_id=None):
        planned = task_service.plan(
            f"calculate {expression}",
            task_id=task_id,
            plan_data={
                "actions": [
                    {
                        "action_id": "a1",
                        "tool": "calculator",
                        "arguments": {"expression": expression},
                    }
                ]
            },
            project=project,
        )
        return task_service.run_task(planned["task_id"])

    def pending_task(*, project: str = "demo", task_id=None, target: Path | None = None):
        path = target or (allowed / "approval.txt")
        return task_service.plan(
            "write a file that needs approval",
            task_id=task_id,
            plan_data={
                "actions": [
                    {
                        "action_id": "a1",
                        "tool": "file_write",
                        "arguments": {"path": str(path), "content": "hello"},
                    }
                ]
            },
            project=project,
        )

    return SimpleNamespace(
        tmp_path=tmp_path,
        allowed=allowed,
        facts_path=facts_path,
        projects_path=projects_path,
        task_db=task_db,
        goals_path=goals_path,
        facts=fact_store,
        project_store=project_store,
        engine=engine,
        task_store=task_store,
        task_service=task_service,
        store=service.store,
        service=service,
        clock=clock,
        make_goal=make_goal,
        verified_task=verified_task,
        pending_task=pending_task,
    )
