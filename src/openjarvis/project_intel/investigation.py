"""Work packages C and G: evidence-grounded, quality-controlled investigation.

The workflow is deterministic and bounded: interpret the question into terms,
search authorized files through the WorkspaceGuard, re-read the most relevant
files, trace static relationships, find supporting tests, and produce an
answer whose every factual sentence cites real file paths and line numbers.

No model call, shell command, network request, or filesystem write happens
here.  Directly observed line matches, static-analysis conclusions, weak
inferences, and unknowns are kept in separate sections so an incomplete or
empty investigation can never look complete.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from openjarvis.project_intel.common import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_FILE_BYTES,
    FACT_INFERENCE,
    FACT_OBSERVED,
    FACT_STATIC,
    MAX_EVIDENCE_REFS,
    evidence,
    read_text_bounded,
    scan_workspace,
    split_identifier,
)
from openjarvis.project_intel.code_graph import analyze_python
from openjarvis.project_intel.discovery import extract_terms
from openjarvis.project_intel.traceability import trace_tests

DEFAULT_MAX_SEARCH_HITS = 40
DEFAULT_MAX_INSPECTED = 12
DEFAULT_MAX_SCAN_BYTES = 4_000_000
MAX_RELEVANT_FILES = 80


def _hit_snippet(line: str, limit: int = 200) -> str:
    text = " ".join(line.strip().split())
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def _question_terms(question: str) -> List[str]:
    terms = extract_terms(question)
    if terms:
        return terms
    raw = [
        token
        for token in split_identifier(question or "")
        if len(token) >= 2
    ]
    return list(dict.fromkeys(raw))[:24]


def investigate(
    guard: Any,
    start: Path,
    question: str,
    *,
    max_files: int = DEFAULT_MAX_FILES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_search_hits: int = DEFAULT_MAX_SEARCH_HITS,
    max_inspected: int = DEFAULT_MAX_INSPECTED,
    max_scan_bytes: int = DEFAULT_MAX_SCAN_BYTES,
) -> Dict[str, Any]:
    """Run one bounded, deterministic investigation over authorized files."""
    terms = _question_terms(question)
    lowered_terms = [term.lower() for term in terms]

    file_entries, scan_truncated, scan_skipped = scan_workspace(
        guard, start, max_files=max_files, max_depth=max_depth
    )
    relative_paths = [
        str(entry.get("path", "")) for entry in file_entries if entry.get("path")
    ]
    size_by_path = {
        str(entry.get("path", "")): int(entry.get("size_bytes", 0) or 0)
        for entry in file_entries
    }

    hits_by_file: Dict[str, Dict[str, Any]] = {}
    inspected_files: List[str] = []
    skipped_files: List[Dict[str, str]] = []
    binary_skipped = 0
    bytes_read_total = 0
    scan_bytes_truncated = False
    content_truncated_files = 0
    read_errors: List[Dict[str, str]] = []

    for relative in relative_paths:
        estimate = min(
            size_by_path.get(relative, max_file_bytes) or max_file_bytes,
            max_file_bytes,
        )
        if (
            bytes_read_total > 0
            and bytes_read_total + estimate > max_scan_bytes
        ):
            scan_bytes_truncated = True
            break
        text, was_truncated, error = read_text_bounded(
            guard, start, relative, max_bytes=max_file_bytes
        )
        if error:
            if error == "binary" or error == "not_found":
                binary_skipped += 1
                skipped_files.append({"path": relative, "reason": error})
            else:
                read_errors.append({"path": relative, "reason": error})
            continue
        inspected_files.append(relative)
        bytes_read_total += len(text.encode("utf-8", errors="ignore")) or estimate
        if was_truncated:
            content_truncated_files += 1
            skipped_files.append({"path": relative, "reason": "truncated_at_max_file_bytes"})

        path_tokens = set(split_identifier(relative))
        path_lower = relative.lower()
        matched_path_terms = [
            term
            for term in terms
            if term.lower() in path_tokens or term.lower() in path_lower
        ]
        file_hits: List[Dict[str, Any]] = []
        score = 0
        if matched_path_terms:
            score += 2 * len(matched_path_terms)
            for term in matched_path_terms[:6]:
                file_hits.append(
                    {
                        "kind": "path",
                        "term": term,
                        "path": relative,
                        "line": 1,
                        "snippet": relative,
                    }
                )
        if lowered_terms and text:
            per_term_hits: Dict[str, int] = {}
            for line_number, line in enumerate(text.splitlines(), start=1):
                if len(file_hits) >= 12:
                    break
                lower_line = line.lower()
                for term in lowered_terms:
                    if per_term_hits.get(term, 0) >= 3:
                        continue
                    if term in lower_line:
                        per_term_hits[term] = per_term_hits.get(term, 0) + 1
                        score += 1
                        file_hits.append(
                            {
                                "kind": "content",
                                "term": term,
                                "path": relative,
                                "line": line_number,
                                "snippet": _hit_snippet(line),
                            }
                        )
        if score > 0:
            hits_by_file[relative] = {
                "path": relative,
                "score": score,
                "hits": file_hits,
            }

    truncation_reasons: List[str] = []
    if scan_truncated:
        truncation_reasons.append(f"max_files={max_files}")
    if scan_bytes_truncated:
        truncation_reasons.append(f"max_scan_bytes={max_scan_bytes}")

    relevant = sorted(
        hits_by_file.values(),
        key=lambda item: (-item["score"], item["path"]),
    )
    relevant_paths = [item["path"] for item in relevant]
    search_truncated = bool(scan_truncated or scan_bytes_truncated)
    skipped_count = int(scan_skipped) + len(skipped_files)

    # Static relationship tracing is limited to the relevant files so the
    # investigation stays bounded and does not rescan the whole project.
    graph_input = relevant_paths[:MAX_RELEVANT_FILES]
    graph = analyze_python(
        guard,
        start,
        files=graph_input,
        max_files=max_files,
        max_depth=max_depth,
        max_file_bytes=max_file_bytes,
    )
    trace = trace_tests(
        guard,
        start,
        files=graph_input,
        max_files=max_files,
        max_depth=max_depth,
        max_file_bytes=max_file_bytes,
    )
    key_files = relevant_paths[: max(1, int(max_inspected))]
    key_set = set(key_files)

    definitions = [
        item
        for item in graph.get("definitions", [])
        if item.get("path") in key_set
    ][:60]
    import_edges = [
        edge
        for edge in graph.get("import_edges", [])
        if edge.get("source") in key_set or edge.get("target") in key_set
    ][:60]
    registrations = [
        item
        for item in graph.get("registrations", [])
        if item.get("path") in key_set
    ][:40]
    test_links = [
        link
        for link in trace.get("links", [])
        if link.get("implementation") in key_set or link.get("test") in key_set
    ][:40]
    config_refs = [
        item
        for item in graph.get("config_references", [])
        if item.get("path") in key_set
    ][:20]

    # Collect de-duplicated evidence refs with real line numbers only.
    evidence_refs: List[Dict[str, Any]] = []
    seen_evidence: Set[Tuple[str, int, int]] = set()

    def add_evidence(ref: Dict[str, Any]) -> None:
        path = ref.get("path")
        if not isinstance(path, str) or not path:
            return
        start_line = int(ref.get("start_line", 0) or 0)
        end_line = int(ref.get("end_line", start_line) or start_line)
        key = (path, start_line, end_line)
        if key in seen_evidence or len(evidence_refs) >= MAX_EVIDENCE_REFS:
            return
        seen_evidence.add(key)
        evidence_refs.append(ref)

    matches_out: List[Dict[str, Any]] = []
    for item in relevant[:MAX_RELEVANT_FILES]:
        for hit in item["hits"][:10]:
            if len(matches_out) >= int(max_search_hits):
                break
            matches_out.append(
                {
                    "path": hit["path"],
                    "line": hit["line"],
                    "kind": hit["kind"],
                    "term": hit["term"],
                    "snippet": hit["snippet"],
                    "confidence": CONFIDENCE_MEDIUM,
                    "basis": FACT_OBSERVED if hit["kind"] == "content" else FACT_OBSERVED,
                    "evidence": [evidence(hit["path"], hit["line"], kind=FACT_OBSERVED)],
                }
            )
            add_evidence(evidence(hit["path"], hit["line"], kind=FACT_OBSERVED))
    for item in definitions:
        add_evidence(
            evidence(
                item["path"],
                item.get("line", 0) or None,
                item.get("end_line"),
                kind=FACT_STATIC,
            )
        )
    for edge in import_edges:
        add_evidence(evidence(edge["source"], edge.get("line", 0) or None, kind=FACT_STATIC))
        add_evidence(evidence(edge["target"], kind=FACT_STATIC))
    for item in registrations:
        add_evidence(evidence(item["path"], item.get("line", 0) or None, kind=FACT_STATIC))
    for link in test_links:
        for ref in link.get("evidence", []):
            add_evidence(ref)
    for item in config_refs:
        add_evidence(evidence(item["path"], item.get("line", 0) or None, kind=FACT_STATIC))

    limitations: List[str] = []
    unknowns: List[str] = []
    for item in (
        list(graph.get("limitations", []))
        + list(trace.get("limitations", []))
    ):
        if item not in limitations:
            limitations.append(item)
    if scan_truncated:
        limitations.append(
            f"File traversal stopped at max_files={max_files}; the investigation is incomplete."
        )
    if scan_bytes_truncated:
        limitations.append(
            f"Content search stopped after about {max_scan_bytes} bytes; later files were not inspected."
        )
    if content_truncated_files:
        limitations.append(
            f"{content_truncated_files} file(s) exceeded max_file_bytes and only a prefix was searched."
        )
    if binary_skipped:
        limitations.append(
            f"{binary_skipped} binary or unreadable file(s) were skipped."
        )
    if not relevant_paths:
        unknowns.append(
            "No inspected file matched the question terms; no implementation location is supported by evidence."
        )
    if terms:
        matched_terms: Set[str] = set()
        for item in matches_out:
            matched_terms.add(str(item.get("term", "")).lower())
        missing = [term for term in terms if term.lower() not in matched_terms]
        if missing and relevant_paths:
            unknowns.append(
                "These question terms were not found in inspected files: "
                + ", ".join(missing[:10])
            )
    unknowns.append(
        "Runtime behavior, dynamic dispatch, and generated code are outside static inspection."
    )
    if scan_truncated or scan_bytes_truncated:
        unknowns.append(
            "Files beyond the traversal/search bound were not inspected; conclusions may be incomplete."
        )
    if graph.get("limited_support"):
        unknowns.append(
            "Non-Python files were inventoried only; their relationships are unknown."
        )
    if graph.get("parse_errors"):
        unknowns.append(
            f"{len(graph.get('parse_errors', []))} relevant Python file(s) could not be fully parsed."
        )

    partial = bool(
        search_truncated
        or content_truncated_files
        or graph.get("partial")
        or trace.get("partial")
    )
    complete = not partial
    if not relevant_paths:
        overall_confidence = CONFIDENCE_LOW
    elif partial or graph.get("parse_errors") or graph.get("limited_support"):
        overall_confidence = CONFIDENCE_MEDIUM
    elif relevant[0]["score"] >= 3:
        overall_confidence = CONFIDENCE_HIGH
    else:
        overall_confidence = CONFIDENCE_MEDIUM

    lines: List[str] = []
    lines.append(f"Investigation: {question}")
    lines.append(f"Scope: {start}")
    lines.append("Search terms: " + (", ".join(terms) if terms else "(none)"))
    lines.append(
        f"Files searched: {len(inspected_files)}; skipped: {skipped_count}; "
        f"truncated: {'yes' if search_truncated else 'no'}; "
        f"complete: {'no - investigation is partial' if partial else 'yes'}"
    )
    lines.append("")
    lines.append("Observed facts (directly observed matches in inspected files):")
    if matches_out:
        for hit in matches_out[:12]:
            lines.append(
                f"  - {hit['path']}:{hit['line']} [{hit['kind']}: {hit['term']}] "
                f"{hit['snippet']}"
            )
    else:
        lines.append("  - No file line matched the question terms.")
    lines.append("")
    lines.append("Static-analysis conclusions (from Python AST inspection, not runtime):")
    if definitions:
        for item in definitions[:10]:
            lines.append(
                f"  - {item['path']}:{item.get('line', 0)} defines {item['kind']} "
                f"'{item.get('qualified_name', item.get('name', ''))}'"
            )
    else:
        lines.append("  - No class or function definitions were found in the key files.")
    if import_edges:
        for edge in import_edges[:10]:
            lines.append(
                f"  - {edge['source']}:{edge.get('line', 0)} imports internal module "
                f"{edge['target']}"
            )
    if registrations:
        for item in registrations[:8]:
            label = item.get("name") or item.get("target", "")
            lines.append(
                f"  - {item.get('path', '')}:{item.get('line', 0)} registers/declares "
                f"{label} ({item.get('kind', 'registration')})"
            )
    if test_links:
        for link in test_links[:10]:
            lines.append(
                f"  - {link['test']} references {link['implementation']} "
                f"({link['confidence']} confidence; "
                f"{', '.join(signal['kind'] for signal in link.get('signals', [])[:3])})"
            )
    else:
        lines.append("  - No test reference to the key files was established.")
    lines.append("")
    lines.append("Inferences (weak, non-binding):")
    if relevant_paths:
        lines.append(
            "  - The highest-scoring files may be relevant because they contain the "
            "question terms: " + ", ".join(relevant_paths[:5])
        )
        if test_links:
            lines.append(
                "  - Connected tests may exercise the implementation, but static "
                "imports do not prove coverage."
            )
    else:
        lines.append("  - No inference is offered without matching evidence.")
    lines.append("")
    lines.append("Unknowns:")
    for item in unknowns[:12]:
        lines.append(f"  - {item}")
    if limitations:
        lines.append("")
        lines.append("Limitations:")
        for item in limitations[:12]:
            lines.append(f"  - {item}")
    lines.append("")
    lines.append(
        f"Confidence: {overall_confidence}; evidence references: {len(evidence_refs)}."
    )

    relevant_files_public = [
        {
            "path": item["path"],
            "score": item["score"],
            "hit_count": len(item["hits"]),
            "confidence": CONFIDENCE_MEDIUM,
            "basis": FACT_INFERENCE,
        }
        for item in relevant[:MAX_RELEVANT_FILES]
    ]

    return {
        "root": str(start),
        "question": question,
        "terms": terms,
        "success": True,
        "partial": partial,
        "complete": complete,
        "search_truncated": search_truncated,
        "truncation_reasons": truncation_reasons,
        "files_inspected": len(inspected_files),
        "files_skipped": skipped_count,
        "inspected_files": inspected_files[:max_files],
        "skipped_files": skipped_files[:60],
        "relevant_files": relevant_files_public,
        "key_files": key_files,
        "matches": matches_out,
        "definitions": definitions,
        "import_edges": import_edges,
        "registrations": registrations,
        "test_links": test_links,
        "config_references": config_refs,
        "evidence": evidence_refs,
        "confidence": overall_confidence,
        "unknowns": unknowns,
        "limitations": limitations,
        "bytes_read": bytes_read_total,
        "read_errors": read_errors[:40],
        "parse_errors": graph.get("parse_errors", [])[:40],
        "answer": "\n".join(lines),
    }


__all__ = ["investigate"]
