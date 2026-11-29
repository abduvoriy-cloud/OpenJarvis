"""Trust-aware persistence helpers for managed-agent state."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from typing import Any

from openjarvis.memory.store import TRUST_AUTO, TRUST_UNTRUSTED
from openjarvis.tools.storage._stubs import MemoryBackend, RetrievalResult
from openjarvis.tools.storage.context import filter_trusted_results

logger = logging.getLogger(__name__)


def _scan_text(text: str) -> Any:
    from openjarvis.security.injection_scanner import InjectionScanner

    return InjectionScanner().scan(text)


def _scanner_clean(text: str) -> bool:
    try:
        from openjarvis.security.injection_scanner import is_clean_scan_result

        return is_clean_scan_result(_scan_text(text))
    except Exception:
        logger.warning(
            "Could not validate managed-agent state scan; quarantining it",
            exc_info=True,
        )
        return False


def _content_digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def store_agent_state(memory_backend: Any, state_key: str, content: str) -> None:
    """Persist state with auto trust only after a valid clean scan."""
    summary = content[:1000]
    trust = TRUST_AUTO if _scanner_clean(summary) else TRUST_UNTRUSTED
    metadata = {
        "trust": trust,
        "state_key": state_key,
        "content_sha256": _content_digest(summary),
    }

    if isinstance(memory_backend, MemoryBackend):
        memory_backend.store(
            f"{state_key}\n{summary}",
            source=state_key,
            metadata=metadata,
        )
        return

    # Older operator state stores use a key/value contract rather than the
    # MemoryBackend document contract. Keep provenance in their stored value.
    memory_backend.store(
        state_key,
        json.dumps(
            {
                **metadata,
                "content": summary,
            },
            ensure_ascii=False,
        ),
    )


def retrieve_agent_state(memory_backend: Any, state_key: str) -> str:
    """Retrieve only explicitly trusted state written for this agent key."""
    results = memory_backend.retrieve(state_key)
    if isinstance(results, str):
        try:
            record = json.loads(results)
        except json.JSONDecodeError:
            return ""
        if not isinstance(record, Mapping) or record.get("state_key") != state_key:
            return ""
        content = record.get("content")
        if not isinstance(content, str):
            return ""
        results = [
            RetrievalResult(
                content=f"{state_key}\n{content}",
                score=1.0,
                source=state_key,
                metadata={
                    "state_key": state_key,
                    "trust": record.get("trust"),
                    "content_sha256": record.get("content_sha256"),
                },
            )
        ]
    if not isinstance(results, list):
        return ""

    matching = [
        result
        for result in results
        if isinstance(getattr(result, "metadata", None), Mapping)
        and result.metadata.get("state_key") == state_key
    ]
    trusted = filter_trusted_results(matching, allow_legacy=False)
    prefix = f"{state_key}\n"
    for result in trusted:
        result_content = getattr(result, "content", None)
        if not isinstance(result_content, str) or not result_content.startswith(prefix):
            continue
        content = result_content[len(prefix) :]
        if not content.strip():
            continue
        # Reject torn or truncated writes before exposing state to the model.
        digest = result.metadata.get("content_sha256")
        if not isinstance(digest, str) or digest != _content_digest(content):
            continue
        trust = result.metadata.get("trust", "")
        if isinstance(trust, str) and trust.strip().lower() == TRUST_AUTO:
            if not _scanner_clean(content):
                continue
        return content
    return ""
