"""Code interpreter tool — Python execution with AST validation + hardening.

Security model (defense in depth):

1. **AST allowlist validation** (this module) rejects code *before* it runs:
   imports outside a small supported set, private-attribute walks, and calls to
   ``eval``/``exec``/``compile``/``__import__``/``open``/``getattr`` &c. This
   replaces the old substring blocklist, which was trivially bypassed (e.g.
   ``getattr(__builtins__, 'sys'+'tem')`` or a simple space: ``eval ('...')``).
2. **Isolated interpreter** — the child runs with ``-I -B -S`` (isolated mode,
   no ``.pyc``, no ``site``), a sanitized environment, and, on POSIX, resource
   limits (CPU + address space + no new files) applied in a ``preexec_fn``.
3. **Outer sandbox** — on a server this tool should run inside the Docker
   sandbox (see ``code_interpreter_docker`` / ``deploy/docker/Dockerfile.sandbox``)
   or be disabled entirely. AST validation is a filter, not a jail: the Docker
   boundary is the real containment for untrusted code.

Platform differences (these are real, not cosmetic):

* **POSIX** — the child gets a new session, ``RLIMIT_CPU`` = 10 s,
  ``RLIMIT_AS`` = 512 MB and ``RLIMIT_FSIZE`` = 0.
* **Windows** — there is no ``resource`` module and no ``preexec_fn``, so
  **none of those limits are installed**, and a Job Object memory cap is not
  enforced on every host (measured here: 2 GB allocated under a 256 MB limit).
  What still applies is the AST filter, the isolated interpreter, the sanitized
  environment, the output cap and the wall-clock timeout — which does kill the
  process, including the extra child the ``python.exe`` launcher creates
  (measured). A CPU- or memory-hungry program can therefore still consume this
  machine's resources for up to ``timeout`` seconds. For untrusted code on
  Windows use ``code_interpreter_docker``, whose container has real memory,
  CPU, PID and network limits.
"""

from __future__ import annotations

import ast
import logging
import os
import string
import subprocess
import sys
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

#: Set once a run has reported that this platform applies no rlimits. The
#: warning is security-relevant, so it must be visible; it is also unavoidable
#: on Windows, so it must not repeat for every snippet.
_warned_about_limits = False

# Keep the supported import surface deliberately small. A denylist is not
# sufficient here: otherwise an apparently harmless module can re-export a
# dangerous one (for example ``platform.os.system``), and alternate file APIs
# such as ``io.open`` remain available.
_ALLOWED_IMPORTS = frozenset({"json", "math", "time"})

# Names that must never be referenced or called (escape / IO primitives).
_BLOCKED_NAMES = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "memoryview",
        "help",
    }
)


class UnsafeCodeError(ValueError):
    """Raised when submitted code fails AST validation."""


#: ``str.format``/``str.format_map`` resolve attribute and item access inside
#: the *template string*, so the AST never sees an ``Attribute`` node for
#: ``"{0.__class__}".format(1)``. Only a literal template can be inspected;
#: calls/attribute access on anything computed fail closed.
_FORMAT_TEMPLATE_METHODS = frozenset({"format", "format_map"})


def _check_format_field(field_name: str) -> None:
    """Apply the private-attribute rule to one replacement field name."""
    source = field_name.strip()
    # A numeric first component (``0.__class__``) is valid for str.format but
    # not a Python expression (``0.`` lexes as a float), so rewrite the index
    # to a plain name before parsing; the attribute chain is what matters.
    digits = 0
    while digits < len(source) and source[digits].isdigit():
        digits += 1
    if digits:
        source = "_arg" + source[digits:]
    try:
        expr = ast.parse(source, mode="eval")
    except SyntaxError as exc:
        raise UnsafeCodeError(
            f"format field '{field_name}' could not be validated"
        ) from exc
    for node in ast.walk(expr):
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise UnsafeCodeError(
                f"private attribute access '{node.attr}' in format field blocked"
            )
        if isinstance(node, ast.Name):
            if node.id in _BLOCKED_NAMES:
                raise UnsafeCodeError(
                    f"use of '{node.id}' in format field is not allowed"
                )
            if node.id.startswith("__") and node.id.endswith("__"):
                raise UnsafeCodeError(
                    f"dunder name '{node.id}' in format field is not allowed"
                )


