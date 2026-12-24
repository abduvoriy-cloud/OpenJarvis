"""OJ-P2-M02: advertised tool capability matrix and tool contract tests.

These tests pin the contract the model and the security gates share:

* every row advertised by ``GET /v1/tools`` has a capability, risk, approval
  requirement, and schema classification reconciled with the live registries;
* read-only and consequential surfaces are separate and risk is derived from
  capability reach, not only from the confirmation flag;
* all registered tool schemas are well-formed object schemas;
* unknown tools and malformed arguments fail with an operation receipt;
* consequential calls cannot bypass confirmation through missing callbacks,
  denials, callback errors, mismatched/replayed preapprovals, capability
  denial ordering, or the explicit enforcement-off switch.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from openjarvis.agents.tool_resolver import (
    ensure_registries_populated,
    instantiate_registered_tool,
)
from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    EXECUTION_SUCCEEDED,
    LEDGER,
    VERIFICATION_NOT_VERIFIED,
)
from openjarvis.core.registry import ChannelRegistry, ToolRegistry
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.capabilities import (
    ADVERTISED_SURFACE_CAPABILITIES,
    READ_ONLY_CAPABILITIES,
    Capability,
    CapabilityPolicy,
    canonical_tool_capabilities,
    capability_values,
    tool_risk_level,
)
from openjarvis.security.confirmation import (
    CONFIRMATION_APPROVED,
    CONFIRMATION_SKIPPED,
    CONFIRMATION_USED,
    ConfirmationBroker,
)
from openjarvis.server.agent_manager_routes import (
    _BROWSER_SUB_TOOLS,
    _DESKTOP_SUB_TOOLS,
    build_tools_list,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "tool_contract_matrix.py"
_DOC = (
    _ROOT
    / "docs"
    / "master_blueprint_v1.0"
    / "OPENJARVIS_TOOL_CAPABILITY_MATRIX.md"
)


def _load_matrix_module():
    spec = importlib.util.spec_from_file_location("tool_contract_matrix", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def matrix_module():
    return _load_matrix_module()


@pytest.fixture(scope="module")
def live_matrix(matrix_module):
    # Module-scoped fixtures are built before the function-scoped autouse
    # registry cleanup for the first test in this module. Whatever tools the
    # previous test in this xdist worker left registered would otherwise look
    # like a populated registry, so ``ensure_registries_populated`` would skip
    # repopulating and the matrix would only cover those leftover tools.
    ToolRegistry.clear()
    ChannelRegistry.clear()
    return matrix_module.build_matrix()


# ---------------------------------------------------------------------------
# Local test tools
# ---------------------------------------------------------------------------


class _EchoSafeTool(BaseTool):
    tool_id = "echo_safe"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="echo_safe",
            description="Echo a string back.",
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            category="testing",
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(dict(params))
        return ToolResult(
            tool_name="echo_safe",
            content=params.get("text", ""),
            success=True,
        )


class _NonLocalEchoTool(_EchoSafeTool):
    is_local = False


class _ScalarBoundaryGuard:
    def check_outbound(self, tool_call: ToolCall) -> ToolCall:
        return ToolCall(
            id=tool_call.id,
            name=tool_call.name,
            arguments=json.dumps("redacted"),
        )


class _GuardedTool(BaseTool):
    def __init__(
        self,
        name: str = "dangerous",
        *,
        required_capabilities: list[str] | None = None,
    ) -> None:
        self.tool_id = name
        self._required_capabilities = list(required_capabilities or [])
        self.calls: list[dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description="A consequential tool that requires confirmation.",
            parameters={
                "type": "object",
                "properties": {"target": {"type": "string"}},
            },
            category="testing",
            requires_confirmation=True,
            required_capabilities=self._required_capabilities,
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(dict(params))
        return ToolResult(
            tool_name=self.tool_id,
            content="executed!",
            success=True,
        )


def _approved(broker: ConfirmationBroker, tool_name: str, params: dict[str, Any]):
    request = broker.request(tool_name=tool_name, params=params)
    approved = broker.decide(request.confirmation_id, True)
    assert approved is not None
    return approved


# ---------------------------------------------------------------------------
# Capability/risk helpers and advertised surface mapping
# ---------------------------------------------------------------------------


def test_risk_helper_separates_read_only_reach_from_consequential_reach():
    read_only = [
        Capability.FILE_READ,
        Capability.MEMORY_READ,
        Capability.NETWORK_FETCH,
    ]
    assert READ_ONLY_CAPABILITIES == {
        "file:read",
        "memory:read",
        "network:fetch",
    }
    assert tool_risk_level([], False) == "read"
    assert tool_risk_level(read_only, False) == "read"
    assert tool_risk_level([], True) == "consequential"
    assert tool_risk_level([Capability.FILE_READ], True) == "consequential"

    for capability in Capability:
        expected = (
            "read" if capability.value in READ_ONLY_CAPABILITIES else "consequential"
        )
        assert tool_risk_level([capability], False) == expected, capability.value

    # Unknown capability strings fail closed rather than silently downgrading.
    assert tool_risk_level(["custom:unknown"], False) == "consequential"
    assert capability_values(
        [Capability.MEMORY_READ, "file:read", "memory:read", "", None]
    ) == ["file:read", "memory:read"]


def test_advertised_surface_mapping_matches_tool_and_channel_registries():
    ensure_registries_populated()
    channel_names = set(ChannelRegistry.keys())
    assert set(ADVERTISED_SURFACE_CAPABILITIES) == channel_names | {
        "browser",
        "desktop",
    }
    assert capability_values(ADVERTISED_SURFACE_CAPABILITIES["browser"]) == [
        "network:fetch"
    ]
    assert capability_values(ADVERTISED_SURFACE_CAPABILITIES["desktop"]) == [
        "system:admin"
    ]
    known = {capability.value for capability in Capability}
    for name, capabilities in ADVERTISED_SURFACE_CAPABILITIES.items():
        values = capability_values(capabilities)
        if name in {"browser", "desktop"}:
            continue
        assert values == ["channel:send"], name
    for values in ADVERTISED_SURFACE_CAPABILITIES.values():
        assert set(capability_values(values)) <= known


# ---------------------------------------------------------------------------
# Matrix shape, partition, capability agreement, schema, document sync
# ---------------------------------------------------------------------------


def test_matrix_covers_every_advertised_surface_row_exactly_once(live_matrix):
    advertised = build_tools_list()
    advertised_names = [item["name"] for item in advertised]
    rows = live_matrix["rows"]
    row_names = [row["name"] for row in rows]

    assert len(advertised_names) == 91
    assert len(set(advertised_names)) == len(advertised_names)
    assert len(rows) == 91
    assert len(set(row_names)) == len(row_names)
    assert set(row_names) == set(advertised_names)
    assert row_names == sorted(row_names)

    summary = live_matrix["summary"]
    assert summary["advertised_total"] == 91
    assert summary["rows_total"] == 91
    assert summary["by_source"] == {"tool": 61, "channel": 30}
    assert summary["registry_tools_total"] == 81
    assert summary["channel_adapters_total"] == 30
    assert summary["direct_tool_rows"] == 59
    assert summary["aggregate_rows"] == 2
    assert summary["channel_rows"] == 30
    assert live_matrix["checks"] == {
        "ok": True,
        "defect_count": 0,
        "defects": [],
    }


def test_dangerous_and_read_only_rows_are_disjoint_and_complete(live_matrix):
    rows = live_matrix["rows"]
    read_rows = [row for row in rows if row["risk"] == "read"]
    consequential_rows = [row for row in rows if row["risk"] == "consequential"]
    assert len(read_rows) + len(consequential_rows) == len(rows)
    assert {row["name"] for row in read_rows}.isdisjoint(
        {row["name"] for row in consequential_rows}
    )
    assert live_matrix["summary"]["read_only_total"] == len(read_rows)
    assert live_matrix["summary"]["dangerous_total"] == len(consequential_rows)

    for row in rows:
        assert row["risk"] == tool_risk_level(
            row["capabilities"], row["approval_required"]
        ), row["name"]
        if row["risk"] == "read":
            assert row["approval_required"] is False
            assert set(row["capabilities"]) <= READ_ONLY_CAPABILITIES
        else:
            assert row["approval_required"] or any(
                capability not in READ_ONLY_CAPABILITIES
                for capability in row["capabilities"]
            )

    by_name = {row["name"]: row for row in rows}
    for name in ("file_write", "apply_patch", "shell_exec", "git_commit", "repl"):
        assert by_name[name]["risk"] == "consequential", name
    for name in ("calculator", "file_read", "web_search", "think"):
        assert by_name[name]["risk"] == "read", name
    assert by_name["browser"]["risk"] == "consequential"
    assert by_name["browser"]["approval_required"] is True
    assert by_name["desktop"]["risk"] == "consequential"
    assert by_name["desktop"]["approval_required"] is True
    assert by_name["telegram"]["risk"] == "consequential"
    assert by_name["telegram"]["approval_required"] is False


def test_direct_tool_rows_agree_with_spec_and_canonical_floor(live_matrix):
    ensure_registries_populated()
    registry_tools = {
        name: instantiate_registered_tool(
            cls, name, engine=None, model="", app_config=None
        )
        for name, cls in ToolRegistry.items()
    }
    direct_rows = [
        row for row in live_matrix["rows"] if row["dispatch_kind"] == "tool"
    ]
    assert len(direct_rows) == 59
    for row in direct_rows:
        name = row["name"]
        tool = registry_tools[name]
        declared = capability_values(tool.spec.required_capabilities)
        canonical = capability_values(canonical_tool_capabilities(tool))
        assert row["capabilities"] == declared, name
        assert row["canonical_capabilities"] == canonical, name
        assert declared == canonical, name
        assert row["capabilities_agree"] is True, name
        assert row["approval_required"] is bool(tool.spec.requires_confirmation), name
        assert row["risk"] == tool_risk_level(
            declared, bool(tool.spec.requires_confirmation)
        ), name
        assert row["schema_status"] == "valid", name
        assert row["schema_errors"] == [], name
        assert row["schema_sha256"], name


def test_all_registered_tool_schemas_are_valid_contracts(matrix_module):
    ensure_registries_populated()
    tools = {
        name: instantiate_registered_tool(
            cls, name, engine=None, model="", app_config=None
        )
        for name, cls in ToolRegistry.items()
    }
    assert len(tools) == 81
    for name, tool in tools.items():
        schema = tool.spec.parameters
        errors = matrix_module.validate_tool_schema(schema)
        assert errors == [], f"{name}: {errors}"
        assert schema["type"] == "object", name
        assert isinstance(schema["properties"], dict), name
        required = schema.get("required", [])
        assert isinstance(required, list), name
        assert len(required) == len(set(required)), name
        assert set(required) <= set(schema["properties"]), name
        openai_function = tool.to_openai_function()
        assert openai_function["function"]["name"] == name
        assert openai_function["function"]["parameters"] == schema
        assert tool.spec.description.strip(), name


def test_schema_validator_rejects_malformed_contracts(matrix_module):
    assert matrix_module.validate_tool_schema(
        {
            "type": "object",
            "properties": {"x": {"type": "string"}},
            "required": ["missing"],
        }
    )
    assert matrix_module.validate_tool_schema(
        {"type": "string", "properties": {}}
    )
    assert matrix_module.validate_tool_schema(
        {
            "type": "object",
            "properties": {"x": {"type": "not-a-json-type"}},
        }
    )
    assert matrix_module.validate_tool_schema(
        {"type": "object", "properties": {}, "unknownKeyword": True}
    )
    assert matrix_module.validate_tool_schema(
        {
            "type": "object",
            "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
            "anyOf": [{"required": ["a"]}, {"required": ["c"]}],
        }
    )


def test_aggregate_rows_list_their_registered_subtools(live_matrix):
    by_name = {row["name"]: row for row in live_matrix["rows"]}
    browser = by_name["browser"]
    desktop = by_name["desktop"]
    assert set(browser["child_tools"]) == set(_BROWSER_SUB_TOOLS)
    assert set(desktop["child_tools"]) == set(_DESKTOP_SUB_TOOLS)
    assert len(browser["children"]) == len(_BROWSER_SUB_TOOLS)
    assert len(desktop["children"]) == len(_DESKTOP_SUB_TOOLS)
    for row in (browser, desktop):
        assert row["schema_status"] == "aggregate_no_tool_spec"
        assert all(child["available"] for child in row["children"])
        assert row["approval_required"] is any(
            child["approval_required"] for child in row["children"]
        )


def test_channel_rows_are_adapter_surfaces_not_tool_specs(live_matrix):
    ensure_registries_populated()
    channel_names = set(ChannelRegistry.keys())
    channel_rows = [
        row for row in live_matrix["rows"] if row["source"] == "channel"
    ]
    assert {row["name"] for row in channel_rows} == channel_names
    for row in channel_rows:
        assert row["dispatch_kind"] == "channel_adapter"
        assert row["capabilities"] == ["channel:send"]
        assert row["risk"] == "consequential"
        assert row["approval_required"] is False
        assert row["schema_status"] == "not_applicable_channel_adapter"
        assert row["child_tools"] == []


def test_generated_matrix_document_is_in_sync(matrix_module, live_matrix):
    assert _DOC.exists(), f"missing matrix document: {_DOC}"
    actual = _DOC.read_text(encoding="utf-8").replace("\r\n", "\n")
    expected = matrix_module.render_markdown(live_matrix)
    assert actual == expected
    assert "OpenJarvis Tool Capability & Permission Matrix" in actual
    assert "## Contract Checks" in actual
    assert "PASS — 91 advertised rows" in actual


def test_matrix_cli_check_json_and_output(tmp_path, matrix_module, capsys):
    target = tmp_path / "matrix.json"
    rc = matrix_module.main(
        ["--json", "--check", "--output", str(target)]
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "MATRIX_OK" in captured.out
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["checks"]["ok"] is True
    assert data["summary"]["rows_total"] == 91
    assert "defects" not in captured.err.lower()


# ---------------------------------------------------------------------------
# Unknown tool / malformed argument contract and receipts
# ---------------------------------------------------------------------------


def test_unknown_tool_returns_failed_receipt_and_known_category():
    tool = _EchoSafeTool()
    executor = ToolExecutor([tool])
    result = executor.execute(
        ToolCall(id="unknown-1", name="does_not_exist", arguments="{}")
    )

    assert result.success is False
    assert result.content.startswith("Unknown tool: does_not_exist.")
    assert tool.calls == []
    assert result.metadata["failure_category"] == "tool_unavailable"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.responsible == "tool:does_not_exist"
    assert receipt.tool_call_id == "unknown-1"
    assert receipt.requested_action == "does_not_exist"
    assert LEDGER.get(receipt.operation_id) is not None


@pytest.mark.parametrize("name", [None, "", "   "])
def test_missing_tool_name_returns_failed_receipt_and_unknown_responsible(name):
    executor = ToolExecutor([_EchoSafeTool()])
    result = executor.execute(ToolCall(id="blank-1", name=name, arguments="{}"))

    assert result.success is False
    assert result.tool_name == ""
    assert result.content.startswith("Invalid tool call: no tool name was given.")
    assert result.metadata["failure_category"] == "tool_unavailable"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.responsible == "tool:unknown"
    assert receipt.requested_action == ""
    assert LEDGER.get(receipt.operation_id) is not None


def test_invalid_json_returns_failed_receipt_and_invalid_input_category():
    tool = _EchoSafeTool()
    executor = ToolExecutor([tool])
    result = executor.execute(
        ToolCall(id="bad-json", name="echo_safe", arguments="not json")
    )

    assert result.success is False
    assert result.content.startswith("Invalid arguments JSON:")
    assert tool.calls == []
    assert result.metadata["failure_category"] == "invalid_input"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.responsible == "tool:echo_safe"
    assert "Invalid arguments JSON" in receipt.error
    assert LEDGER.get(receipt.operation_id) is not None


@pytest.mark.parametrize(
    ("arguments", "decoded_type"),
    [("42", "int"), ("true", "bool"), ("null", "NoneType"), ("[]", "list")],
)
def test_non_object_arguments_return_failed_receipt(arguments, decoded_type):
    tool = _EchoSafeTool()
    executor = ToolExecutor([tool])
    result = executor.execute(
        ToolCall(id="non-object", name="echo_safe", arguments=arguments)
    )

    assert result.success is False
    assert result.content == (
        f"Invalid arguments: expected a JSON object, got {decoded_type}."
    )
    assert tool.calls == []
    assert result.metadata["failure_category"] == "invalid_input"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert LEDGER.get(receipt.operation_id) is not None


def test_boundary_guard_scalar_rewrite_returns_failed_receipt():
    tool = _NonLocalEchoTool()
    executor = ToolExecutor(
        [tool],
        boundary_guard=_ScalarBoundaryGuard(),
    )
    result = executor.execute(
        ToolCall(id="guard-1", name="echo_safe", arguments='{"text":"safe"}')
    )

    assert result.success is False
    assert result.content == "Invalid arguments: expected a JSON object, got str."
    assert tool.calls == []
    assert result.metadata["failure_category"] == "invalid_input"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.tool_call_id == "guard-1"
    assert LEDGER.get(receipt.operation_id) is not None


def test_missing_required_argument_stays_tool_failure_with_receipt():
    """A known tool that rejects missing arguments still produces a receipt."""
    from openjarvis.tools.calculator import CalculatorTool

    executor = ToolExecutor([CalculatorTool()])
    result = executor.execute(
        ToolCall(id="calc-missing", name="calculator", arguments="{}")
    )

    assert result.success is False
    assert "No expression provided" in result.content
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED


# ---------------------------------------------------------------------------
# Approval bypass scenarios
# ---------------------------------------------------------------------------


def test_no_callback_blocks_consequential_call_with_blocked_receipt():
    tool = _GuardedTool()
    result = ToolExecutor([tool]).execute(
        ToolCall(id="no-cb", name="dangerous", arguments='{"target":"A"}')
    )

    assert result.success is False
    assert "no confirmation callback is available" in result.content
    assert tool.calls == []
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "confirmation_unavailable"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_BLOCKED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.confirmation_id == ""
    assert LEDGER.get(receipt.operation_id) is not None


def test_non_interactive_executor_does_not_consult_callback():
    tool = _GuardedTool()
    prompts: list[str] = []
    executor = ToolExecutor(
        [tool],
        interactive=False,
        confirm_callback=lambda prompt: prompts.append(prompt) or True,
    )
    result = executor.execute(
        ToolCall(id="non-interactive", name="dangerous", arguments="{}")
    )

    assert result.success is False
    assert prompts == []
    assert tool.calls == []
    assert result.metadata["refusal"] == "confirmation_unavailable"
    assert result.operation_receipt is not None
    assert result.operation_receipt.execution_status == EXECUTION_BLOCKED


@pytest.mark.parametrize("callback_behavior", ["denied", "raises"])
def test_denied_or_raising_callback_blocks_and_records_denial(callback_behavior):
    tool = _GuardedTool()
    broker = ConfirmationBroker()

    def callback(_prompt: str) -> bool:
        if callback_behavior == "raises":
            raise RuntimeError("confirmation UI crashed")
        return False

    executor = ToolExecutor(
        [tool],
        interactive=True,
        confirm_callback=callback,
        confirmation_broker=broker,
    )
    result = executor.execute(
        ToolCall(id="denied", name="dangerous", arguments='{"target":"A"}')
    )

    assert result.success is False
    assert "denied by user" in result.content
    assert tool.calls == []
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "denied"
    assert result.metadata["confirmation_id"].startswith("cfm_")
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_BLOCKED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.confirmation_id == result.metadata["confirmation_id"]
    assert LEDGER.get(receipt.operation_id) is not None


def test_preapproved_approval_cannot_be_replayed_with_changed_arguments():
    tool = _GuardedTool()
    broker = ConfirmationBroker()
    approved = _approved(broker, "dangerous", {"target": "A"})
    executor = ToolExecutor([tool], confirmation_broker=broker)

    result = executor.execute(
        ToolCall(id="changed", name="dangerous", arguments='{"target":"B"}'),
        preapproved=approved,
    )

    assert result.success is False
    assert "arguments changed after approval" in result.content
    assert tool.calls == []
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "target_changed"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_BLOCKED
    assert receipt.confirmation_id == approved.confirmation_id
    # The mismatch did not redeem the approval.
    record = broker.get(approved.confirmation_id)
    assert record is not None and record.status == CONFIRMATION_APPROVED


def test_preapproved_approval_is_single_use_and_replay_is_blocked():
    tool = _GuardedTool()
    broker = ConfirmationBroker()
    approved = _approved(broker, "dangerous", {"target": "A"})
    executor = ToolExecutor([tool], confirmation_broker=broker)
    call = ToolCall(id="once", name="dangerous", arguments='{"target":"A"}')

    first = executor.execute(call, preapproved=approved)
    assert first.success is True
    assert first.content == "executed!"
    assert tool.calls == [{"target": "A"}]
    assert first.operation_receipt is not None
    assert first.operation_receipt.execution_status == EXECUTION_SUCCEEDED
    assert first.operation_receipt.confirmation_id == approved.confirmation_id
    assert broker.get(approved.confirmation_id).status == CONFIRMATION_USED

    second = executor.execute(call, preapproved=approved)
    assert second.success is False
    assert "already used for an earlier call" in second.content
    assert tool.calls == [{"target": "A"}]
    assert second.metadata["blocked"] is True
    assert second.metadata["refusal"] == "already_used"
    assert second.operation_receipt is not None
    assert second.operation_receipt.execution_status == EXECUTION_BLOCKED
    assert second.operation_receipt.confirmation_id == approved.confirmation_id


def test_capability_denial_happens_before_confirmation_or_preapproval():
    tool = _GuardedTool("guarded_admin", required_capabilities=["code:execute"])
    broker = ConfirmationBroker()
    approved = _approved(broker, "guarded_admin", {"target": "A"})
    prompts: list[str] = []
    executor = ToolExecutor(
        [tool],
        interactive=True,
        confirm_callback=lambda prompt: prompts.append(prompt) or True,
        capability_policy=CapabilityPolicy(default_deny=True),
        agent_id="restricted",
        confirmation_broker=broker,
    )

    result = executor.execute(
        ToolCall(id="cap-denied", name="guarded_admin", arguments='{"target":"A"}'),
        preapproved=approved,
    )

    assert result.success is False
    assert "Capability 'code:execute' denied" in result.content
    assert prompts == []
    assert tool.calls == []
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "capability_denied"
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_BLOCKED
    assert receipt.confirmation_id == ""
    # The preapproval was not consumed by a call that capability-denied.
    record = broker.get(approved.confirmation_id)
    assert record is not None and record.status == CONFIRMATION_APPROVED


def test_disabled_confirmation_runs_but_records_skipped_confirmation():
    tool = _GuardedTool()
    broker = ConfirmationBroker()
    executor = ToolExecutor(
        [tool],
        enforce_confirmation=False,
        confirmation_broker=broker,
    )

    result = executor.execute(
        ToolCall(id="skipped", name="dangerous", arguments='{"target":"A"}')
    )

    assert result.success is True
    assert result.content == "executed!"
    assert tool.calls == [{"target": "A"}]
    confirmation = result.metadata["confirmation"]
    assert confirmation["status"] == CONFIRMATION_SKIPPED
    assert confirmation["confirmation_id"].startswith("cfm_")
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == EXECUTION_SUCCEEDED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.confirmation_id == confirmation["confirmation_id"]
    record = broker.get(confirmation["confirmation_id"])
    assert record is not None
    assert record.status == CONFIRMATION_SKIPPED
    assert record.operation_id == receipt.operation_id
    assert record.binding
