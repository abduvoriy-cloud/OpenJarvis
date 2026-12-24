"""``jarvis chat`` — interactive multi-turn chat REPL."""

from __future__ import annotations

import logging
import sys
from typing import List, Optional

import click
from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape

from openjarvis.cli._runtime_panel import runtime_cli_options
from openjarvis.cli._tool_names import resolve_tool_names
from openjarvis.cli._voice_chat import VOICE_EXIT, VoiceSession, read_voice_input, speak
from openjarvis.core.config import DEFAULT_AGENT_TOOLS, load_config
from openjarvis.core.events import EventBus
from openjarvis.core.types import Message, Role
from openjarvis.memory import publish_completed_exchange

logger = logging.getLogger(__name__)


def _safe_rich_label(value: object) -> str:
    """Strip terminal controls and escape Rich markup in dynamic labels."""
    from openjarvis.cli._model_switch import sanitize_model_id

    return escape(sanitize_model_id(str(value)))


def _load_mcp_tools(
    config, tool_names: List[str], existing: list, console: Console
) -> tuple[list, list]:
    """Load external MCP tools for chat the same way ``ask``/``serve`` do.

    Returns ``(new_tools, clients)``; callers must keep ``clients`` alive for
    the session and close them on exit.  Never fatal: chat keeps working with
    its built-in tools when an MCP server is unreachable.
    """
    try:
        from openjarvis.mcp.loader import load_mcp_tools_from_config

        mcp_tools, mcp_clients = load_mcp_tools_from_config(
            config.tools.mcp,
            allowed_names=set(tool_names) if tool_names else None,
            config_dir=config._config_dir,
        )
    except Exception as exc:
        console.print(f"[yellow]MCP tools unavailable: {escape(str(exc))}[/yellow]")
        return [], []

    # A built-in tool always wins over an MCP tool with the same name.
    names = {tool.spec.name for tool in existing}
    new_tools = []
    for tool in mcp_tools:
        if tool.spec.name not in names:
            names.add(tool.spec.name)
            new_tools.append(tool)
    return new_tools, mcp_clients


def _close_mcp_clients(clients: list) -> None:
    for client in clients:
        try:
            client.close()
        except Exception as exc:  # best-effort cleanup on exit
            logger.debug("Failed to close MCP client: %s", exc)


def _read_input(prompt: str = "You> ") -> Optional[str]:
    """Read user input with graceful EOF handling."""
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        return None


