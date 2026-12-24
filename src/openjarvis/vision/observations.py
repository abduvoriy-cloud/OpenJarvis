"""Opt-in visual observation retention and bridge into native memory.

Nothing is persisted unless the user passes ``--remember`` (or calls
``VisualObservationStore.save`` explicitly). Stored observations live under
``<OPENJARVIS_HOME>/vision``: one image file per observation plus a bounded JSON
index. A summary can be written to the existing native fact store through
``MemoryIntelligence`` so normal Memory/context retrieval can surface it later.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openjarvis.core.paths import get_config_dir
from openjarvis.memory.intelligence import MemoryIntelligence
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.store import KIND_EVENT, create_fact_store
from openjarvis.vision.inputs import MAX_IMAGE_BYTES, ImageInput, VisionInputError

MAX_STORED_OBSERVATIONS = 50
_OBSERVATION_ID_RE = re.compile(r"^[a-f0-9]{6,32}$")

_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
}


class ObservationStoreError(RuntimeError):
    """A stored visual observation could not be read or written safely."""


def _clip(value: Any, limit: int) -> str:
    text = str(value if value is not None else "")
    if len(text) > limit:
        return text[: limit - 1] + "\u2026"
    return text


def _valid_id(value: Any) -> str:
    candidate = str(value or "").strip().lower()
    if not _OBSERVATION_ID_RE.match(candidate):
        return ""
    return candidate


def default_observation_root() -> Path:
    return get_config_dir() / "vision"


class VisualObservationStore:
    """Bounded on-disk store for explicitly remembered visual observations."""

    def __init__(
        self,
        root: str | os.PathLike[str] | None = None,
        *,
        max_entries: int = MAX_STORED_OBSERVATIONS,
    ) -> None:
        self._root = Path(root) if root is not None else default_observation_root()
        self._index_path = self._root / "observations.json"
        self._images_dir = self._root / "images"
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.RLock()

    @property
    def root(self) -> Path:
        return self._root

    def _read_index(self) -> list[dict[str, Any]]:
        if not self._index_path.exists():
            return []
        try:
            raw = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ObservationStoreError(
                f"visual observation index is unreadable: {exc}"
            ) from exc
        if not isinstance(raw, list):
            raise ObservationStoreError("visual observation index is not a list")
        return [item for item in raw if isinstance(item, dict)]

    def _write_index(self, records: list[dict[str, Any]]) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=".observations_", suffix=".tmp", dir=str(self._root)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(records, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self._index_path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def _image_path(self, record: dict[str, Any]) -> Path | None:
        filename = str(record.get("image_file") or "")
        if not filename or Path(filename).name != filename:
            return None
        return self._images_dir / filename

    def _unlink_record_image(self, record: dict[str, Any]) -> None:
        path = self._image_path(record)
        if path is None:
            return
        try:
            path.unlink()
        except OSError:
            pass

    def save(
        self,
        image: ImageInput,
        *,
        source: str,
        question: str,
        answer: str,
        model: dict[str, Any] | None = None,
        ocr: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        linked_memory_id: str = "",
    ) -> dict[str, Any]:
        """Persist one image and its bounded analysis metadata."""
        try:
            data = base64.b64decode(image.data_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ObservationStoreError(
                "observation image is not valid base64"
            ) from exc
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise ObservationStoreError("observation image is empty or too large")
        extension = _EXTENSIONS.get(image.mime_type, ".img")
        now = time.time()
        observation_id = uuid.uuid4().hex[:12]
        filename = f"{observation_id}{extension}"
        record: dict[str, Any] = {
            "id": observation_id,
            "created_at": now,
            "created_at_iso": datetime.fromtimestamp(now, timezone.utc).isoformat(
                timespec="seconds"
            ),
            "source": _clip(source, 40),
            "question": _clip(question, 2000),
            "answer": _clip(answer, 6000),
            "model": dict(model or {}) if isinstance(model, dict) else {},
            "ocr": ocr if isinstance(ocr, dict) else {},
            "image": {
                "file": filename,
                "mime_type": image.mime_type,
                "size_bytes": image.size_bytes,
            },
            "image_file": filename,
            "metadata": metadata if isinstance(metadata, dict) else {},
            "linked_memory_id": _clip(linked_memory_id, 80),
        }
        with self._lock:
            records = self._read_index()
            self._images_dir.mkdir(parents=True, exist_ok=True)
            target = self._images_dir / filename
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{observation_id}_",
                suffix=extension,
                dir=str(self._images_dir),
            )
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, target)
            except Exception:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
                raise
            records.append(record)
            pruned: list[dict[str, Any]] = []
            if len(records) > self._max_entries:
                overflow = len(records) - self._max_entries
                pruned = records[:overflow]
                records = records[overflow:]
            try:
                self._write_index(records)
            except Exception:
                try:
                    target.unlink()
                except OSError:
                    pass
                raise
            for old in pruned:
                self._unlink_record_image(old)
        return json.loads(json.dumps(record))

    def list(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Return stored observation records, newest first."""
        with self._lock:
            records = self._read_index()
        records.sort(
            key=lambda item: float(item.get("created_at") or 0.0), reverse=True
        )
        cap = max(1, int(limit))
        return [json.loads(json.dumps(item)) for item in records[:cap]]

    def count(self) -> int:
        with self._lock:
            return len(self._read_index())

    def get(self, observation_id: str) -> dict[str, Any] | None:
        wanted = _valid_id(observation_id)
        if not wanted:
            return None
        with self._lock:
            for record in self._read_index():
                if str(record.get("id") or "").lower() == wanted:
                    return json.loads(json.dumps(record))
        return None

    def image_input(self, observation_id: str) -> ImageInput:
        record = self.get(observation_id)
        if record is None:
            raise ObservationStoreError(
                f"visual observation {observation_id!r} was not found"
            )
        path = self._image_path(record)
        if path is None:
            raise ObservationStoreError("stored observation has no valid image file")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ObservationStoreError(
                f"stored observation image could not be read: {exc}"
            ) from exc
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise ObservationStoreError(
                "stored observation image is empty or too large"
            )
        try:
            return ImageInput.from_bytes(data, source_name=path.name)
        except VisionInputError as exc:
            raise ObservationStoreError(
                f"stored observation image is invalid: {exc}"
            ) from exc

    def update_memory_link(self, observation_id: str, record_id: str) -> bool:
        wanted = _valid_id(observation_id)
        if not wanted:
            return False
        with self._lock:
            records = self._read_index()
            changed = False
            for record in records:
                if str(record.get("id") or "").lower() == wanted:
                    record["linked_memory_id"] = _clip(record_id, 80)
                    changed = True
                    break
            if changed:
                self._write_index(records)
            return changed

    def forget(self, observation_id: str) -> dict[str, Any] | None:
        """Remove one stored observation and its image; never touches memory."""
        wanted = _valid_id(observation_id)
        if not wanted:
            return None
        with self._lock:
            records = self._read_index()
            removed = next(
                (
                    item
                    for item in records
                    if str(item.get("id") or "").lower() == wanted
                ),
                None,
            )
            if removed is None:
                return None
            remaining = [
                item for item in records if str(item.get("id") or "").lower() != wanted
            ]
            self._write_index(remaining)
            self._unlink_record_image(removed)
            return json.loads(json.dumps(removed))


