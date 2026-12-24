"""Shared fixtures for Mission 12 personal-context tests.

Every test runs against isolated temporary stores; the real user's
``~/.openjarvis`` directory is never opened.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from openjarvis.context import ContextEngine
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.store import LocalFactStore
from openjarvis.tasks.service import TaskService, build_default_tools
from openjarvis.tasks.store import TaskStore


@pytest.fixture
def ctx(tmp_path: Path):
    """Isolated ContextEngine over real fact/project/task stores."""
    facts = tmp_path / "facts.jsonl"
    projects = tmp_path / "projects.json"
    tasks_db = tmp_path / "tasks.db"
    store = LocalFactStore(facts)
    project_store = ProjectStore(projects)
    engine = ContextEngine(
        store=store,
        projects=project_store,
        task_db_path=tasks_db,
    )
    return SimpleNamespace(
        engine=engine,
        store=store,
        projects=project_store,
        task_db_path=tasks_db,
        facts_path=facts,
        projects_path=projects,
        tmp_path=tmp_path,
    )


@pytest.fixture
def svc_factory(ctx):
    """Build a real TaskService wired to the isolated context engine."""

    def factory(*, project: str = "", with_context: bool = True) -> TaskService:
        task_store = TaskStore(str(ctx.task_db_path))
        return TaskService(
            store=task_store,
            tools=build_default_tools([]),
            project=project,
            context_engine=ctx.engine if with_context else None,
        )

    return factory
