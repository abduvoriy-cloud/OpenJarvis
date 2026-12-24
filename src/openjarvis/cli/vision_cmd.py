"""``jarvis vision`` -- explicit local screen, camera, and image perception.

Every invocation names its source explicitly (``--image``, ``--screen``, or
``--camera``) or references a previously remembered observation with
``--follow-up``. There is no background capture and no silent camera opening.
Visual analysis uses the existing local vision provider and model router;
research is an explicit opt-in that reuses the existing web search tool.
"""

from __future__ import annotations

import json as json_mod
from typing import Any

import click

from openjarvis.core.config import load_config
from openjarvis.core.paths import get_config_dir
from openjarvis.engine import (
    EngineResolution,
    discover_engines,
    discover_models,
    resolve_engine,
)
from openjarvis.vision.capture import (
    VisionCaptureError,
    get_screen_capability,
    list_cameras,
)
from openjarvis.vision.inputs import VisionInputError
from openjarvis.vision.observations import (
    ObservationStoreError,
    VisualObservationStore,
    remove_linked_memory,
)
from openjarvis.vision.ocr import ocr_languages
from openjarvis.vision.provider import VisionInferenceError, VisionUnavailableError
from openjarvis.vision.service import VisionObservationNotFound, VisionService


def _emit_json(payload: Any) -> None:
    click.echo(json_mod.dumps(payload, indent=2, ensure_ascii=False, default=str))


def _resolve_runtime(
    config: Any,
    *,
    engine_key: str | None,
    model_name: str | None,
) -> tuple[str, Any]:
    """Resolve the configured local engine exactly like ``jarvis ask`` does."""
    from openjarvis.intelligence import merge_discovered_models, register_builtin_models

    register_builtin_models()
    effective_engine_key = engine_key or config.intelligence.preferred_engine or None
    selection_model = model_name or config.intelligence.default_model or None
    resolution = EngineResolution.coerce(
        resolve_engine(config, effective_engine_key, model=selection_model)
    )
    if resolution.engine is None:
        raise click.ClickException(
            "No inference engine is available for vision. "
            + str(resolution.reason or "Start Ollama and try again.")
        )
    engine_name, engine = resolution.as_tuple()
    all_engines = discover_engines(config)
    all_models = discover_models(all_engines)
    for current_engine, model_ids in all_models.items():
        merge_discovered_models(current_engine, model_ids)
    return engine_name, engine


def _human_result(result: Any, *, ocr_only: bool) -> None:
    if ocr_only:
        if result.answer:
            click.echo(result.answer)
    else:
        click.echo(result.answer)
    if result.sources:
        click.echo()
        click.echo("Sources:")
        for index, item in enumerate(result.sources, start=1):
            title = item.get("title") or item.get("url") or "source"
            click.echo(f"[{index}] {title} - {item.get('url') or ''}")
    if result.observation_id:
        suffix = (
            f" (native memory record {result.memory_record_id})"
            if result.memory_record_id
            else ""
        )
        click.echo(
            f"Remembered visual observation {result.observation_id}{suffix}",
            err=True,
        )
    for warning in result.warnings:
        click.echo(f"Warning: {warning}", err=True)


def _format_observation_line(record: dict[str, Any]) -> str:
    question = str(record.get("question") or "").replace("\n", " ")
    answer = str(record.get("answer") or "").replace("\n", " ")
    linked = str(record.get("linked_memory_id") or "")
    return (
        f"{record.get('id')}  "
        f"{str(record.get('created_at_iso') or '')[:19]}  "
        f"[{record.get('source') or 'image'}]  "
        f"{question[:70]}"
        + (f" -> {answer[:100]}" if answer else "")
        + (f"  (memory {linked})" if linked else "")
    )


@click.group("vision")
def vision() -> None:
    """Look at images, the screen, or the camera with local vision."""


