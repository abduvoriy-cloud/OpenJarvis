"""The single plain-data summary of an orchestrated run.

The orchestrator produces a rich metadata block. Every surface that shows it
(the server JSON, the CLI footer, the desktop X-Ray) must make the same
judgement about what happened, especially about the difference between "the
steps completed" and "the result was independently verified". Two copies of
that judgement is two places to get it wrong, so the reduction lives here and
the surfaces only format the result.

Only counts and short, already-safe strings cross this boundary. Memory
provenance is reduced to counts; memory content is never included.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from openjarvis.core.execution import receipts_for_task
from openjarvis.core.failures import classify_receipt


def operation_receipts(raw: Any) -> List[Dict[str, Any]]:
    """Return the plain-data receipts recorded for one orchestration run.

    Receipts are read from the process ledger by ``task_id``, never from a dict
    the agent attached to its own answer. A run that produced no tool calls
    records no receipts, so an empty list means "nothing was executed", not
    "nothing to report".
    """
    if not isinstance(raw, dict):
        return []
    task_id = raw.get("task_id")
    if not isinstance(task_id, str) or not task_id:
        return []
    try:
        receipts = receipts_for_task(task_id, limit=32)
    except Exception:
        return []
    return [receipt.to_dict() for receipt in receipts]


def memory_provenance(raw: Any) -> Dict[str, Any]:
    """Reduce a step's memory provenance to counts. Never memory content.

    Memory holds the user's personal facts, so only what was *used* and how much
    it cost crosses the API boundary - not a single character of it.
    """
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {"used": bool(raw.get("used"))}
    for key in ("results", "facts", "tokens"):
        value = raw.get(key, 0)
        if isinstance(value, int) and value > 0:
            out[key] = value
    error = raw.get("error")
    if isinstance(error, str) and error.strip():
        out["error"] = error.strip()[:200]
    # Which query retrieved it ("step" goal or the user's own words). A mode
    # name, not content, so it is safe to expose and it makes a weak retrieval
    # diagnosable from outside.
    query = raw.get("query")
    if query in ("step", "turn"):
        out["query"] = query
    # Documents the score threshold removed. Without this, a positive
    # ``memory.context_min_score`` looks identical to "the index had no match".
    dropped = raw.get("dropped", 0)
    if isinstance(dropped, int) and dropped > 0:
        out["dropped"] = dropped
    # Capacity drops. A budget that only fits one of several matches must not
    # look like an index that held one match.
    for key in ("dropped_by_budget", "facts_dropped"):
        value = raw.get(key, 0)
        if isinstance(value, int) and value > 0:
            out[key] = value
    return out


def request_memory_provenance(raw: Any) -> Dict[str, Any]:
    """Reduce a request's persistent-memory retrieval to counts and latency.

    Same rule as :func:`memory_provenance`: the user's remembered content never
    crosses this boundary, only how much was used, the scope name, why the scope
    was chosen, and the measured retrieval cost.
    """
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {"used": bool(raw.get("used"))}
    for key in ("facts", "episodes", "documents", "withheld", "conflicts", "tokens"):
        value = raw.get(key, 0)
        if isinstance(value, int) and value > 0:
            out[key] = value
    project = raw.get("project")
    if isinstance(project, str) and project.strip():
        out["project"] = project.strip()[:120]
    resolution = raw.get("resolution")
    if resolution in ("explicit", "single", "global", "ambiguous"):
        out["resolution"] = resolution
    candidates = [
        str(item)[:120]
        for item in (raw.get("candidates") or [])
        if isinstance(item, str)
    ]
    if candidates:
        out["candidates"] = candidates[:8]
    latency = raw.get("latency_ms")
    if isinstance(latency, (int, float)) and latency >= 0:
        # Measured, not estimated: callers can compare it across requests and
        # against the model latency in the same run.
        out["latency_ms"] = round(float(latency), 3)
    error = raw.get("error")
    if isinstance(error, str) and error.strip():
        out["error"] = error.strip()[:200]
    return out


def _plain_failure(raw: Any) -> Dict[str, Any]:
    """Sanitize a classified failure for the shared response boundary."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    for key in ("category", "message", "retry_safety"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = value.strip()[:300]
    retryable = raw.get("retryable")
    if isinstance(retryable, bool):
        out["retryable"] = retryable
    correlation = raw.get("correlation_id")
    if isinstance(correlation, str) and correlation.strip():
        out["correlation_id"] = correlation.strip()[:200]
    return out