def _check_format_template(template: str) -> None:
    """Reject format templates that traverse private attributes.

    Uses :class:`string.Formatter`, the reference parser for the same grammar
    the interpreter runs, and recurses into nested format specs
    (``"{0:{1.__class__}}"``).
    """
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError:
        # Malformed templates raise at run time; they cannot execute.
        return
    for _literal, field_name, format_spec, _conversion in parsed:
        if field_name:
            _check_format_field(field_name)
        if format_spec:
            _check_format_template(format_spec)


def _validate_ast(code: str) -> None:
    """Reject code that could escape the interpreter or perform IO.

    Raises :class:`UnsafeCodeError` (or ``SyntaxError``) on anything unsafe.
    Blocking is by *structure*, not by string matching, so obfuscation such as
    ``getattr(x, 'sys'+'tem')`` or spacing tricks cannot slip through.
    """
    tree = ast.parse(code, mode="exec")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _ALLOWED_IMPORTS:
                    raise UnsafeCodeError(f"import of '{alias.name}' is not allowed")
        elif isinstance(node, ast.ImportFrom):
            if node.module not in _ALLOWED_IMPORTS or any(
                alias.name == "*" for alias in node.names
            ):
                raise UnsafeCodeError(f"import from '{node.module}' is not allowed")
        elif isinstance(node, ast.Attribute):
            # Private attributes include both dunder escape chains and module
            # implementation details that may expose imported capabilities.
            if node.attr.startswith("_"):
                raise UnsafeCodeError(f"private attribute access '{node.attr}' blocked")
            if node.attr in _FORMAT_TEMPLATE_METHODS:
                # The template must be a literal so it can be parsed below;
                # a computed template (variable, concatenation, ``str.format``)
                # cannot be checked and is refused.
                receiver = node.value
                if not (
                    isinstance(receiver, ast.Constant)
                    and isinstance(receiver.value, str)
                ):
                    raise UnsafeCodeError(
                        f"'{node.attr}' on a non-literal template is not allowed"
                    )
        elif isinstance(node, ast.Name):
            if node.id in _BLOCKED_NAMES:
                raise UnsafeCodeError(f"use of '{node.id}' is not allowed")
            if node.id.startswith("__") and node.id.endswith("__"):
                raise UnsafeCodeError(f"dunder name '{node.id}' is not allowed")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # ``.{field}`` syntax hides attribute access inside the string.
            _check_format_template(node.value)


def _child_limits() -> None:  # pragma: no cover - POSIX-only, runs in child
    """Apply resource limits in the forked child before exec (POSIX only)."""
    import resource

    # Apply each protection independently. Some platforms expose a resource
    # constant but reject changes to it (notably RLIMIT_AS on macOS); that must
    # not prevent the remaining supported limits from being installed.
    try:
        os.setsid()
    except OSError:
        pass
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    except (OSError, ValueError):
        pass
    try:
        _mem = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (_mem, _mem))
    except (OSError, ValueError):
        pass
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    except (OSError, ValueError):
        pass


def _warn_once_about_limits(timeout: int) -> None:
    """Say once that this platform installs no rlimits.

    The POSIX path silently had CPU/address-space/file-size limits while the
    Windows path silently had none. The AST filter is not a resource bound, so
    the difference changes what a runaway snippet can do to the host. One
    warning per process is enough to make that visible without repeating for
    every call.
    """
    global _warned_about_limits
    if _warned_about_limits:
        return
    _warned_about_limits = True
    logger.warning(
        "code_interpreter applies no OS resource limits on %s: RLIMIT_CPU, "
        "RLIMIT_AS and RLIMIT_FSIZE are POSIX-only. The AST filter, isolated "
        "interpreter and %ss wall-clock timeout still apply, but a "
        "memory-hungry program can consume this machine until then. Use "
        "code_interpreter_docker for untrusted code.",
        os.name,
        timeout,
    )


