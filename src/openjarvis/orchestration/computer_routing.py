"""Mission 9.0 — semantic capability routing for computer tasks.

The router is the single place that maps a *capability* (what the task needs)
to an existing tool (who already implements it) and decides whether that
capability is usable right now.  It never implements workspace, browser or
desktop behaviour itself: every route points at an existing tool from one of
those families.

Three gates are applied before a route is reported available:

* the route must exist;
* the tool instance must be present in the orchestrator's toolkit;
* the family opt-in gate must pass when an application config is supplied
  (desktop tools require ``[tools.desktop].enabled = true``; browser tools
  require ``[tools.browser].enabled = true``).  With no config the caller's
  explicit tool list is the boundary, matching how tools call directly in
  tests.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Semantic capability names
# ---------------------------------------------------------------------------

CAP_WORKSPACE_SEARCH = "workspace.search"
CAP_WORKSPACE_READ = "workspace.read"
CAP_WORKSPACE_LIST = "workspace.list"
CAP_WORKSPACE_ANALYZE = "workspace.analyze"

CAP_DOCUMENT_OPEN = "document.open"

CAP_BROWSER_OPEN = "browser.open"
CAP_BROWSER_READ = "browser.read"
CAP_BROWSER_SEARCH = "browser.search"
CAP_BROWSER_FILL = "browser.fill"

CAP_SCREEN_OBSERVE = "screen.observe"
CAP_SCREEN_UNDERSTAND = "screen.understand"
CAP_APP_CONTEXT = "app.context"

CAP_DESKTOP_CLICK = "desktop.click"
CAP_DESKTOP_TYPE = "desktop.type"
CAP_DESKTOP_SCROLL = "desktop.scroll"
CAP_DESKTOP_MOVE = "desktop.move"
CAP_DESKTOP_ACTIVATE = "desktop.activate"

FAMILY_WORKSPACE = "workspace"
FAMILY_BROWSER = "browser"
FAMILY_SCREEN = "screen"
FAMILY_APPLICATION = "application"
FAMILY_DESKTOP = "desktop"

ALL_FAMILIES = (
    FAMILY_WORKSPACE,
    FAMILY_BROWSER,
    FAMILY_SCREEN,
    FAMILY_APPLICATION,
    FAMILY_DESKTOP,
)


@dataclass(frozen=True, slots=True)
class CapabilityRoute:
    """One semantic capability and the existing tool that provides it."""

    capability: str
    tool: str
    family: str
    description: str
    #: Capabilities the existing security/policy layer must grant.  These mirror
    #: the tool's own ``required_capabilities``; the executor still enforces
    #: them, this is only an early planning-time gate.
    requires: tuple[str, ...] = ()
    read_only: bool = True
    requires_confirmation: bool = False
    #: True when acting safely requires a fresh observation of the screen/app.
    needs_fresh_observation: bool = False
    #: True when executing the tool produces an observation (window / screen).
    produces_observation: bool = False
    #: True when the existing tool registers a trusted verifier.
    verifiable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "tool": self.tool,
            "family": self.family,
            "description": self.description,
            "requires": list(self.requires),
            "read_only": self.read_only,
            "requires_confirmation": self.requires_confirmation,
            "needs_fresh_observation": self.needs_fresh_observation,
            "produces_observation": self.produces_observation,
            "verifiable": self.verifiable,
        }


# Routing table.  Tool names are the existing Mission 8.5/8.6/8.7 tools.
CAPABILITY_ROUTES: tuple[CapabilityRoute, ...] = (
    CapabilityRoute(
        capability=CAP_WORKSPACE_SEARCH,
        tool="workspace_search",
        family=FAMILY_WORKSPACE,
        description="Search file names and/or content inside authorized workspaces.",
        requires=("file:read",),
    ),
    CapabilityRoute(
        capability=CAP_WORKSPACE_READ,
        tool="workspace_read",
        family=FAMILY_WORKSPACE,
        description="Read a bounded text file inside an authorized workspace.",
        requires=("file:read",),
    ),
    CapabilityRoute(
        capability=CAP_WORKSPACE_LIST,
        tool="workspace_list",
        family=FAMILY_WORKSPACE,
        description="List entries in an authorized workspace directory.",
        requires=("file:read",),
    ),
    CapabilityRoute(
        capability=CAP_WORKSPACE_ANALYZE,
        tool="workspace_analyze",
        family=FAMILY_WORKSPACE,
        description="Analyze structure and metrics of an authorized workspace.",
        requires=("file:read",),
    ),
    CapabilityRoute(
        capability=CAP_DOCUMENT_OPEN,
        tool="desktop_activate",
        family=FAMILY_DESKTOP,
        description=(
            "Open a workspace document through an authorized desktop interaction"
            " path (activate a matching visible window, or click a visible file"
            " entry), then verify the foreground window matches the document."
        ),
        requires=("system:admin",),
        read_only=False,
        requires_confirmation=True,
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_BROWSER_OPEN,
        tool="browser_open",
        family=FAMILY_BROWSER,
        description="Open a URL with the browser intelligence tools.",
        requires=("network:fetch",),
        produces_observation=False,
    ),
    CapabilityRoute(
        capability=CAP_BROWSER_READ,
        tool="browser_read",
        family=FAMILY_BROWSER,
        description="Read the current page with the browser intelligence tools.",
        requires=("network:fetch",),
    ),
    CapabilityRoute(
        capability=CAP_BROWSER_SEARCH,
        tool="browser_search",
        family=FAMILY_BROWSER,
        description="Search the current page or a configured search template.",
        requires=("network:fetch",),
        read_only=False,
        needs_fresh_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_BROWSER_FILL,
        tool="browser_fill",
        family=FAMILY_BROWSER,
        description="Fill a permitted form field in the browser intelligence tools.",
        requires=("network:fetch",),
        read_only=False,
        requires_confirmation=True,
    ),
    CapabilityRoute(
        capability=CAP_SCREEN_OBSERVE,
        tool="desktop_screen",
        family=FAMILY_SCREEN,
        description="Observe the current screen (UIA state, optional OCR).",
        requires=("system:admin",),
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_SCREEN_UNDERSTAND,
        tool="desktop_understand",
        family=FAMILY_SCREEN,
        description="Explain visible windows, controls and OCR text.",
        requires=("system:admin",),
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_APP_CONTEXT,
        tool="desktop_context",
        family=FAMILY_APPLICATION,
        description="Identify the foreground application/window and visible windows.",
        requires=("system:admin",),
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_DESKTOP_CLICK,
        tool="desktop_click",
        family=FAMILY_DESKTOP,
        description="Click a permitted visible element or validated point.",
        requires=("system:admin",),
        read_only=False,
        requires_confirmation=True,
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_DESKTOP_TYPE,
        tool="desktop_type",
        family=FAMILY_DESKTOP,
        description="Type permitted text into an observed field.",
        requires=("system:admin",),
        read_only=False,
        requires_confirmation=True,
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_DESKTOP_SCROLL,
        tool="desktop_scroll",
        family=FAMILY_DESKTOP,
        description="Scroll a visible window on explicit request.",
        requires=("system:admin",),
        read_only=False,
        requires_confirmation=True,
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_DESKTOP_MOVE,
        tool="desktop_move",
        family=FAMILY_DESKTOP,
        description="Move the pointer to a validated screen point.",
        requires=("system:admin",),
        read_only=False,
        requires_confirmation=False,
        needs_fresh_observation=True,
        produces_observation=True,
    ),
    CapabilityRoute(
        capability=CAP_DESKTOP_ACTIVATE,
        tool="desktop_activate",
        family=FAMILY_DESKTOP,
        description="Bring an observed application window to the foreground.",
        requires=("system:admin",),
        read_only=False,
        requires_confirmation=True,
        needs_fresh_observation=True,
        produces_observation=True,
    ),
)

_ROUTES_BY_CAPABILITY: dict[str, CapabilityRoute] = {
    route.capability: route for route in CAPABILITY_ROUTES
}
_ROUTES_BY_TOOL: dict[str, CapabilityRoute] = {}
for _route in CAPABILITY_ROUTES:
    _ROUTES_BY_TOOL.setdefault(_route.tool, _route)


@dataclass(frozen=True, slots=True)
class CapabilityAvailability:
    """Result of checking whether a capability can be used right now."""

    capability: str
    available: bool
    tool: str = ""
    family: str = ""
    reason: str = ""
    #: Machine-readable cause: "", "unknown_capability", "tool_missing",
    #: "family_disabled", "capability_denied".
    code: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "available": self.available,
            "tool": self.tool,
            "family": self.family,
            "reason": self.reason,
            "code": self.code,
        }


class CapabilityRouter:
    """Route semantic capabilities to existing tools and check availability."""

    def __init__(self, routes: Iterable[CapabilityRoute] = CAPABILITY_ROUTES) -> None:
        self._routes = {route.capability: route for route in routes}
        self._by_tool: dict[str, CapabilityRoute] = {}
        for route in self._routes.values():
            self._by_tool.setdefault(route.tool, route)

    # -- lookup -----------------------------------------------------------

    def route(self, capability: Any) -> Optional[CapabilityRoute]:
        key = str(capability or "").strip()
        return self._routes.get(key)

    def route_for_tool(self, tool_name: Any) -> Optional[CapabilityRoute]:
        return self._by_tool.get(str(tool_name or "").strip())

    def routes(self) -> tuple[CapabilityRoute, ...]:
        return tuple(self._routes.values())

    def capabilities(self) -> tuple[str, ...]:
        return tuple(self._routes)

    def routing_table(self) -> list[dict[str, Any]]:
        return [route.to_dict() for route in self._routes.values()]

    # -- availability -----------------------------------------------------

    @staticmethod
    def _family_gate(
        family: str,
        app_config: Any,
    ) -> tuple[bool, str, str]:
        """Return ``(allowed, code, reason)`` for a tool family."""
        if family == FAMILY_BROWSER:
            from openjarvis.tools.browser_safety import browser_tools_enabled

            if not browser_tools_enabled(app_config):
                return (
                    False,
                    "family_disabled",
                    "browser tools are disabled; set [tools.browser].enabled = true",
                )
            return True, "", ""
        if family in {FAMILY_SCREEN, FAMILY_APPLICATION, FAMILY_DESKTOP}:
            from openjarvis.tools.desktop_safety import desktop_tools_enabled

            if not desktop_tools_enabled(app_config):
                return (
                    False,
                    "family_disabled",
                    "desktop tools are disabled; set [tools.desktop].enabled = true",
                )
            return True, "", ""
        return True, "", ""

    def check(
        self,
        capability: Any,
        *,
        tools: Mapping[str, Any],
        app_config: Any = None,
        capability_policy: Any = None,
        agent_id: str = "jarvis",
        resource: str = "",
    ) -> CapabilityAvailability:
        """Check whether *capability* can run with the given toolkit/config."""
        name = str(capability or "").strip()
        route = self._routes.get(name)
        if route is None:
            return CapabilityAvailability(
                capability=name,
                available=False,
                reason=f"no route for capability '{name or '(empty)'}'",
                code="unknown_capability",
            )
        tool = tools.get(route.tool)
        if tool is None:
            return CapabilityAvailability(
                capability=name,
                available=False,
                tool=route.tool,
                family=route.family,
                reason=(
                    f"required tool '{route.tool}' is not available in this"
                    " task's toolkit"
                ),
                code="tool_missing",
            )
        # Config is the opt-in gate only when supplied.  Explicit tool objects
        # are the boundary otherwise (same contract as direct tool tests).
        if app_config is not None:
            allowed, code, reason = self._family_gate(route.family, app_config)
            if not allowed:
                return CapabilityAvailability(
                    capability=name,
                    available=False,
                    tool=route.tool,
                    family=route.family,
                    reason=reason,
                    code=code,
                )
        if capability_policy is not None:
            required: list[str] = list(route.requires)
            try:
                tool_spec = getattr(tool, "spec", None)
                for cap in getattr(tool_spec, "required_capabilities", ()) or ():
                    if cap not in required:
                        required.append(str(cap))
            except Exception:  # noqa: BLE001 - a broken spec must deny, not open
                required.append("tool:invoke")
            if not required:
                required.append("tool:invoke")
            for cap in required:
                try:
                    allowed = capability_policy.check(
                        agent_id, cap, resource or route.tool
                    )
                except Exception:  # noqa: BLE001 - broken policy denies
                    logger.warning(
                        "Capability policy raised for %s/%s; denying",
                        agent_id,
                        cap,
                        exc_info=True,
                    )
                    allowed = False
                if not allowed:
                    return CapabilityAvailability(
                        capability=name,
                        available=False,
                        tool=route.tool,
                        family=route.family,
                        reason=(
                            f"agent '{agent_id}' lacks capability '{cap}' for"
                            f" tool '{route.tool}'"
                        ),
                        code="capability_denied",
                    )
        return CapabilityAvailability(
            capability=name,
            available=True,
            tool=route.tool,
            family=route.family,
        )

    def available_capabilities(
        self,
        *,
        tools: Mapping[str, Any],
        app_config: Any = None,
        capability_policy: Any = None,
        agent_id: str = "jarvis",
    ) -> tuple[str, ...]:
        return tuple(
            route.capability
            for route in self._routes.values()
            if self.check(
                route.capability,
                tools=tools,
                app_config=app_config,
                capability_policy=capability_policy,
                agent_id=agent_id,
            ).available
        )


DEFAULT_ROUTER = CapabilityRouter()


__all__ = [
    "ALL_FAMILIES",
    "CAPABILITY_ROUTES",
    "CAP_APP_CONTEXT",
    "CAP_BROWSER_FILL",
    "CAP_BROWSER_OPEN",
    "CAP_BROWSER_READ",
    "CAP_BROWSER_SEARCH",
    "CAP_DESKTOP_ACTIVATE",
    "CAP_DESKTOP_CLICK",
    "CAP_DESKTOP_MOVE",
    "CAP_DESKTOP_SCROLL",
    "CAP_DESKTOP_TYPE",
    "CAP_DOCUMENT_OPEN",
    "CAP_SCREEN_OBSERVE",
    "CAP_SCREEN_UNDERSTAND",
    "CAP_WORKSPACE_ANALYZE",
    "CAP_WORKSPACE_LIST",
    "CAP_WORKSPACE_READ",
    "CAP_WORKSPACE_SEARCH",
    "CapabilityAvailability",
    "CapabilityRoute",
    "CapabilityRouter",
    "DEFAULT_ROUTER",
    "FAMILY_APPLICATION",
    "FAMILY_BROWSER",
    "FAMILY_DESKTOP",
    "FAMILY_SCREEN",
    "FAMILY_WORKSPACE",
]
