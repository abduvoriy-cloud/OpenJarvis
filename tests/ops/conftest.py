"""Isolated fixtures for Mission 13 Operations Center tests.

Every test uses temporary stores under ``tmp_path``; the real user's
``~/.openjarvis`` directory is never opened or modified.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from openjarvis.context import ContextEngine
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.store import LocalFactStore
from openjarvis.ops import OperationsCenter
from openjarvis.tasks.service import TaskService, build_default_tools
from openjarvis.tasks.store import TaskStore


@pytest.fixture
def env(tmp_path: Path):
    facts_path = tmp_path / "facts.jsonl"
    projects_path = tmp_path / "projects.json"
    task_db = tmp_path / "tasks.db"
    scheduler_db = tmp_path / "scheduler.db"
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    store = LocalFactStore(facts_path)
    project_store = ProjectStore(projects_path)
    engine = ContextEngine(
        store=store,
        projects=project_store,
        task_db_path=task_db,
    )
    task_store = TaskStore(task_db)
    service = TaskService(
        store=task_store,
        tools=build_default_tools([str(allowed)]),
        context_engine=engine,
        auto_recover=False,
    )
    center = OperationsCenter(
        context_engine=engine,
        task_service=service,
        scheduler_db_path=scheduler_db,
    )
    return SimpleNamespace(
        tmp_path=tmp_path,
        allowed=allowed,
        facts_path=facts_path,
        projects_path=projects_path,
        task_db=task_db,
        scheduler_db=scheduler_db,
        facts=store,
        project_store=project_store,
        engine=engine,
        task_store=task_store,
        service=service,
        center=center,
    )