# Small models otherwise invent a result when nothing was printed.
_NO_OUTPUT = (
    "(no output) Nothing was printed, so there is no result yet."
    " Call print() on the value you need and run again; do not guess the answer."
)


@ToolRegistry.register("code_interpreter")
class CodeInterpreterTool(BaseTool):
    """Execute Python code after AST validation, in a hardened subprocess."""

    tool_id = "code_interpreter"

    def __init__(self, timeout: int = 30, max_output: int = 10000):
        self._timeout = timeout
        self._max_output = max_output

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="code_interpreter",
            required_capabilities=["code:execute"],
            description=(
                "Execute Python code and return what it prints"
                " (use print() to see results)."
                " Code is AST-validated and runs in a hardened, isolated"
                " subprocess (no imports of os/sys/subprocess/network, no"
                " file IO, no eval/exec)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Python code to execute.",
                    },
                },
                "required": ["code"],
            },
            category="code",
            # Code execution is a side-effecting action, so it is approved by
            # the user like `shell_exec` and `git_commit`. It used to run
            # unasked even though it spawns an interpreter on this machine.
            requires_confirmation=True,
            metadata={"structured_allow_object_text": True},
        )

    def execute(self, **params: Any) -> ToolResult:
        code = params.get("code", "")
        if not code:
            return ToolResult(
                tool_name="code_interpreter",
                content="No code provided.",
                success=False,
            )

        # Security check — reject before running, by AST structure.
        try:
            _validate_ast(code)
        except SyntaxError as exc:
            return ToolResult(
                tool_name="code_interpreter",
                content=f"SyntaxError: {exc}",
                success=False,
            )
        except UnsafeCodeError as exc:
            return ToolResult(
                tool_name="code_interpreter",
                content=f"Blocked by code validation: {exc}",
                success=False,
            )

        # Sanitized environment — drop inherited secrets/tokens.
        safe_env = {
            "PATH": os.environ.get("PATH", ""),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }
        # ``preexec_fn`` only exists / is safe on POSIX.
        preexec = _child_limits if os.name == "posix" else None
        if preexec is None:
            _warn_once_about_limits(self._timeout)

        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-S", "-c", code],
                capture_output=True,
                text=True,
                timeout=self._timeout,
                env=safe_env,
                cwd=os.environ.get("OPENJARVIS_CODE_CWD") or None,
                preexec_fn=preexec,  # noqa: PLW1509 - intentional child hardening
            )
            output = result.stdout
            if result.stderr:
                output += ("\n" if output else "") + result.stderr
            if len(output) > self._max_output:
                output = output[: self._max_output] + "\n... (output truncated)"
            return ToolResult(
                tool_name="code_interpreter",
                content=output or _NO_OUTPUT,
                success=result.returncode == 0,
                metadata={"returncode": result.returncode},
            )
        except subprocess.TimeoutExpired:
            return ToolResult(
                tool_name="code_interpreter",
                content=f"Execution timed out after {self._timeout} seconds.",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="code_interpreter",
                content=f"Execution error: {exc}",
                success=False,
            )

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Verify a code interpretation without re-executing the code.

        Python code execution side effects are transient and not independently
        observable without re-running the code. Since re-execution is
        prohibited (it would repeat side effects and may produce different
        results), there is no trustworthy execution record to validate
        against. The tool's own result fields (stdout, stderr, returncode)
        are self-reported and cannot be independently confirmed.

        Returns NOT_VERIFIED honestly. This verifier:
          - Never re-executes Python code
          - Never creates a subprocess
          - Never invokes a shell
          - Never makes network requests
          - Never introduces additional side effects
        """
        return VerificationResult()


_register_builtin_verifier_safely(
    CodeInterpreterTool,
    "_verify_with_context",
    "code_interpreter.read_back",
)


__all__ = ["CodeInterpreterTool", "UnsafeCodeError"]