def _plain_recovery(raw: Any) -> Dict[str, Any]:
    """Sanitize recovery state, preserving the initial failure."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    attempts = raw.get("attempts")
    if isinstance(attempts, int) and attempts > 0:
        out["attempts"] = attempts
    recovered = raw.get("recovered")
    if isinstance(recovered, bool):
        out["recovered"] = recovered
    reassigned = raw.get("reassigned_from")
    if isinstance(reassigned, str) and reassigned.strip():
        out["reassigned_from"] = reassigned.strip()[:80]
    initial = _plain_failure(raw.get("initial_failure"))
    if initial:
        out["initial_failure"] = initial
    blocked = _plain_failure(raw.get("retry_blocked"))
    if blocked:
        out["retry_blocked"] = blocked
    fallback = raw.get("timeout_fallback")
    if isinstance(fallback, dict):
        clean = {
            key: str(fallback.get(key, ""))[:80]
            for key in ("from", "to")
            if isinstance(fallback.get(key), str) and fallback.get(key)
        }
        if clean:
            out["timeout_fallback"] = clean
    return out


def _count(value: Any) -> int:
    """Return a non-negative integer count; booleans and junk are zero."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def summarise_orchestration(metadata: Any) -> Optional[Dict[str, Any]]:
    """Return the orchestration block from an agent result, if it has one.

    Only the coordinator's own plain-data summary is exposed; anything else in
    the agent metadata stays server-side.
    """
    if not isinstance(metadata, dict):
        return None
    block = metadata.get("orchestration")
    if not isinstance(block, dict):
        return None
    steps = block.get("steps")
    safe_steps = [step for step in steps or [] if isinstance(step, dict)]
    totals = {"verified_tools": 0, "failed_tools": 0, "unverified_tools": 0}
    for step in safe_steps:
        for key in totals:
            value = step.get(key, 0)
            if isinstance(value, int) and value > 0:
                totals[key] += value
    # A step that dropped its tool contributed prose, not evidence. Counting only
    # tool calls missed that entirely: live, a two-step run whose first step fell
    # back to prose still graded "verified" because the *other* step's calculator
    # call had a receipt. One unproven step is enough to withhold that grade.
    abandoned_steps = sum(1 for step in safe_steps if step.get("abandoned_tool"))
    # "verified" must not be read as "evidence exists". A plain chat answer runs
    # no tools, and claiming verification for it is exactly the overstatement
    # that makes a green check meaningless. Report the evidence grade instead.
    if totals["failed_tools"]:
        evidence = "failed"
    elif totals["unverified_tools"] or abandoned_steps:
        evidence = "unverified"
    elif totals["verified_tools"]:
        evidence = "verified"
    else:
        evidence = "none"
    summary: Dict[str, Any] = {
        # ``ok`` answers "did every step complete without an unresolved
        # problem?", NOT "was the outcome independently verified". Evidence is
        # a separate grade, because a tool-free answer is ok but unverified and
        # conflating the two is how a green check becomes meaningless.
        "ok": bool(block.get("verified")),
        "tool_evidence": evidence,
        "verified_tools": totals["verified_tools"],
        "failed_tools": totals["failed_tools"],
        "unverified_tools": totals["unverified_tools"],
        "needs_attention": [
            str(item)[:300] for item in block.get("needs_attention", []) or []
        ][:8],
    }
    # Measured stage latency, not an estimate. Exposed beside the answer so a
    # slow turn can be attributed to planning, tool execution or synthesis
    # instead of guessed at. Only the four known stages and finite numbers
    # survive, so a malformed block cannot smuggle anything else through.
    timings = block.get("timings")
    if isinstance(timings, dict):
        clean_timings = {
            key: round(float(timings[key]), 3)
            for key in ("plan_ms", "steps_ms", "synthesis_ms", "total_ms")
            if isinstance(timings.get(key), (int, float))
            and not isinstance(timings.get(key), bool)
        }
        if clean_timings:
            summary["timings"] = clean_timings
    if abandoned_steps:
        summary["abandoned_steps"] = abandoned_steps
    if safe_steps:
        # Partial completion must be visible as numbers, not inferred from a
        # list the reader has to count. A blocked step is missing work; a step
        # with an error failed on its own; everything else completed.
        #
        # A step whose tool calls failed and were *not* recovered also did not
        # complete its contract, even when it produced prose and therefore no
        # error string. Counting it as "completed" is how a run whose write
        # failed its verification reads as finished. The same holds for a step
        # that "recovered" by dropping its tool: it left prose, not a result.
        cancelled_steps = sum(1 for step in safe_steps if step.get("cancelled"))
        blocked_steps = sum(
            1
            for step in safe_steps
            if step.get("blocked") and not step.get("cancelled")
        )
        failed_steps = sum(
            1
            for step in safe_steps
            if not step.get("blocked")
            and not step.get("cancelled")
            and (
                bool(step.get("error"))
                or (bool(step.get("failed_tools")) and not step.get("recovered"))
                or bool(step.get("abandoned_tool"))
            )
        )
        summary["progress"] = {
            "total": len(safe_steps),
            "completed": len(safe_steps)
            - blocked_steps
            - failed_steps
            - cancelled_steps,
            "blocked": blocked_steps,
            "failed": failed_steps,
            "partial": bool(blocked_steps or failed_steps or cancelled_steps),
        }
        if cancelled_steps:
            summary["progress"]["cancelled"] = cancelled_steps
    # What actually ran, joined by task id to the executor-minted verification
    # receipt. Kept separate from ``tool_evidence`` (a grade over tool results)
    # because a receipt also covers failed and blocked work.
    # Identity of the run that produced these receipts. Exposed so a user can
    # join an answer to the operations it performed, and so support can ask
    # "what did task X actually do?" without reading the transcript.
    task_id = block.get("task_id")
    if isinstance(task_id, str) and task_id:
        summary["task_id"] = task_id[:80]
    project = block.get("project")
    if isinstance(project, str) and project.strip():
        summary["project"] = project.strip()[:120]
    receipts = operation_receipts(block)
    if receipts:
        summary["receipts"] = receipts
        by_verification: Dict[str, int] = {}
        by_execution: Dict[str, int] = {}
        by_failure: Dict[str, int] = {}
        sources: Dict[str, int] = {}
        for receipt in receipts:
            verification = str(receipt.get("verification_status", ""))
            execution = str(receipt.get("execution_status", ""))
            by_verification[verification] = by_verification.get(verification, 0) + 1
            by_execution[execution] = by_execution.get(execution, 0) + 1
            failure = classify_receipt(receipt)
            if failure is not None:
                by_failure[failure.category] = by_failure.get(failure.category, 0) + 1
            for source in receipt.get("source_provenance", []) or []:
                if isinstance(source, dict):
                    status = str(source.get("status", ""))
                    sources[status] = sources.get(status, 0) + 1
        summary["receipts_summary"] = {
            "total": len(receipts),
            "execution": by_execution,
            "verification": by_verification,
        }
        if by_failure:
            summary["receipts_summary"]["failures"] = by_failure
        if sources:
            summary["receipts_summary"]["sources"] = sources
    if block.get("degraded"):
        summary["degraded"] = True
    synthesis = block.get("synthesis")
    if isinstance(synthesis, dict) and synthesis.get("checked"):
        # Recorded even when consistent, so "no conflict" is a measured result
        # rather than silent absence. The grade above is about tool calls; this
        # is about the sentence built from them.
        summary["synthesis"] = {
            "consistent": bool(synthesis.get("consistent")),
            "conflicts": [str(item)[:40] for item in synthesis.get("conflicts") or []][:5],
            "verified_values": [
                str(item)[:40] for item in synthesis.get("verified_values") or []
            ][:8],
        }
        if synthesis.get("withheld"):
            # The conflicting sentence was replaced by verified values, so the
            # delivered answer is grounded even though the model was wrong.
            summary["synthesis"]["withheld"] = True
    claims_block = block.get("verification_claims")
    if isinstance(claims_block, dict) and claims_block.get("checked"):
        claim_texts = [
            str(item)[:80] for item in claims_block.get("claims") or []
        ][:5]
        if claim_texts:
            claims_summary: Dict[str, Any] = {
                "consistent": bool(claims_block.get("consistent", True)),
                "claims": claim_texts,
                "verified_tools": _count(claims_block.get("verified_tools")),
                "failed_tools": _count(claims_block.get("failed_tools")),
                "unverified_tools": _count(claims_block.get("unverified_tools")),
            }
            summary["verification_claims"] = claims_summary
    research = block.get("research")
    if isinstance(research, dict) and research.get("checked"):
        summary["research"] = {
            "retrieved": [
                str(item)[:200] for item in research.get("retrieved") or []
            ][:10],
            "mentioned_only": [
                str(item)[:200] for item in research.get("mentioned") or []
            ][:10],
            "unretrieved_citations": [
                str(item)[:200]
                for item in research.get("unretrieved_citations") or []
            ][:10],
            "unknown_citations": [
                str(item)[:200]
                for item in research.get("unknown_citations") or []
            ][:10],
        }
        if research.get("failed"):
            summary["research"]["failed"] = [
                str(item)[:200] for item in research.get("failed") or []
            ][:10]
    quality = block.get("research_quality")
    if isinstance(quality, dict) and quality.get("checked"):
        usable = [s for s in quality.get("usable") or [] if isinstance(s, dict)]
        rejected = [s for s in quality.get("rejected") or [] if isinstance(s, dict)]
        claims = [c for c in quality.get("claims") or [] if isinstance(c, dict)]
        entry: Dict[str, Any] = {
            "sources_used": len(quality.get("usable") or []),
            "sources_rejected": len(quality.get("rejected") or []),
            "sources_verified": sum(
                1
                for source in usable
                if source.get("verification") == "verified"
            ),
            "claims": [
                {
                    "claim": str(claim.get("claim", ""))[:200],
                    "verification": str(claim.get("verification", ""))[:40],
                    "source_url": str(claim.get("source_url", ""))[:200],
                    "passage_ref": str(claim.get("passage_ref", ""))[:80],
                    "term_coverage": claim.get("term_coverage"),
                }
                for claim in claims[:6]
            ],
        }
        statuses = quality.get("claim_status")
        if isinstance(statuses, dict) and statuses:
            entry["claim_status"] = {
                str(key)[:40]: value
                for key, value in statuses.items()
                if isinstance(value, int)
            }
        if rejected:
            entry["rejected"] = [
                {
                    "url": str(item.get("url", ""))[:200],
                    "host": str(item.get("host", ""))[:80],
                    "reason": str(item.get("rejected", ""))[:160],
                }
                for item in rejected[:5]
            ]
        if any(item.get("stale") is True for item in usable):
            entry["stale_sources"] = sum(
                1 for item in usable if item.get("stale") is True
            )
        contradictions = quality.get("contradictions")
        if isinstance(contradictions, list) and contradictions:
            entry["contradictions"] = [
                {
                    "subject": [str(term)[:40] for term in (item.get("subject") or [])][:6],
                    "left": str((item.get("left") or {}).get("value", ""))[:40],
                    "right": str((item.get("right") or {}).get("value", ""))[:40],
                }
                for item in contradictions[:3]
                if isinstance(item, dict)
            ]
        withheld = quality.get("withheld_from_synthesis")
        if isinstance(withheld, list) and withheld:
            entry["withheld_from_synthesis"] = len(withheld)
        summary["research_quality"] = entry
    plan = block.get("plan")
    if isinstance(plan, dict):
        plan_entries = []
        for raw in plan.get("steps", []) or []:
            if not isinstance(raw, dict):
                continue
            entry = {
                "step": raw.get("step"),
                "goal": raw.get("goal", ""),
                "agent": raw.get("agent", ""),
                "kind": raw.get("kind", ""),
            }
            # Only steps that actually wait for an earlier step carry the key,
            # so a simple plan keeps its plain shape and "absent" means "no
            # dependency" - but a dependent plan no longer looks independent.
            deps = [
                dep for dep in (raw.get("depends_on") or []) if isinstance(dep, int)
            ]
            if deps:
                entry["depends_on"] = deps[:8]
            plan_entries.append(entry)
        summary["plan"] = {"source": plan.get("source", ""), "steps": plan_entries}
        # Why a plan fell back matters: "fallback" alone cannot be told apart
        # from "the planner is broken". Keep it short and plain.
        note = plan.get("notes")
        if isinstance(note, str) and note.strip():
            summary["plan"]["notes"] = note.strip()[:200]
    if safe_steps:
        step_entries = [
            {
                "step": step.get("step", {}).get("step") if isinstance(step.get("step"), dict) else None,
                "agent": step.get("agent", ""),
                "model": step.get("model", ""),
                "verified_tools": step.get("verified_tools", 0),
                "failed_tools": step.get("failed_tools", 0),
                "unverified_tools": step.get("unverified_tools", 0),
                "recovered": bool(step.get("recovered")),
                "blocked": bool(step.get("blocked")),
                "cancelled": bool(step.get("cancelled")),
                "reassigned_from": str(step.get("reassigned_from", "") or "")[:80],
                "prior_failure": str(step.get("prior_failure", "") or "")[:200],
                "abandoned_tool": bool(step.get("abandoned_tool")),
                "claimed_tools": [
                    str(name)[:40]
                    for name in (step.get("claimed_tools") or [])
                    if isinstance(name, str)
                ][:5],
                "memory": memory_provenance(step.get("memory")),
                "error": str(step.get("error", "") or "")[:200],
                "tool_error": str(step.get("tool_error", "") or "")[:200],
                "failure": _plain_failure(step.get("failure")),
                "recovery": _plain_recovery(step.get("recovery")),
                "correlation_id": str(step.get("correlation_id", "") or "")[:200],
            }
            for step in safe_steps
        ]
        # Latency is present only when it was measured. A step block from an
        # older producer has no duration; writing 0.0 would claim it took no
        # time rather than that the time is unknown.
        for entry, step in zip(step_entries, safe_steps):
            duration = step.get("duration_ms")
            if (
                isinstance(duration, (int, float))
                and not isinstance(duration, bool)
                and duration > 0
            ):
                entry["duration_ms"] = round(float(duration), 3)
        summary["steps"] = step_entries
        by_category: Dict[str, int] = {}
        recovered_failures = 0
        retry_blocked = 0
        errors: List[Dict[str, Any]] = []
        for entry in step_entries:
            failure = entry["failure"]
            category = failure.get("category")
            # A retry that worked does not erase the failure that caused it.
            # The step's *current* state is clean, so the only record is the
            # recovery block; counting it keeps "this run hit tool_unavailable"
            # visible instead of reporting a spotless run.
            initial = entry["recovery"].get("initial_failure") or {}
            recovered = False
            if not (isinstance(category, str) and category):
                category = initial.get("category")
                recovered = isinstance(category, str) and bool(category)
            if isinstance(category, str) and category:
                by_category[category] = by_category.get(category, 0) + 1
                if recovered:
                    recovered_failures += 1
            if entry["recovery"].get("retry_blocked"):
                retry_blocked += 1
            message = entry["error"] or entry["tool_error"]
            if not message and recovered:
                message = str(initial.get("message") or "")
            if message:
                errors.append(
                    {
                        "step": entry["step"],
                        "message": message,
                        "category": category or "",
                        "correlation_id": entry["correlation_id"],
                        **({"recovered": True} if recovered else {}),
                    }
                )
        if by_category or retry_blocked:
            summary["failures"] = {"by_category": by_category}
            if recovered_failures:
                # "recovered" is not "did not happen": the user still needs to
                # know the run hit something before it worked.
                summary["failures"]["recovered"] = recovered_failures
            if retry_blocked:
                # A retry that was refused is not a retry that failed; saying so
                # keeps "one attempt" from looking like "one attempt that lost".
                summary["failures"]["retry_blocked"] = retry_blocked
        if errors:
            summary["errors"] = errors[:8]
    # Real concurrency is a measured fact, so it is surfaced as step indexes that
    # actually ran together. Empty means the run was serial.
    groups = block.get("parallel_groups")
    if isinstance(groups, list):
        safe_groups: List[List[int]] = []
        for group in groups[:5]:
            if isinstance(group, list):
                indexes = [g for g in group if isinstance(g, int)][:8]
                if len(indexes) > 1:
                    safe_groups.append(indexes)
        if safe_groups:
            summary["parallel_groups"] = safe_groups
    conflicts = block.get("conflicts")
    if isinstance(conflicts, list) and conflicts:
        summary["conflicts"] = [str(item)[:300] for item in conflicts][:5]
    # Request-level persistent memory: scope, counts and the measured retrieval
    # latency. Content stays behind this boundary.
    memory = request_memory_provenance(metadata.get("memory"))
    if memory:
        summary["memory"] = memory
    episode = metadata.get("memory_episode")
    if isinstance(episode, dict) and episode.get("recorded"):
        summary["memory_episode"] = {"recorded": True}
    # Agents withheld from the planner, with the reason. Surfacing them turns
    # "JARVIS could not do this" into an answer the user can act on.
    unavailable = block.get("unavailable_agents")
    if isinstance(unavailable, dict) and unavailable:
        # Sorted so the cap keeps the same agents every time: "8 of 10 shown"
        # is only useful if which 8 is stable.
        summary["unavailable_agents"] = [
            {"agent": str(name)[:60], "reason": str(reason)[:120]}
            for name, reason in sorted(unavailable.items())[:8]
        ]
    # What this run could not do, in the user's terms. Derived only from
    # measured fields already in the summary, so the CLI and HTTP surfaces
    # cannot disagree about it and no surface has to re-derive the list.
    #
    # Order is the truncation order. What *this run* did wrong comes first;
    # what the *build* cannot do (an agent that needs an uninstalled SDK)
    # comes last, because a wall of "agent X was unavailable" must never push
    # "the model was overruled on a number" out of the capped list.
    limitations: List[str] = []
    if summary.get("degraded"):
        limitations.append("orchestration degraded to a direct answer")
    for entry in summary.get("steps") or []:
        label = entry.get("step")
        if entry.get("cancelled"):
            limitations.append(
                f"step {label} was cancelled before it ran: "
                f"{entry.get('error') or 'run cancelled'}"
            )
        elif entry.get("blocked"):
            limitations.append(
                f"step {label} was not attempted: "
                f"{entry.get('error') or 'a dependency did not succeed'}"
            )
        elif entry.get("abandoned_tool"):
            limitations.append(
                f"step {label} dropped its tool after a failure; "
                "its answer is unverified prose"
            )
        elif entry.get("error"):
            limitations.append(f"step {label} failed: {entry.get('error')}")
    if isinstance(summary.get("synthesis"), dict) and summary["synthesis"].get("withheld"):
        limitations.append(
            "conflicting numbers were replaced with verified tool values"
        )
    if isinstance(summary.get("research"), dict) and summary["research"].get(
        "unretrieved_citations"
    ):
        limitations.append(
            "some cited sources were never retrieved; they are search results only"
        )
    if isinstance(summary.get("research"), dict) and summary["research"].get(
        "unknown_citations"
    ):
        limitations.append(
            "some cited URLs never appeared in the run's research results"
        )
    if isinstance(summary.get("verification_claims"), dict) and not summary[
        "verification_claims"
    ].get("consistent", True):
        limitations.append(
            "the answer claims verification but no tool call was independently verified"
        )
    if isinstance(summary.get("research_quality"), dict):
        quality = summary["research_quality"]
        rejected = [item for item in quality.get("rejected") or [] if isinstance(item, dict)]
        if rejected:
            limitations.append(
                f"{len(rejected)} source(s) did not address the question and were "
                "left out of synthesis"
            )
        statuses = quality.get("claim_status") or {}
        unproven = sum(
            int(statuses.get(key, 0))
            for key in ("unmatched", "rejected_source", "cited_unretrieved")
        )
        if unproven:
            limitations.append(
                f"{unproven} claim(s) in the answer could not be traced to a "
                "retrieved passage"
            )
        elif statuses.get("snippet_only"):
            limitations.append(
                f"{int(statuses['snippet_only'])} claim(s) rest on search snippets "
                "rather than retrieved text"
            )
        if quality.get("contradictions"):
            limitations.append(
                "retrieved sources give conflicting values for the same measure"
            )
        if quality.get("stale_sources"):
            limitations.append(
                f"{int(quality['stale_sources'])} source(s) are older than the "
                "freshness threshold"
            )
    if summary.get("tool_evidence") == "unverified":
        limitations.append("no independent verification covered the tool calls")
    for item in summary.get("unavailable_agents") or []:
        limitations.append(
            f"agent {item.get('agent')} was unavailable: {item.get('reason')}"
        )
    if limitations:
        summary["limitations"] = limitations[:8]
    return summary


