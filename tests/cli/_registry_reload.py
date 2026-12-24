"""Re-trigger registry decorators without destroying class identity.

``tests/conftest.py`` clears every registry before each test, but a module-level
``@register`` decorator only runs on first import. The CLI-serve tests need the
registries repopulated exactly as a fresh process would have them, so they reload
the modules that define registrations.

A blanket reload is wrong. It recreates *every* class object in the reloaded
module, so any other module still holding a reference to the old class silently
stops recognising its instances. Measured: reloading ``openjarvis.agents.errors``
gave the executor a fresh ``FatalError`` while its ``isinstance`` chain still
referenced the old one, so a fatal error was downgraded to ``retryable`` whenever
``tests/cli`` ran before ``tests/agents/test_executor_error_detail.py``. The same
failure mode broke ``DesktopBackendError``, ``MCPToolAdapter`` and ``AppContext``
identity when another test had imported those classes before a reload.

A module with no registrations has nothing to restore, so it is not reloaded.
For modules that do register, ``reload_preserving_identity`` keeps the original
class objects (and module-level singleton instances) in the module namespace and
in every registry after the reload. The decorators still run (repopulating the
cleared registries), but the rest of the process never observes a new class
object for an existing name.
"""

from __future__ import annotations

import sys

from openjarvis.core.registry import reload_preserving_identity

__all__ = ["reload_registers"]


def reload_registers(prefix: str, *, skip: tuple[str, ...] = ()) -> None:
    """Reload the submodules of *prefix* that actually define a registration."""
    for mod_name in list(sys.modules):
        if not mod_name.startswith(prefix) or mod_name.endswith("_stubs"):
            continue
        if mod_name.endswith("__init__") or mod_name in skip:
            continue
        module = sys.modules.get(mod_name)
        source = getattr(module, "__file__", None)
        if not source:
            continue
        try:
            with open(source, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        # Only a module that defines registrations has anything to re-run.
        if ".register(" not in text and "register_value(" not in text:
            continue
        try:
            reload_preserving_identity(module)
        except Exception:  # noqa: BLE001 - a broken module must not fail the test
            pass