@click.command()
@click.option("-e", "--engine", "engine_key", default=None, help="Engine backend.")
@click.option(
    "-m",
    "--model",
    "model_name",
    default=None,
    help=(
        "Model id. Omit or use ``smart`` for preset: [intelligence] model_chat / "
        "model_short / model_long / model_code, then default_model."
    ),
)
@click.option(
    "--pick-model",
    "pick_model",
    is_flag=True,
    default=False,
    help=(
        "Show the model list before chat. Bare ``jarvis`` already does this on a TTY "
        "unless JARVIS_SKIP_MODEL_PICK=1."
    ),
)
@click.option("-a", "--agent", "agent_name", default=None, help="Agent type.")
@click.option("--tools", default=None, help="Comma-separated tool names.")
@click.option("--system", "system_prompt", default=None, help="Custom system prompt.")
@click.option(
    "--persona",
    "persona_name",
    default=None,
    help=(
        "Named persona dir under ~/.openjarvis/personas/<name>/ "
        "(overrides config). Pass 'none' to disable all persona files."
    ),
)
@click.option(
    "--voice",
    "voice_mode",
    is_flag=True,
    default=False,
    help="Enable voice I/O: mic input with silence detection + TTS response playback.",
)
@runtime_cli_options
def chat(
    engine_key: str | None,
    model_name: str | None,
    pick_model: bool,
    agent_name: str | None,
    tools: str | None,
    system_prompt: str | None,
    persona_name: str | None,
    voice_mode: bool,
    num_ctx: int | None,
    num_gpu: int | None,
    skip_runtime_panel: bool,
) -> None:
    """Start an interactive multi-turn chat session.

    Model: omit ``-m`` to use ``[intelligence] model_chat`` if set, else
    ``default_model``; ``-m smart`` is the same. Use ``--pick-model`` to open the
    engine list first (bare ``jarvis`` does this on a TTY unless
    ``JARVIS_SKIP_MODEL_PICK=1``).

    Commands during chat:
      /quit, /exit  — end session
      /clear        — clear conversation history
      /model        — show current model
      /runtime      — Ollama context + GPU offload for this session
      /help         — show available commands
      /history      — show conversation history

    Pass --voice to use microphone input (silence-detection) and hear responses
    read back via text-to-speech (kokoro local or OpenAI TTS).
    """
    console = Console(stderr=True)

    config = load_config()
    bus = EventBus(record_history=False)

    # Document-memory ageing. Off unless [tools.storage] document_ttl_days is
    # positive; a failure is reported once and never blocks the chat.
    from openjarvis.tools.storage.lifecycle import sweep_document_memory

    sweep_document_memory(config, purpose="jarvis chat")

    import dataclasses as _dc

    effective_mf = (
        _dc.replace(config.memory_files, persona_name=persona_name)
        if persona_name is not None
        else config.memory_files
    )

    # Resolve engine
    from openjarvis.engine import EngineResolution, resolve_engine
    from openjarvis.intelligence import register_builtin_models

    register_builtin_models()

    resolution = EngineResolution.coerce(resolve_engine(config, engine_key))
    if resolution.engine is None:
        console.print(
            "[red]No inference engine available.[/red]\n"
            f"[dim]{resolution.reason}[/dim]"
        )
        sys.exit(1)

    engine_name, engine = resolution.as_tuple()
    from openjarvis.cli._model_switch import (
        interactive_pick_model,
        resolve_chat_cli_model,
        sanitize_model_id,
        tty_wants_model_picker,
        variant_preset_model,
    )

    model = ""
    picked_model = ""
    if tty_wants_model_picker(pick_model):
        console.print(
            "[dim]Pick a model below, or press Enter for config default "
            "(intelligence presets / default_model).[/dim]\n",
        )
        picked = interactive_pick_model(console, engine)
        if picked:
            picked_model = sanitize_model_id(str(picked))
            model = picked_model
    if not model:
        model = resolve_chat_cli_model(
            console=console,
            config=config,
            engine=engine,
            engine_name=engine_name,
            cli_model=model_name,
            chat_variant="chat",
        )
    if not model:
        console.print("[red]No model available.[/red]")
        sys.exit(1)

    cli_requested = sanitize_model_id(str(model_name or ""))
    if cli_requested.lower() == "smart":
        cli_requested = ""
    requested_model = picked_model or cli_requested
    explicit_model_selection = bool(requested_model)
    configured_model = sanitize_model_id(
        variant_preset_model(config, "chat")
        or (getattr(config.intelligence, "default_model", "") or "")
    )
    effective_model = model

    from openjarvis.cli._runtime_panel import (
        ChatRuntimeOptions,
        interactive_pick_runtime_options,
        tty_wants_runtime_panel,
    )

    if engine_name != "ollama" and (num_ctx is not None or num_gpu is not None):
        raise click.UsageError(
            "--num-ctx and --num-gpu are supported only with --engine ollama"
        )
    if engine_name == "ollama" and tty_wants_runtime_panel(skip_runtime_panel):
        runtime_opts = interactive_pick_runtime_options(
            console,
            engine_name=engine_name,
            cli_num_ctx=num_ctx,
            cli_num_gpu=num_gpu,
        )
    elif engine_name == "ollama" and (num_ctx is not None or num_gpu is not None):
        runtime_opts = ChatRuntimeOptions(num_ctx=num_ctx, num_gpu=num_gpu)
    else:
        runtime_opts = ChatRuntimeOptions()
    engine_kwargs = runtime_opts.to_engine_kwargs(engine_name=engine_name)

    # Interactive chat is a first-class tool execution path. Apply the same
    # configured engine guardrails, RBAC, rate limiting, and audit bus as ask,
    # serve, and the SDK before constructing any agent.
    from openjarvis.security import setup_security

    security = setup_security(config, engine, bus)
    engine = security.engine

    # Document backend for retrieval. Built before the agent so a planning agent
    # can retrieve per step under the same trust filters and budget the chat
    # path uses; without this a delegated step saw no memory of its own.
    memory_backend = None
    if config.agent.context_from_memory:
        from openjarvis.cli.ask import _get_memory_backend

        try:
            memory_backend = _get_memory_backend(config)
        except Exception as exc:  # noqa: BLE001 - memory is best effort
            logger.debug("Memory backend unavailable for agent: %s", exc)

    # Resolve agent (optional)
    agent = None
    mcp_clients: list = []
    context = click.get_current_context()
    context.call_on_close(lambda: _close_mcp_clients(mcp_clients))
    # ``-a ""`` is the explicit opt-out: keep direct-to-engine mode instead of
    # falling back to the configured default agent.
    if agent_name is None:
        agent_key = config.agent.default_agent
    else:
        agent_key = agent_name
    if agent_key and agent_key != "none":
        try:
            import openjarvis.agents  # noqa: F401 — trigger registration
            from openjarvis.core.registry import AgentRegistry

            if AgentRegistry.contains(agent_key):
                agent_cls = AgentRegistry.get(agent_key)
                kwargs: dict = {"bus": bus}

                if getattr(agent_cls, "accepts_tools", False):
                    # What the user explicitly selected, before any defaults.
                    # MCP servers are filtered by this: adding built-in defaults
                    # must not silently hide every MCP tool the user configured.
                    selected_tools = resolve_tool_names(
                        tools,
                        getattr(config.tools, "enabled", None),
                        getattr(config.agent, "tools", None),
                    )
                    tool_names_list = resolve_tool_names(
                        tools,
                        getattr(config.tools, "enabled", None),
                        getattr(config.agent, "tools", None),
                        default=DEFAULT_AGENT_TOOLS,
                    )
                    tool_instances = []
                    from openjarvis.tools.browser_safety import (
                        browser_tools_enabled,
                        is_browser_tool_name,
                    )
                    from openjarvis.tools.desktop_safety import (
                        desktop_tool_kwargs,
                        desktop_tools_enabled,
                        is_desktop_tool_name,
                    )

                    browser_allowed = browser_tools_enabled(config)
                    desktop_allowed = desktop_tools_enabled(config)
                    if tool_names_list:
                        import openjarvis.tools  # noqa: F401 — trigger registration
                        from openjarvis.core.registry import ToolRegistry
                        from openjarvis.tools._stubs import BaseTool

                        for tname in tool_names_list:
                            if is_browser_tool_name(tname) and not browser_allowed:
                                logger.warning(
                                    "Browser tool '%s' is disabled; set"
                                    " [tools.browser].enabled = true to allow"
                                    " browser access.",
                                    tname,
                                )
                                continue
                            if is_desktop_tool_name(tname) and not desktop_allowed:
                                logger.warning(
                                    "Desktop tool '%s' is disabled; set"
                                    " [tools.desktop].enabled = true to allow"
                                    " desktop access.",
                                    tname,
                                )
                                continue
                            if ToolRegistry.contains(tname):
                                tcls = ToolRegistry.get(tname)
                                if isinstance(tcls, type) and issubclass(
                                    tcls, BaseTool
                                ):
                                    from openjarvis.tools._paths import file_tool_kwargs

                                    kwargs_for_tool = dict(
                                        file_tool_kwargs(tname, config)
                                    )
                                    kwargs_for_tool.update(
                                        desktop_tool_kwargs(tname, config)
                                    )
                                    tool_instances.append(tcls(**kwargs_for_tool))
                                elif isinstance(tcls, BaseTool):
                                    tool_instances.append(tcls)
                    mcp_tools, mcp_clients = _load_mcp_tools(
                        config, selected_tools, tool_instances, console
                    )
                    if not browser_allowed or not desktop_allowed:
                        kept_mcp_tools = []
                        for tool in mcp_tools:
                            tool_name = getattr(
                                getattr(tool, "spec", None), "name", ""
                            )
                            if (
                                not browser_allowed
                                and is_browser_tool_name(tool_name)
                            ):
                                logger.warning(
                                    "Browser tool '%s' is disabled; set"
                                    " [tools.browser].enabled = true to allow"
                                    " browser access.",
                                    tool_name,
                                )
                                continue
                            if (
                                not desktop_allowed
                                and is_desktop_tool_name(tool_name)
                            ):
                                logger.warning(
                                    "Desktop tool '%s' is disabled; set"
                                    " [tools.desktop].enabled = true to allow"
                                    " desktop access.",
                                    tool_name,
                                )
                                continue
                            kept_mcp_tools.append(tool)
                        mcp_tools = kept_mcp_tools
                    tool_instances.extend(mcp_tools)
                    if tool_instances:
                        kwargs["tools"] = tool_instances
                    kwargs["max_turns"] = config.agent.max_turns

                    def _confirm(prompt: str) -> bool:
                        console.print(
                            f"[yellow]Confirm:[/yellow] {prompt} [y/N] ",
                            end="",
                        )
                        ans = input().strip().lower()
                        return ans in ("y", "yes")

                    kwargs["interactive"] = True
                    kwargs["confirm_callback"] = _confirm

                from openjarvis.security.runtime import agent_security_kwargs

                kwargs.update(
                    agent_security_kwargs(
                        agent_cls,
                        capability_policy=security.capability_policy,
                        rate_limiter=security.rate_limiter,
                        agent_id=agent_key,
                    )
                )

                import inspect as _inspect

                if (
                    "prompt_builder"
                    in _inspect.signature(agent_cls.__init__).parameters
                ):
                    from openjarvis.prompt.builder import SystemPromptBuilder

                    kwargs["prompt_builder"] = SystemPromptBuilder(
                        agent_template=config.agent.default_system_prompt or "",
                        memory_files_config=effective_mf,
                        system_prompt_config=config.system_prompt,
                    )

                # Same guarded wiring as ``ask``: a planning agent gets the
                # config and backend it needs to retrieve memory per step.
                _params = set(_inspect.signature(agent_cls.__init__).parameters)
                if "config" in _params:
                    kwargs["config"] = config
                if "memory_backend" in _params:
                    kwargs["memory_backend"] = memory_backend
                if "explicit_model" in _params:
                    kwargs["explicit_model"] = explicit_model_selection

                agent = agent_cls(engine, model, **kwargs)
                from openjarvis.security.runtime import wire_agent_security

                wire_agent_security(
                    agent,
                    bus=bus,
                    capability_policy=security.capability_policy,
                    rate_limiter=security.rate_limiter,
                    agent_id=agent_key,
                )
                if agent is not None and engine_kwargs:
                    # Agents like NativeReActAgent do not accept engine_options
                    # in __init__; session opts live on BaseAgent._engine_options.
                    setattr(agent, "_engine_options", dict(engine_kwargs))
        except Exception as exc:
            console.print(
                f"[yellow]Agent '{_safe_rich_label(agent_key)}' failed: "
                f"{escape(str(exc))}[/yellow]"
            )
            # Chat falls back to the bare engine; don't keep MCP servers open.
            _close_mcp_clients(mcp_clients)
            mcp_clients = []

    # Keep voice state outside the core chat path so picker/runtime changes can
    # be layered independently. Loaded speech models live for this session.
    if voice_mode:
        # Local Kokoro/Whisper use the existing HF cache; mirror wake assist so
        # Hub metadata requests do not stall startup. setdefault preserves an
        # explicit HF_HUB_OFFLINE=0 override for first-time downloads.
        import os

        os.environ.setdefault("HF_HUB_OFFLINE", "1")
    voice_session = VoiceSession(config) if voice_mode else None
    if voice_session is not None and sys.stdin.isatty():
        # Overlap model loading with the user's first utterance instead of
        # paying for it inside the first turn.
        voice_session.warm_up()
    if voice_session is not None:
        try:
            summary = voice_session.diagnostics()
            console.print(
                "[dim]  Voice diagnostics: "
                + ", ".join(f"{key}={value}" for key, value in summary.items())
                + "[/dim]"
            )
        except Exception:  # noqa: BLE001 - diagnostics must never block chat
            pass

    # Print banner
    voice_hint = (
        "  [magenta]Voice mode ON[/magenta] — type normally, or press Enter "
        "to speak; silence stops recording.\n"
        if voice_mode
        else ""
    )
    identity_line = ""
    if (
        (requested_model and requested_model != effective_model)
        or (configured_model and configured_model != effective_model)
    ):
        identity_line = (
            "  Requested: [cyan]"
            f"{_safe_rich_label(requested_model or '(none)')}[/cyan]  "
            "Configured: [cyan]"
            f"{_safe_rich_label(configured_model or '(none)')}[/cyan]  "
            f"Effective: [cyan]{_safe_rich_label(effective_model)}[/cyan]\n"
        )
    console.print(
        f"[green bold]OpenJarvis Chat[/green bold]\n"
        f"  Engine: [cyan]{_safe_rich_label(engine_name)}[/cyan]  "
        f"Model: [cyan]{_safe_rich_label(effective_model)}[/cyan]"
        f"  Agent: [cyan]{_safe_rich_label(agent_key or 'direct')}[/cyan]\n"
        f"{identity_line}"
        f"  Runtime: [cyan]{runtime_opts.summary(engine_name=engine_name)}[/cyan]\n"
        f"{voice_hint}"
        f"  Type /help for commands, /quit to exit.\n",
    )

    # Background-work status banner (disappears after first user message)
    from openjarvis.cli._bg_state import get_status
    from openjarvis.cli._chat_banner import render_startup_banner

    _banner = render_startup_banner(get_status())
    if _banner:
        console.print(f"[dim cyan]{_banner}[/dim cyan]")

    # Completion-notification dispatcher (fires once per task per session)
    from openjarvis.cli._chat_notifications import NotificationDispatcher

    _notifications = NotificationDispatcher(get_status())

    # Automatic long-term memory — extracts durable facts in the background.
    memory_service = None
    try:
        from openjarvis.memory import build_memory_service

        memory_service = build_memory_service(config, engine, model, event_bus=bus)
        if memory_service is not None:
            context.call_on_close(memory_service.stop)
            memory_service.start()
            console.print("[dim]  Memory: active[/dim]")
    except Exception as exc:
        console.print(f"[yellow]Memory service unavailable: {exc}[/yellow]")
        memory_service = None

    # The document backend and automatic fact store are separate persistence
    # mechanisms. Context injection combines both at read time so facts from
    # previous sessions are immediately available without a manual index step.

    # Conversation state
    if not system_prompt:
        from openjarvis.prompt.builder import SystemPromptBuilder

        builder = SystemPromptBuilder(
            agent_template=config.agent.default_system_prompt or "",
            memory_files_config=effective_mf,
            system_prompt_config=config.system_prompt,
        )
        system_prompt = builder.build()

    history: List[Message] = []
    if system_prompt:
        history.append(Message(role=Role.SYSTEM, content=system_prompt))

    # REPL loop
    while True:
        for note in _notifications.diff(get_status()):
            console.print(f"[dim cyan]{note}[/dim cyan]")

        if voice_mode:
            assert voice_session is not None
            result = read_voice_input(console, voice_session)
            if result is VOICE_EXIT:
                console.print("\n[dim]Goodbye![/dim]")
                break
            if result is None:
                continue  # nothing heard, loop again
            user_input = result
        else:
            user_input = _read_input()
            if user_input is None:
                console.print("\n[dim]Goodbye![/dim]")
                break
            user_input = user_input.strip()
            if not user_input:
                continue

        # Handle slash commands
        cmd = user_input.lower()
        if cmd in ("/quit", "/exit", "/q"):
            console.print("[dim]Goodbye![/dim]")
            break
        elif cmd == "/clear":
            history = []
            if system_prompt:
                history.append(Message(role=Role.SYSTEM, content=system_prompt))
            console.print("[dim]History cleared.[/dim]")
            continue
        elif cmd == "/model":
            requested_label = (
                _safe_rich_label(requested_model) if requested_model else "(none)"
            )
            configured_label = (
                _safe_rich_label(configured_model) if configured_model else "(none)"
            )
            console.print(
                f"Model: [cyan]{_safe_rich_label(effective_model)}[/cyan]  "
                f"Engine: [cyan]{_safe_rich_label(engine_name)}[/cyan]"
            )
            console.print(
                f"  Effective: [cyan]{_safe_rich_label(effective_model)}[/cyan]  "
                f"Requested: [cyan]{requested_label}[/cyan]  "
                f"Configured: [cyan]{configured_label}[/cyan]"
            )
            continue
        elif cmd == "/runtime":
            console.print(
                f"Runtime: [cyan]{runtime_opts.summary(engine_name=engine_name)}[/cyan]"
            )
            if engine_kwargs:
                console.print(f"  engine kwargs: {engine_kwargs}")
            continue
        elif cmd == "/help":
            console.print(
                "[bold]Commands:[/bold]\n"
                "  /quit, /exit  — end session\n"
                "  /clear        — clear conversation\n"
                "  /model        — show model info\n"
                "  /runtime      — Ollama context + GPU offload for this session\n"
                "  /history      — show conversation\n"
                "  /help         — this message"
            )
            continue
        elif cmd == "/history":
            if not history:
                console.print("[dim]No history yet.[/dim]")
            else:
                for msg in history:
                    role_str = msg.role if isinstance(msg.role, str) else msg.role.value
                    role = role_str.upper()
                    # `escape()`: stored content is user/model text. Rich deletes
                    # anything that parses as a tag, and measured on this host
                    # nearly every `[word]` is deleted ("[todo]", "[note]",
                    # "[completed]"), so an unescaped history would silently drop
                    # words the user or model actually wrote.
                    console.print(f"[bold]{role}:[/bold] {escape(msg.content[:200])}")
            continue

        # Add user message
        history.append(Message(role=Role.USER, content=user_input))

        generation_history = history
        agent_context_message = None
        if config.agent.context_from_memory:
            try:
                from openjarvis.memory import load_configured_facts
                from openjarvis.tools.storage.context import (
                    ContextConfig,
                    inject_context,
                )

                if memory_service is not None and hasattr(memory_service, "list_facts"):
                    facts = memory_service.list_facts()
                else:
                    facts = load_configured_facts(config)
                ctx_cfg = ContextConfig(
                    top_k=config.memory.context_top_k,
                    min_score=config.memory.context_min_score,
                    max_context_tokens=config.memory.context_max_tokens,
                )
                context_messages = inject_context(
                    user_input,
                    [] if agent is not None else history,
                    memory_backend,
                    config=ctx_cfg,
                    facts=facts,
                )
                if agent is not None:
                    if context_messages:
                        agent_context_message = context_messages[0]
                else:
                    generation_history = context_messages
            except Exception:
                logger.debug("Failed to inject memory context", exc_info=True)

        # Generate response even when optional memory context is unavailable.
        if voice_mode:
            console.print("[dim]text passed to LLM[/dim]")
        try:
            if agent is not None:
                from openjarvis.agents._stubs import AgentContext

                agent_context = AgentContext()
                if agent_context_message is not None:
                    agent_context.conversation.add(agent_context_message)
                for msg in history[:-1]:
                    if msg.role != Role.SYSTEM:
                        agent_context.conversation.add(msg)
                response = agent.run(user_input, context=agent_context)
                agent_effective = str(
                    getattr(agent, "effective_model", "") or ""
                ).strip()
                if agent_effective and agent_effective != effective_model:
                    effective_model = agent_effective
                    console.print(
                        "[dim]Effective model: "
                        f"{_safe_rich_label(effective_model)}[/dim]"
                    )
                content = (
                    response.content if hasattr(response, "content") else str(response)
                )
            else:
                result = engine.generate(
                    generation_history,
                    model=model,
                    **engine_kwargs,
                )
                content = (
                    result.get("content", "")
                    if isinstance(result, dict)
                    else str(result)
                )

            history.append(Message(role=Role.ASSISTANT, content=content))
            console.print()
            console.print(Markdown(content))
            if agent is not None:
                from openjarvis.orchestration.summary import summarise_orchestration

                summary = summarise_orchestration(
                    getattr(response, "metadata", None)
                )
                if summary:
                    from openjarvis.cli.ask import _format_orchestration

                    console.print()
                    console.print(
                        escape(_format_orchestration(summary)), style="dim"
                    )
            console.print()
            if voice_mode:
                assert voice_session is not None
                console.print("[dim]response generated[/dim]")
                speak(content, console, voice_session)

            publish_completed_exchange(
                bus,
                user_input,
                content,
                source="cli.chat",
            )
        except KeyboardInterrupt:
            console.print("\n[dim]Generation interrupted.[/dim]")
        except Exception as exc:
            console.print(f"\n[red]Error: {exc}[/red]\n")


__all__ = ["chat"]