def unresolved_reason(summary: Optional[Dict[str, Any]]) -> str:
    """Return why a run left work unresolved, or "" when it did not.

    Deliberately narrower than ``not summary["ok"]``. The coordinator also puts
    "step ran N tool calls with no independent verification" on
    ``needs_attention``; the work finished, it simply was not proven. A caller
    that treats an unproven-but-complete run as a failure would teach the user
    to ignore the exit code. Genuine unresolved work is a blocked or failed
    step, a step that raised, a step that dropped its tool and answered in
    prose, a degraded orchestration, or an answer whose numbers contradict the
    verified tool results *and were not withheld*. A coordinator withholds a
    conflicting sentence and replaces it with verified values, so the delivered
    answer is grounded; that case is reported through ``synthesis`` instead.

    ``unverified`` is reported through ``tool_evidence``, never here.
    """
    if not isinstance(summary, dict):
        return ""
    if summary.get("degraded"):
        return "orchestration degraded to a direct answer"
    synthesis = summary.get("synthesis")
    if (
        isinstance(synthesis, dict)
        and not synthesis.get("consistent", True)
        and not synthesis.get("withheld")
    ):
        stated = ", ".join(str(item) for item in synthesis.get("conflicts") or [])
        trusted = ", ".join(
            str(item) for item in synthesis.get("verified_values") or []
        )
        return (
            f"the final answer states {stated or 'a value'}, which matches no "
            f"verified tool result (verified: {trusted or 'none'})"
        )
    for step in summary.get("steps") or []:
        if not isinstance(step, dict):
            continue
        label = f"step {step.get('step', '?')}"
        if step.get("cancelled"):
            return f"{label} cancelled: {step.get('error') or 'run cancelled'}"
        if step.get("blocked"):
            return f"{label} blocked: {step.get('error') or 'dependency did not succeed'}"
        if step.get("error"):
            return f"{label} failed: {step.get('error')}"
        failed = step.get("failed_tools", 0)
        if isinstance(failed, int) and failed > 0:
            return f"{label} had {failed} failed tool call(s)"
        if step.get("abandoned_tool"):
            # Measured live: a file_read was denied, the step retried, and the
            # retry answered in prose. The user's request was not carried out,
            # so this is unresolved work - not merely an unproven answer.
            reason = (
                step.get("prior_failure")
                or step.get("tool_error")
                or "the tool was dropped after it failed"
            )
            return f"{label} abandoned its tool: {reason}"
    notes = summary.get("needs_attention") or []
    if not summary.get("steps") and notes:
        # A run with no steps and something to report has unresolved work by
        # definition; there is nothing else it could mean.
        return str(notes[0])
    return ""


__all__ = [
    "memory_provenance",
    "operation_receipts",
    "request_memory_provenance",
    "summarise_orchestration",
    "unresolved_reason",
]