@vision.command("ask")
@click.argument("question", nargs=-1)
@click.option(
    "-i",
    "--image",
    "image_paths",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Local image file to analyze. Repeatable (up to 4 images).",
)
@click.option(
    "-S",
    "--screen",
    "capture_screen",
    is_flag=True,
    help="Capture the current screen once and include local OCR context.",
)
@click.option(
    "--camera",
    "capture_camera",
    is_flag=True,
    help="Capture one frame from a camera now (never runs implicitly).",
)
@click.option(
    "--camera-device",
    "camera_device",
    default="",
    help="Camera index, device id, or name substring (default: first enabled).",
)
@click.option(
    "--follow-up",
    "follow_up",
    default="",
    help="Ask a follow-up about a remembered observation id.",
)
@click.option(
    "--no-ocr",
    "no_ocr",
    is_flag=True,
    help="Skip local OCR context for this request.",
)
@click.option(
    "--ocr-only",
    "ocr_only",
    is_flag=True,
    help="Return only the local OCR text; no vision model is invoked.",
)
@click.option(
    "--remember",
    is_flag=True,
    help="Store the image and analysis under the OpenJarvis home and link it to memory.",
)
@click.option(
    "--research",
    is_flag=True,
    help="After visual analysis, search the web and synthesize an answer with sources.",
)
@click.option(
    "--research-query",
    default="",
    help="Override the web search query used with --research.",
)
@click.option(
    "--project",
    default="",
    help="Project scope for the native memory link when --remember is used.",
)
@click.option(
    "-m",
    "--model",
    "model_name",
    default=None,
    help="Preferred local vision model (must be installed with vision capability).",
)
@click.option(
    "--engine",
    "engine_key",
    default=None,
    help="Local inference engine key (default: configured preferred engine).",
)
@click.option(
    "--region",
    "region",
    default="",
    help="Screen crop region as X,Y,W,H (only with --screen; minimal capture).",
)
@click.option(
    "--ocr-first",
    "ocr_first",
    is_flag=True,
    help="Answer from confident local OCR first; fall back to the vision model otherwise.",
)
@click.option(
    "--timeout",
    "timeout",
    type=float,
    default=180.0,
    show_default=True,
    help="Total visual request timeout in seconds (0.1-1800).",
)
@click.option("--temperature", type=float, default=0.2, show_default=True)
@click.option("--max-tokens", type=int, default=1024, show_default=True)
@click.option("--json", "output_json", is_flag=True, help="Output JSON.")
def vision_ask(
    question: tuple[str, ...],
    image_paths: tuple[str, ...],
    capture_screen: bool,
    capture_camera: bool,
    camera_device: str,
    follow_up: str,
    no_ocr: bool,
    ocr_only: bool,
    remember: bool,
    research: bool,
    research_query: str,
    project: str,
    model_name: str | None,
    engine_key: str | None,
    region: str,
    ocr_first: bool,
    timeout: float,
    temperature: float,
    max_tokens: int,
    output_json: bool,
) -> None:
    """Analyze an image, the current screen, or one camera frame."""
    if capture_screen and capture_camera:
        raise click.ClickException("Choose either --screen or --camera, not both.")
    if camera_device and not capture_camera and not follow_up:
        raise click.ClickException("--camera-device requires --camera.")
    if image_paths and capture_screen:
        raise click.ClickException("Choose either --image or --screen, not both.")
    if image_paths and capture_camera:
        raise click.ClickException("Choose either --image or --camera, not both.")
    if research and ocr_only:
        raise click.ClickException("--research cannot be combined with --ocr-only.")
    if region and not capture_screen:
        raise click.ClickException("--region requires --screen.")
    config = load_config()
    preferred_model = model_name or config.intelligence.default_model or ""
    try:
        if ocr_only:
            service = VisionService(None, "", config=config)
        else:
            engine_name, engine = _resolve_runtime(
                config,
                engine_key=engine_key,
                model_name=model_name,
            )
            service = VisionService(engine, engine_name, config=config)
        source = "screen" if capture_screen else "camera" if capture_camera else "image"
        result = service.analyze(
            question=" ".join(question),
            image_paths=image_paths,
            source=source,
            camera_device=camera_device or None,
            follow_up=follow_up,
            include_ocr=not no_ocr,
            ocr_only=ocr_only,
            remember=remember,
            research=research,
            research_query=research_query,
            project=project,
            preferred_model=preferred_model,
            strict_model=bool((model_name or "").strip()),
            temperature=temperature,
            max_tokens=max_tokens,
            region=region or None,
            ocr_first=ocr_first,
            timeout=timeout,
        )
    except (
        VisionCaptureError,
        VisionInputError,
        VisionUnavailableError,
        VisionInferenceError,
        VisionObservationNotFound,
        ObservationStoreError,
    ) as exc:
        raise click.ClickException(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - surface engine/connection errors cleanly
        from openjarvis.engine import EngineConnectionError

        if isinstance(exc, EngineConnectionError):
            raise click.ClickException(f"Engine error: {exc}") from exc
        raise
    if output_json:
        _emit_json(result.to_dict())
    else:
        _human_result(result, ocr_only=ocr_only)
        if ocr_only and not result.answer:
            reason = "; ".join(result.warnings) or "OCR did not recognize any text."
            raise click.ClickException(reason)


@vision.command("cameras")
@click.option("--json", "output_json", is_flag=True, help="Output JSON.")
def vision_cameras(output_json: bool) -> None:
    """List available cameras without opening them."""
    try:
        cameras = list_cameras()
    except VisionCaptureError as exc:
        raise click.ClickException(str(exc)) from exc
    payload = {"cameras": [item.to_dict() for item in cameras], "count": len(cameras)}
    if output_json:
        _emit_json(payload)
        return
    if not cameras:
        click.echo("No camera devices were found.")
        return
    for item in cameras:
        state = "enabled" if item.enabled else "disabled"
        click.echo(f"{item.index}: {item.name} ({state}) - {item.device_id}")


@vision.command("status")
@click.option("--json", "output_json", is_flag=True, help="Output JSON.")
def vision_status(output_json: bool) -> None:
    """Show screen capture, camera, OCR, and visual-memory availability."""
    screen = get_screen_capability()
    camera_payload: dict[str, Any] = {"available": False, "cameras": [], "reason": ""}
    try:
        cameras = list_cameras()
        camera_payload = {
            "available": bool(cameras),
            "cameras": [item.to_dict() for item in cameras],
            "reason": "" if cameras else "no camera device is available",
        }
    except VisionCaptureError as exc:
        camera_payload["reason"] = str(exc)
    ocr = ocr_languages()
    store = VisualObservationStore()
    try:
        stored_count = store.count()
        store_error = ""
    except ObservationStoreError as exc:
        stored_count = 0
        store_error = str(exc)
    payload = {
        "screen": screen,
        "camera": camera_payload,
        "ocr": ocr,
        "visual_memory": {
            "root": str(get_config_dir() / "vision"),
            "stored_observations": stored_count,
            "error": store_error,
        },
        "simulated": False,
    }
    if output_json:
        _emit_json(payload)
        return
    click.echo(
        f"Screen: {'available' if screen.get('available') else 'unavailable'} "
        f"({screen.get('backend') or 'no backend'})"
        + (f" - {screen.get('reason')}" if screen.get("reason") else "")
    )
    cameras = camera_payload.get("cameras") or []
    if cameras:
        names = ", ".join(f"{item['index']}:{item['name']}" for item in cameras)
        click.echo(f"Cameras: {names}")
    else:
        click.echo(
            "Cameras: none"
            + (
                f" ({camera_payload.get('reason')})"
                if camera_payload.get("reason")
                else ""
            )
        )
    languages = ", ".join(item["tag"] for item in ocr.get("languages") or [])
    click.echo(
        f"OCR: {'available' if ocr.get('available') else 'unavailable'}"
        + (f" [{languages}]" if languages else "")
        + (f" - {ocr.get('reason')}" if ocr.get("reason") else "")
    )
    click.echo(
        f"Visual memory: {stored_count} stored observation(s) under {store.root}"
        + (f" - {store_error}" if store_error else "")
    )


@vision.command("observations")
@click.option("--limit", type=int, default=10, show_default=True)
@click.option("--json", "output_json", is_flag=True, help="Output JSON.")
def vision_observations(limit: int, output_json: bool) -> None:
    """List explicitly remembered visual observations (newest first)."""
    store = VisualObservationStore()
    try:
        records = store.list(limit=limit)
    except ObservationStoreError as exc:
        raise click.ClickException(str(exc)) from exc
    if output_json:
        _emit_json(
            {"observations": records, "count": len(records), "root": str(store.root)}
        )
        return
    if not records:
        click.echo("No remembered visual observations.")
        return
    for record in records:
        click.echo(_format_observation_line(record))


@vision.command("show")
@click.argument("observation_id")
@click.option("--json", "output_json", is_flag=True, help="Output JSON.")
def vision_show(observation_id: str, output_json: bool) -> None:
    """Show one remembered visual observation."""
    store = VisualObservationStore()
    try:
        record = store.get(observation_id)
    except ObservationStoreError as exc:
        raise click.ClickException(str(exc)) from exc
    if record is None:
        raise click.ClickException(
            f"Visual observation {observation_id!r} was not found."
        )
    if output_json:
        _emit_json(record)
        return
    click.echo(f"Observation: {record.get('id')}")
    click.echo(f"Created: {record.get('created_at_iso')}")
    click.echo(f"Source: {record.get('source')}")
    if record.get("linked_memory_id"):
        click.echo(f"Native memory record: {record.get('linked_memory_id')}")
    click.echo(f"Question: {record.get('question')}")
    click.echo(f"Answer: {record.get('answer')}")
    ocr = record.get("ocr") if isinstance(record.get("ocr"), dict) else {}
    lines = ocr.get("lines") if isinstance(ocr.get("lines"), list) else []
    if lines:
        click.echo(f"OCR lines: {len(lines)}")
        for line in lines[:20]:
            if isinstance(line, dict) and line.get("text"):
                click.echo(f"  {line['text']}")


@vision.command("forget")
@click.argument("observation_id")
@click.option(
    "--with-memory",
    "with_memory",
    is_flag=True,
    help="Also remove the linked summary from the native memory fact store.",
)
@click.option("--json", "output_json", is_flag=True, help="Output JSON.")
def vision_forget(observation_id: str, with_memory: bool, output_json: bool) -> None:
    """Delete one remembered visual observation and its stored image."""
    store = VisualObservationStore()
    try:
        removed = store.forget(observation_id)
    except ObservationStoreError as exc:
        raise click.ClickException(str(exc)) from exc
    if removed is None:
        raise click.ClickException(
            f"Visual observation {observation_id!r} was not found."
        )
    removed_memory = 0
    if with_memory:
        removed_memory = remove_linked_memory(load_config(), observation_id)
    payload = {
        "removed": removed.get("id"),
        "memory_records_removed": removed_memory,
        "linked_memory_id": removed.get("linked_memory_id") or "",
    }
    if output_json:
        _emit_json(payload)
        return
    click.echo(f"Removed visual observation {removed.get('id')}.")
    if with_memory:
        click.echo(f"Removed {removed_memory} linked native memory record(s).")
    elif removed.get("linked_memory_id"):
        click.echo(
            "The linked native memory record was kept; pass --with-memory to remove it."
        )


__all__ = ["vision"]
