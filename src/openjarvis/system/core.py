"""JarvisSystem — the fully wired system dataclass."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.core.types import Message, Role
from openjarvis.engine._stubs import InferenceEngine
from openjarvis.system.bundles import (
    AgentRuntime,
    Observability,
    Scheduling,
    SecurityContext,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor

if TYPE_CHECKING:
    from openjarvis.agents._stubs import BaseAgent
    from openjarvis.agents.executor import AgentExecutor
    from openjarvis.agents.manager import AgentManager
    from openjarvis.agents.scheduler import AgentScheduler
    from openjarvis.channels._stubs import BaseChannel
    from openjarvis.learning._stubs import RouterPolicy
    from openjarvis.learning.learning_orchestrator import LearningOrchestrator
    from openjarvis.mcp.client import MCPClient
    from openjarvis.mcp.server import MCPServer
    from openjarvis.operators.manager import OperatorManager
    from openjarvis.sandbox.runner import ContainerRunner
    from openjarvis.scheduler.scheduler import TaskScheduler
    from openjarvis.scheduler.store import SchedulerStore
    from openjarvis.security.audit import AuditLogger
    from openjarvis.security.boundary import BoundaryGuard
    from openjarvis.security.capabilities import CapabilityPolicy
    from openjarvis.sessions.session import SessionStore
    from openjarvis.skills.manager import SkillManager
    from openjarvis.speech._stubs import SpeechBackend
    from openjarvis.system.orchestrator import QueryOrchestrator
    from openjarvis.telemetry.gpu_monitor import GpuMonitor
    from openjarvis.telemetry.store import TelemetryStore
    from openjarvis.tools.storage._stubs import MemoryBackend
    from openjarvis.traces.collector import TraceCollector
    from openjarvis.traces.store import TraceStore
    from openjarvis.workflow.engine import WorkflowEngine

logger = logging.getLogger(__name__)


@dataclass
class JarvisSystem:
    """Fully wired system -- the single source of truth for primitive composition."""

    config: JarvisConfig
    bus: EventBus
    engine: InferenceEngine
    engine_key: str
    model: str
    agent: Optional[BaseAgent] = None
    agent_name: str = ""
    tools: List[BaseTool] = field(default_factory=list)
    tool_executor: Optional[ToolExecutor] = None
    memory_backend: Optional[MemoryBackend] = None
    channel_backend: Optional[BaseChannel] = None
    router: Optional[RouterPolicy] = None
    mcp_server: Optional[MCPServer] = None
    telemetry_store: Optional[TelemetryStore] = None
    trace_store: Optional[TraceStore] = None
    trace_collector: Optional[TraceCollector] = None
    gpu_monitor: Optional[GpuMonitor] = None
    scheduler_store: Optional[SchedulerStore] = None
    scheduler: Optional[TaskScheduler] = None
    container_runner: Optional[ContainerRunner] = None
    workflow_engine: Optional[WorkflowEngine] = None
    session_store: Optional[SessionStore] = None
    capability_policy: Optional[CapabilityPolicy] = None
    audit_logger: Optional[AuditLogger] = None
    boundary_guard: Optional[BoundaryGuard] = None
    operator_manager: Optional[OperatorManager] = None
    agent_manager: Optional[AgentManager] = None
    agent_scheduler: Optional[AgentScheduler] = None
    agent_executor: Optional[AgentExecutor] = None
    speech_backend: Optional[SpeechBackend] = None
    skill_manager: Optional[SkillManager] = None
    _learning_orchestrator: Optional[LearningOrchestrator] = None
    _mcp_clients: List[MCPClient] = field(default_factory=list)
    # Keep newly added fields after every pre-existing positional field so
    # older positional JarvisSystem(...) calls retain their original meaning.
    mcp_tools: List[BaseTool] = field(default_factory=list)
    rate_limiter: Optional[Any] = None

    @property
    def security(self) -> SecurityContext:
        return SecurityContext(
            capability_policy=self.capability_policy,
            audit_logger=self.audit_logger,
            boundary_guard=self.boundary_guard,
            rate_limiter=self.rate_limiter,
        )

    @property
    def observability(self) -> Observability:
        return Observability(
            telemetry_store=self.telemetry_store,
            trace_store=self.trace_store,
            trace_collector=self.trace_collector,
            gpu_monitor=self.gpu_monitor,
        )

    @property
    def agents(self) -> AgentRuntime:
        return AgentRuntime(
            agent=self.agent,
            agent_name=self.agent_name,
            manager=self.agent_manager,
            scheduler=self.agent_scheduler,
            executor=self.agent_executor,
        )

    @property
    def scheduling(self) -> Scheduling:
        return Scheduling(
            store=self.scheduler_store,
            runner=self.scheduler,
        )

    def _get_orchestrator(self) -> QueryOrchestrator:
        orch = self.__dict__.get("_orchestrator")
        if orch is None:
            from openjarvis.system.orchestrator import QueryOrchestrator

            orch = QueryOrchestrator(self)
            self.__dict__["_orchestrator"] = orch
        return orch

    def ask(
        self,
        query: str,
        *,
        context: bool = True,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        agent: Optional[str] = None,
        tools: Optional[List[str]] = None,
        system_prompt: Optional[str] = None,
        operator_id: Optional[str] = None,
        prior_messages: Optional[List[Message]] = None,
        include_tool_details: bool = False,
    ) -> Dict[str, Any]:
        """Execute a query; omit raw tool details unless explicitly requested."""
        return self._get_orchestrator().ask(
            query,
            context=context,
            temperature=temperature,
            max_tokens=max_tokens,
            agent=agent,
            tools=tools,
            system_prompt=system_prompt,
            operator_id=operator_id,
            prior_messages=prior_messages,
            include_tool_details=include_tool_details,
        )

    def _detect_agent_intent(self, query: str) -> Optional[str]:
        return self._get_orchestrator()._detect_agent_intent(query)

    def _build_tools(self, tool_names: List[str]) -> List[BaseTool]:
        return self._get_orchestrator()._build_tools(tool_names)

    def _run_agent(
        self,
        query,
        messages,
        agent_name,
        tool_names,
        temperature,
        max_tokens,
        *,
        system_prompt=None,
        operator_id=None,
        prior_messages=None,
    ) -> Dict[str, Any]:
        return self._get_orchestrator()._run_agent(
            query,
            messages,
            agent_name,
            tool_names,
            temperature,
            max_tokens,
            system_prompt=system_prompt,
            operator_id=operator_id,
            prior_messages=prior_messages,
        )

    def wire_channel(
        self, channel_bridge: Any, *, resource_manager: Any = None
    ) -> None:
        """Register a message handler on *channel_bridge* that routes every
        incoming message through this system (agent or engine) and replies.

        Sessions are isolated per ``"<channel>:<conversation_id>"`` key so
        each chat retains its own history.

        Parameters
        ----------
        channel_bridge:
            A connected :class:`~openjarvis.channels._stubs.BaseChannel`
            instance whose ``on_message`` method accepts a callable.
        resource_manager:
            Optional admission manager injection. ``None`` resolves the
            process-wide manager; ``False`` opts out of admission.
        """
        from types import SimpleNamespace

        from openjarvis.channels.approvals import (
            ChannelApprovalBroker,
            ChannelConfirmationHandler,
        )
        from openjarvis.channels.inbound import (
            InboundDeduplicator,
            handle_security_command,
            inbound_key,
        )
        from openjarvis.channels.turn import (
            ChannelTurnError,
            channel_failure_reply,
            fence_untrusted,
            publish_channel_exchange,
            run_channel_turn,
        )
        from openjarvis.core.types import Message
        from openjarvis.security.pairing import PairingStore
        from openjarvis.server.resource_admission import (
            RESOURCE_ADMISSION_TIMEOUT_S,
            is_resource_admission_error,
            resolve_resource_manager,
            resource_admission_detail,
            run_with_admission,
        )
        from openjarvis.sessions.session import SessionStore

        _wire_resource_manager = resolve_resource_manager(
            SimpleNamespace(resource_manager=resource_manager)
        )

        if self.session_store is None:
            from pathlib import Path

            self.session_store = SessionStore(
                db_path=Path(self.config.sessions.db_path).expanduser(),
                max_age_hours=self.config.sessions.max_age_hours,
                consolidation_threshold=self.config.sessions.consolidation_threshold,
            )

        _system = self  # capture for closure

        # One pairing store, approval broker and deduplicator per wired
        # adapter, shared by every inbound message on it. The store reloads
        # from disk, so `jarvis channel pair` in another process is visible.
        _channel_cfg = getattr(self.config, "channel", None)
        _pairing_cfg = getattr(_channel_cfg, "pairing", None)
        _approval_cfg = getattr(_channel_cfg, "approvals", None)
        _pairing_enabled = bool(getattr(_pairing_cfg, "enabled", True))
        _approvals_enabled = bool(getattr(_approval_cfg, "enabled", True))
        _require_pairing = bool(getattr(_pairing_cfg, "require_for_confirmation", True))
        pairing_store = PairingStore(
            ttl_seconds=float(getattr(_pairing_cfg, "ttl_seconds", 300.0)),
        )
        approval_broker = ChannelApprovalBroker(
            ttl_seconds=float(getattr(_approval_cfg, "ttl_seconds", 120.0)),
            max_pending=int(getattr(_approval_cfg, "max_pending", 64)),
            max_per_identity=int(getattr(_approval_cfg, "max_per_identity", 4)),
        )
        inbound_deduper = InboundDeduplicator()

        def _on_channel_message(cm) -> None:
            message_id = str(getattr(cm, "message_id", "") or "")
            conversation_id = str(getattr(cm, "conversation_id", "") or "")
            if message_id and inbound_deduper.seen(
                inbound_key(
                    channel_type=cm.channel,
                    sender_id=cm.sender,
                    conversation_id=conversation_id,
                    message_id=message_id,
                    content=cm.content,
                )
            ):
                logger.info(
                    "Ignored duplicate %s message %s",
                    cm.channel,
                    message_id,
                )
                return

            security_reply = handle_security_command(
                cm.content,
                pairing=pairing_store,
                approvals=approval_broker,
                channel_type=cm.channel,
                sender_id=cm.sender,
                conversation_id=conversation_id,
                require_pairing=_require_pairing,
                pairing_enabled=_pairing_enabled,
                approvals_enabled=_approvals_enabled,
            )
            if security_reply is not None:
                try:
                    channel_bridge.send(
                        conversation_id,
                        security_reply,
                        conversation_id=message_id,
                    )
                except Exception:
                    logger.exception("Channel security reply send error")
                return

            session_key = f"{cm.channel}:{cm.conversation_id}"
            session = _system.session_store.get_or_create(
                session_key,
                channel=cm.channel,
                channel_user_id=cm.sender,
            )

            prior_msgs: List[Message] = []
            for sm in session.messages:
                try:
                    role = Role(sm.role)
                except ValueError:
                    role = Role.USER
                prior_msgs.append(Message(role=role, content=sm.content))

            # Channel text is untrusted: fence it, scan it, and never let it
            # act as instructions. Same helper the webhook bridge uses.
            fenced = fence_untrusted(cm.content)

            confirm_handler = ChannelConfirmationHandler(
                broker=approval_broker,
                channel_type=cm.channel,
                sender_id=cm.sender,
                conversation_id=conversation_id,
                send=lambda text: channel_bridge.send(
                    conversation_id,
                    text,
                    conversation_id=message_id,
                ),
                pairing_store=pairing_store,
                require_pairing=_require_pairing,
                enabled=_approvals_enabled,
            )

            reply = ""
            succeeded = False
            try:
                reply = run_with_admission(
                    _wire_resource_manager,
                    RESOURCE_ADMISSION_TIMEOUT_S,
                    run_channel_turn,
                    _system,
                    fenced,
                    agent=(
                        _system.agent_name
                        if _system.agent_name and _system.agent_name != "none"
                        else ""
                    ),
                    prior_messages=prior_msgs,
                    confirm_callback=confirm_handler,
                )
                succeeded = True
            except ChannelTurnError as exc:
                logger.warning("Channel turn failed: %s", exc)
                reply = channel_failure_reply(cm.channel, reason=str(exc))
            except Exception as exc:  # noqa: BLE001 - answer the sender honestly
                if is_resource_admission_error(exc):
                    logger.warning(
                        "Channel turn refused by resource admission: %s",
                        resource_admission_detail(exc),
                    )
                    reply = channel_failure_reply(
                        cm.channel, reason="system resources are busy"
                    )
                else:
                    logger.exception("Channel message handler error")
                    reply = channel_failure_reply(
                        cm.channel, reason=type(exc).__name__
                    )

            # A completed exchange feeds long-term memory just like chat/serve.
            # Operational failures are not exchanges and must not become facts.
            if succeeded and reply:
                publish_channel_exchange(
                    _system.bus,
                    fenced.raw,
                    reply,
                    channel=cm.channel,
                )

            try:
                _system.session_store.save_message(
                    session.session_id,
                    "user",
                    cm.content,
                    channel=cm.channel,
                )
                _system.session_store.save_message(
                    session.session_id,
                    "assistant",
                    reply,
                    channel=cm.channel,
                )
            except Exception:
                logger.debug("Session save error", exc_info=True)

            if reply:
                try:
                    # Canonical channel send contract (see BaseChannel.send):
                    # the first positional arg is the DESTINATION id, and the
                    # `conversation_id=` kwarg is the inbound message id used as
                    # a reply/thread reference.  ``cm.conversation_id`` holds the
                    # real per-adapter destination (Discord/Slack channel id,
                    # Telegram chat id, ...) while ``cm.channel`` is only the
                    # channel TYPE label ("discord", "telegram", ...).  Passing
                    # the type label as the destination produced HTTP 400s
                    # (#515) and using the channel id as a reply reference
                    # produced MESSAGE_REFERENCE_UNKNOWN_MESSAGE (#516).
                    channel_bridge.send(
                        cm.conversation_id,
                        reply,
                        conversation_id=getattr(cm, "message_id", ""),
                    )
                except Exception:
                    logger.exception("Channel send error")

        channel_bridge.on_message(_on_channel_message)

    def _close_mcp_clients(self) -> None:
        """Close all persistent MCP client connections."""
        for client in self._mcp_clients:
            try:
                client.close()
            except Exception:
                logger.debug("Error closing MCP client", exc_info=True)

    def close(self) -> None:
        """Release resources."""
        if self.scheduler and hasattr(self.scheduler, "stop"):
            self.scheduler.stop()
        for resource in (
            self.scheduler_store,
            self.engine,
            self.gpu_monitor,
            self.telemetry_store,
            self.trace_store,
            self.memory_backend,
            self.session_store,
            self.channel_backend,
            self.workflow_engine,
            self.container_runner,
        ):
            if resource and hasattr(resource, "close"):
                resource.close()
        if self.agent_manager is not None:
            self.agent_manager.close()
        if self.agent_scheduler is not None:
            self.agent_scheduler.stop()
        self._close_mcp_clients()

    def __enter__(self) -> JarvisSystem:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


__all__ = ["JarvisSystem"]
