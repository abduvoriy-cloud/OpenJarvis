"""Shared helpers for Mission 13 tests (real Mission 11/12 workflows only)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def remember(
    env: Any,
    text: str,
    *,
    category: str = "",
    project: str = "",
    provenance: str = "user_provided",
    meta: dict[str, Any] | None = None,
):
    outcome = env.engine.remember(
        text,
        category=category,
        project=project,
        provenance=provenance,
        meta=meta,
    )
    assert outcome.record is not None
    return outcome


def register_project(env: Any, slug: str, name: str = "") -> None:
    env.project_store.add(slug, name=name or slug.title())


def write_plan_data(target: Path, action_id: str = "a1", content: str = "draft body") -> dict:
    return {
        "actions": [
            {
                "action_id": action_id,
                "tool": "file_write",
                "arguments": {"path": str(target), "content": content},
                "description": f"write {target.name}",
            }
        ]
    }


def plan_pending(
    env: Any,
    task_id: str,
    *,
    project: str = "",
    target_name: str = "pending.txt",
    goal: str = "Write pending file",
    context: bool = True,
) -> dict:
    target = env.allowed / target_name
    planned = env.service.plan(
        goal,
        task_id=task_id,
        project=project,
        plan_data=write_plan_data(target),
        context=env.engine if context else None,
    )
    assert planned["state"] == "APPROVAL_REQUIRED"
    assert not target.exists()
    return planned


def plan_low(env: Any, task_id: str, *, project: str = "", expression: str = "2+2") -> dict:
    return env.service.plan(
        f"calculate {expression}",
        task_id=task_id,
        project=project,
        context=env.engine,
    )


def complete_verified_task(env: Any, task_id: str = "done-1", *, project: str = "alpha") -> dict:
    planned = plan_low(env, task_id, project=project, expression="6*7")
    done = env.service.run_task(task_id)
    assert done["state"] == "COMPLETED"
    assert done["summary"]["verification_status"] == "verified"
    assert done["receipts"]
    return done


def fail_task(env: Any, task_id: str = "failed-1", *, project: str = "alpha") -> dict:
    missing = env.allowed / f"missing-{task_id}.txt"
    plan_data = {
        "actions": [
            {
                "action_id": "a1",
                "tool": "file_read",
                "arguments": {"path": str(missing)},
                "description": "read a missing file",
            }
        ]
    }
    planned = env.service.plan(
        "read missing file", task_id=task_id, project=project, plan_data=plan_data
    )
    if planned["state"] == "APPROVAL_REQUIRED":
        env.service.approve(task_id, action_id="a1", reason="approved for failure test")
    done = env.service.run_task(task_id)
    assert done["state"] == "FAILED"
    assert not missing.exists()
    return done


def partial_dependency_task(
    env: Any, task_id: str = "partial-1", *, project: str = "alpha"
) -> dict:
    target = env.allowed / "blocked.txt"
    planned = env.service.plan(
        "partially complete with dependency",
        task_id=task_id,
        project=project,
        plan_data={
            "actions": [
                {
                    "action_id": "calc",
                    "tool": "calculator",
                    "arguments": {"expression": "3*3"},
                },
                {
                    "action_id": "write",
                    "tool": "file_write",
                    "arguments": {"path": str(target), "content": "no"},
                },
                {
                    "action_id": "after",
                    "tool": "think",
                    "arguments": {"thought": "depends on write"},
                    "depends_on": ["write"],
                },
            ]
        },
    )
    assert planned["state"] == "APPROVAL_REQUIRED"
    env.service.approve(task_id, action_id="write", approved=False, reason="not now")
    done = env.service.run_task(task_id)
    assert done["state"] == "PARTIALLY_COMPLETED"
    assert not target.exists()
    return done
