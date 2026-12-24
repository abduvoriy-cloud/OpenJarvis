"""Guards for the phase-3 execution docs.

`docs/user-guide/tools.md` and `docs/user-guide/system-access.md` now describe a
write lifecycle (`dry_run`, `backup`, read-back) and unified operation receipts.
A doc that names a flag the tool does not accept is worse than no doc: the user
writes it, the model echoes it, and the tool ignores it silently. These checks
pin the prose to the real schema and the real receipt fields, not to a copy of
the prose.
"""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DOC = ROOT / "docs" / "user-guide" / "tools.md"
ACCESS_DOC = ROOT / "docs" / "user-guide" / "system-access.md"


@pytest.fixture(scope="module")
def tools_text() -> str:
    return TOOLS_DOC.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def access_text() -> str:
    return ACCESS_DOC.read_text(encoding="utf-8")


def _schema_properties(tool) -> set[str]:
    parameters = tool.spec.parameters or {}
    properties = parameters.get("properties")
    assert isinstance(properties, dict) and properties
    return set(properties)


def test_documented_write_flags_exist_on_both_write_tools(tools_text: str) -> None:
    from openjarvis.tools.apply_patch import ApplyPatchTool
    from openjarvis.tools.file_write import FileWriteTool

    for name in ("dry_run", "backup"):
        assert f"`{name}`" in tools_text, f"tools.md never mentions {name}"

    for tool in (FileWriteTool(allowed_dirs=[str(ROOT)]), ApplyPatchTool()):
        documented = _schema_properties(tool)
        for flag in ("dry_run", "backup"):
            assert flag in documented, (
                f"{tool.spec.name} does not accept the documented '{flag}'"
            )


def test_documented_receipt_fields_exist(tools_text: str) -> None:
    from openjarvis.core.execution import OperationReceipt

    receipt = OperationReceipt(
        contract_id="openjarvis.execution.v1",
        operation_id="op",
        parent_task_id="task",
        project="alpha",
        operation_type="filesystem_write",
        requested_action="file_write a.txt",
        execution_status="succeeded",
        verification_status="not_verified",
        verification_receipt_id="",
        timestamp=0.0,
        responsible="tool:file_write",
        tool_call_id="call",
    )
    payload = receipt.to_dict()
    documented_names = {field.name for field in fields(OperationReceipt)}

    # The keys the doc table promises are the keys a surface can read.
    for key in ("execution_status", "verification_status", "requested_action"):
        assert key in payload
        assert f"`{key}`" in tools_text
        assert key in documented_names
    # ``type`` is the serialized name for ``operation_type``; the doc must use
    # the name the JSON actually carries.
    assert "`type`" in tools_text
    assert payload["type"] == "filesystem_write"


def test_preview_is_documented_as_unverified_and_unwritten(
    tools_text: str, access_text: str
) -> None:
    """The doc must not promise that a preview is verified or that it writes."""
    assert "not_verified" in tools_text
    assert "no output reference" in tools_text
    assert "Nothing is written" in access_text

    # And the claim matches the code: a preview summary says so itself.
    from openjarvis.tools._diff_preview import preview_result

    summary, metadata = preview_result(
        label="a.txt", before="old\n", after="new\n", would_create=False
    )
    assert "nothing was written" in summary
    assert metadata["preview"] is True
    assert metadata["would_change"] is True


def test_browser_boundary_is_documented_truthfully(access_text: str) -> None:
    from openjarvis.tools.browser import browser_capability

    report = browser_capability()
    assert report["simulated"] is False
    assert "simulated" in access_text
    assert "uv sync --extra browser" in access_text
    if not report["available"]:
        # The doc explains the absence rather than implying browser support.
        assert "When Playwright is absent" in access_text