def observation_summary_text(observation: dict[str, Any]) -> str:
    """Build a durable, bounded summary suitable for native memory recall."""
    observation_id = _clip(observation.get("id") or "", 40)
    source = _clip(observation.get("source") or "image", 40)
    question = _clip(observation.get("question") or "Visual observation", 300)
    answer = _clip(observation.get("answer") or "", 900)
    if not answer:
        ocr = observation.get("ocr") if isinstance(observation.get("ocr"), dict) else {}
        lines = ocr.get("lines") if isinstance(ocr.get("lines"), list) else []
        answer = _clip(
            " | ".join(
                str(line.get("text") or "").strip()
                for line in lines[:8]
                if isinstance(line, dict) and str(line.get("text") or "").strip()
            ),
            900,
        )
    prefix = f"Visual observation [vision:{observation_id}, source={source}]"
    if answer:
        return f"{prefix} — {question}: {answer}"
    return f"{prefix} — {question}"


def link_observation_to_memory(
    observation: dict[str, Any],
    config: Any,
    *,
    project: str = "",
) -> str:
    """Store an observation summary in the existing native memory store.

    The record uses the configured ``[memory]`` backend/path. Trust is left to
    the existing injection classifier: model-derived visual text is never
    force-promoted to ``trusted``. Returns the memory record id, or ``""`` when
    the store refused the write.
    """
    mem = getattr(config, "memory", None)
    store = create_fact_store(
        getattr(mem, "backend", "local") or "local",
        path=getattr(mem, "facts_path", None),
        max_facts=getattr(mem, "max_facts", 1000) or 1000,
    )
    intelligence = MemoryIntelligence(store, projects=ProjectStore())
    meta = {
        "modality": "vision",
        "observation_id": _clip(observation.get("id") or "", 40),
        "visual_source": _clip(observation.get("source") or "", 40),
        "image_file": _clip(observation.get("image_file") or "", 120),
        "mime_type": _clip(
            (observation.get("image") or {}).get("mime_type")
            if isinstance(observation.get("image"), dict)
            else "",
            40,
        ),
        "observed_at": observation.get("created_at_iso") or "",
    }
    outcome = intelligence.remember(
        observation_summary_text(observation),
        source="vision",
        project=project,
        kind=KIND_EVENT,
        importance=0.55,
        category="visual",
        meta=meta,
    )
    record = outcome.record
    return str(getattr(record, "id", "") or "") if record is not None else ""


def remove_linked_memory(config: Any, observation_id: str) -> int:
    """Remove native-memory summaries linked to one visual observation id."""
    wanted = _valid_id(observation_id)
    if not wanted:
        return 0
    mem = getattr(config, "memory", None)
    try:
        store = create_fact_store(
            getattr(mem, "backend", "local") or "local",
            path=getattr(mem, "facts_path", None),
            max_facts=getattr(mem, "max_facts", 1000) or 1000,
        )
        removed = store.forget(f"vision:{wanted}")
    except (OSError, ValueError):
        return 0
    return len(removed) if isinstance(removed, list) else 0


__all__ = [
    "MAX_STORED_OBSERVATIONS",
    "ObservationStoreError",
    "VisualObservationStore",
    "default_observation_root",
    "link_observation_to_memory",
    "observation_summary_text",
    "remove_linked_memory",
]
