"""Local engine adapter for visual understanding using existing routing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from openjarvis.core.types import Message, Role
from openjarvis.orchestration.capabilities import (
    available_models,
    engine_wrapper_chain,
    is_local_engine,
    unwrap_engine,
)
from openjarvis.orchestration.router import ModelRouter, TaskRequirements
from openjarvis.vision.inputs import VisionRequest


class VisionUnavailableError(RuntimeError):
    """No installed local model has positively demonstrated vision support."""


class VisionInferenceError(RuntimeError):
    """All eligible local vision inference attempts failed."""


@dataclass(frozen=True, slots=True)
class VisionResult:
    """Text answer and transparent model identity for one visual request."""

    content: str
    engine: str
    requested_model: str
    actual_model: str = ""
    model_identity_source: str = "unreported"
    routing: Mapping[str, Any] = field(default_factory=dict)
    fallback_events: Sequence[str] = field(default_factory=tuple)
    usage: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "model": self.actual_model,
            "engine": self.engine,
            "requested_model": self.requested_model,
            "actual_model": self.actual_model,
            "model_identity_source": self.model_identity_source,
            "routing": dict(self.routing),
            "fallback_events": list(self.fallback_events),
            "usage": dict(self.usage),
        }


class LocalEngineVisionProvider:
    """Use the existing engine and ModelRouter; never route an image to cloud."""

    def __init__(
        self,
        engine: Any,
        *,
        engine_key: str,
        router: ModelRouter | None = None,
    ) -> None:
        if not is_local_engine(engine_key):
            raise VisionUnavailableError(
                "visual input requires a local inference engine"
            )
        if engine_key.strip().lower() != "ollama":
            raise VisionUnavailableError(
                "no validated image transport adapter exists for this local engine"
            )
        endpoint = ""
        for current in engine_wrapper_chain(engine):
            endpoint = next(
                (
                    value
                    for attr in ("_host", "base_url", "host", "_base_url")
                    if isinstance((value := getattr(current, attr, None)), str)
                    and value
                ),
                "",
            )
            if endpoint:
                break
        try:
            hostname = urlparse(endpoint).hostname if endpoint else None
        except ValueError:
            hostname = None
        if hostname not in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} and not (
            isinstance(hostname, str) and hostname.startswith("127.")
        ):
            raise VisionUnavailableError(
                "Ollama visual inference requires a loopback endpoint"
            )
        self._engine = engine
        self._engine_key = engine_key
        self._router = router or ModelRouter()

    def _candidates(self) -> list[Any]:
        # Capability probing is read-only, so use the underlying engine. The
        # outer wrapper in ``self._engine`` still handles inference so
        # telemetry and guardrail scanning remain enforced.
        capability_engine = unwrap_engine(self._engine)
        return [
            candidate
            for candidate in available_models(capability_engine, self._engine_key)
            if candidate.local and candidate.supports_vision is True
        ]

    def vision_candidates(self) -> tuple[Any, ...]:
        """Return the installed local models with confirmed vision support."""
        return tuple(self._candidates())

    def select_model(self, *, preferred_model: str = "") -> Any:
        """Select a confirmed local vision model without running inference."""
        candidates = self._candidates()
        if not candidates:
            raise VisionUnavailableError(
                "no available local model has confirmed vision capability"
            )
        preferred = [item for item in candidates if item.model_id == preferred_model]
        decision = self._router.route_from_ids(
            TaskRequirements(needs_vision=True, allow_cloud=False, prefer="speed"),
            preferred or candidates,
        )
        if not decision.ok:
            raise VisionUnavailableError(
                "no available local model satisfies the vision request"
            )
        return decision

    def understand(
        self,
        request: VisionRequest,
        *,
        preferred_model: str = "",
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> VisionResult:
        candidates = self._candidates()
        if not candidates:
            raise VisionUnavailableError(
                "no available local model has confirmed vision capability"
            )
        requirements = TaskRequirements(
            needs_vision=True,
            allow_cloud=False,
            prefer="speed",
        )
        tried: set[str] = set()
        failures: list[str] = []
        # One bounded local fallback is enough to recover a bad model load
        # without causing a cascade of cold starts on small hardware.
        for _attempt in range(min(2, len(candidates))):
            remaining = [item for item in candidates if item.model_id not in tried]
            preferred = [item for item in remaining if item.model_id == preferred_model]
            decision = self._router.route_from_ids(
                requirements,
                preferred or remaining,
            )
            if not decision.ok:
                break
            model_id = decision.model_id
            tried.add(model_id)
            messages = list(request.history)
            messages.append(
                Message(
                    role=Role.USER,
                    content=request.prompt,
                    images=[image.data_base64 for image in request.images],
                )
            )
            try:
                response = self._engine.generate(
                    messages,
                    model=model_id,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except Exception as exc:  # noqa: BLE001 - try one eligible local model
                failures.append(f"{model_id}: {type(exc).__name__}: {exc}")
                continue
            if not isinstance(response, Mapping) or not isinstance(
                response.get("content"), str
            ):
                failures.append(f"{model_id}: provider returned an invalid response")
                continue
            if not response["content"].strip():
                failures.append(f"{model_id}: provider returned an empty visual answer")
                continue
            actual_model = response.get("model")
            actual_model = actual_model.strip() if isinstance(actual_model, str) else ""
            return VisionResult(
                content=response["content"],
                engine=self._engine_key,
                requested_model=model_id,
                actual_model=actual_model,
                model_identity_source="provider" if actual_model else "unreported",
                routing=decision.to_dict(),
                fallback_events=tuple(failures),
                usage=(
                    response.get("usage", {})
                    if isinstance(response.get("usage", {}), Mapping)
                    else {}
                ),
            )
        detail = "; ".join(failures) or "no eligible candidate could be selected"
        raise VisionInferenceError(f"local visual inference failed: {detail}")


__all__ = [
    "LocalEngineVisionProvider",
    "VisionInferenceError",
    "VisionResult",
    "VisionUnavailableError",
]
