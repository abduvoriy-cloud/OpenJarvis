import { useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import type { TokenUsage, MessageTelemetry } from '../../types';

interface Props {
  usage?: TokenUsage;
  telemetry?: MessageTelemetry;
  isResearch?: boolean;
}

function formatMs(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`;
}

export function XRayFooter({ usage, telemetry, isResearch = false }: Props) {
  const [expanded, setExpanded] = useState(false);

  // Build collapsed summary parts. For Deep Research responses we hide the
  // chat-side engine/model (which doesn't reflect the planner that actually
  // produced the answer) and label the response with the mode instead.
  const parts: string[] = [];
  if (isResearch) {
    parts.push('Deep Research');
  } else {
    if (telemetry?.engine) parts.push(telemetry.engine);
    if (telemetry?.model_id) parts.push(telemetry.model_id);
  }
  if (telemetry?.complexity_tier) parts.push(telemetry.complexity_tier);
  const orchestration = telemetry?.orchestration;
  if (orchestration) {
    const stepCount = orchestration.steps?.length ?? orchestration.plan?.steps.length ?? 0;
    if (stepCount > 0) {
      parts.push(`${stepCount} step${stepCount === 1 ? '' : 's'}`);
    }
    if (orchestration.tool_evidence === 'verified') {
      parts.push(`${orchestration.verified_tools} verified`);
    } else if (orchestration.tool_evidence === 'failed') {
      parts.push(`${orchestration.failed_tools} failed`);
    } else if (orchestration.tool_evidence === 'unverified') {
      parts.push(`${orchestration.unverified_tools} unverified`);
    }
    if (orchestration.needs_attention.length > 0) {
      parts.push('needs attention');
    }
    // Missing work must be visible without expanding the footer.
    if (orchestration.progress?.partial) {
      parts.push('partial');
    }
    if (orchestration.progress?.blocked) {
      parts.push(`${orchestration.progress.blocked} blocked`);
    }
    // "Executed but not verified" is a different claim from "verified", and a
    // receipt is the only place that distinction is recorded per operation.
    const operationsWithoutProof = (orchestration.receipts ?? []).filter(
      (receipt) => receipt.execution_status === 'succeeded' && receipt.verification_status !== 'verified',
    ).length;
    if (operationsWithoutProof > 0) {
      parts.push(`${operationsWithoutProof} executed, unverified`);
    }
  }
  if (telemetry?.total_ms) parts.push(formatMs(telemetry.total_ms));
  if (usage && (usage.prompt_tokens || usage.completion_tokens)) {
    parts.push(`${usage.prompt_tokens} input tokens`);
    parts.push(`${usage.completion_tokens} output tokens`);
  }

  if (parts.length === 0 && !usage?.total_tokens) return null;

  // Fallback: just show total tokens if no telemetry
  const summary = parts.length > 0 ? parts.join(' - ') : `${usage!.total_tokens} tokens`;

  // Build expanded rows
  const rows: Array<{ label: string; value: string; color?: string }> = [];
  if (isResearch) {
    rows.push({ label: 'Mode', value: 'Deep Research' });
  } else if (telemetry?.engine) {
    const modelDetail = telemetry.model_id || '';
    rows.push({ label: 'Engine', value: `${telemetry.engine}${modelDetail ? ` (${modelDetail})` : ''}` });
  }
  if (usage) {
    const tokenParts = [`${usage.completion_tokens} generated`, `${usage.prompt_tokens} prompt`];
    // Estimate thinking tokens: if total generated >> visible output, the
    // difference is internal reasoning (e.g. Qwen3.5 thinking mode).
    if (telemetry?.tokens_per_sec && telemetry.total_ms && usage.completion_tokens > 50) {
      const visibleEstimate = Math.ceil(
        (telemetry.total_ms / 1000) * telemetry.tokens_per_sec,
      );
      if (usage.completion_tokens > visibleEstimate * 1.5) {
        const thinking = usage.completion_tokens - visibleEstimate;
        tokenParts.push(`~${thinking} thinking`);
      }
    }
    rows.push({ label: 'Tokens', value: tokenParts.join(' \u00B7 ') });
  }
  if (telemetry?.complexity_tier) {
    rows.push({
      label: 'Complexity',
      value: `${telemetry.complexity_tier} (${telemetry.complexity_score?.toFixed(2)})`,
    });
  }
  if (telemetry?.suggested_max_tokens) {
    rows.push({ label: 'Token budget', value: `${telemetry.suggested_max_tokens}` });
  }
  if (telemetry?.tokens_per_sec) {
    rows.push({ label: 'Speed', value: `${Math.round(telemetry.tokens_per_sec)} tok/s` });
  }
  if (telemetry?.ttft_ms != null || telemetry?.total_ms != null) {
    const latencyParts: string[] = [];
    if (telemetry.ttft_ms != null) latencyParts.push(`TTFT ${formatMs(telemetry.ttft_ms)}`);
    if (telemetry.total_ms != null) latencyParts.push(`Total ${formatMs(telemetry.total_ms)}`);
    rows.push({ label: 'Latency', value: latencyParts.join(' \u00B7 ') });
  }
  // What JARVIS actually did, not what the prose claims: the validated plan
  // and every delegated step with its agent, model and verification counts.
  if (orchestration) {
    const planSource = orchestration.plan?.source || 'fallback';
    const planSteps = orchestration.plan?.steps ?? [];
    rows.push({
      label: 'Plan',
      value: `${planSteps.length} step${planSteps.length === 1 ? '' : 's'} (${planSource})`,
    });
    if (orchestration.plan?.notes) {
      // "fallback" alone cannot be told apart from "the planner is broken".
      rows.push({
        label: 'Why',
        value: orchestration.plan.notes,
        color: 'var(--color-text-tertiary)',
      });
    }
    if (orchestration.degraded) {
      rows.push({ label: 'Mode', value: 'degraded to direct answer', color: 'var(--color-warning)' });
    }
    const evidenceLabels: Record<string, string> = {
      // The grade is about tool calls. A verified calculator chain does not
      // make the synthesised sentence correct, so the label must not read
      // "this answer is verified".
      verified: 'tool calls independently verified',
      failed: 'verification FAILED',
      unverified: 'ran without a verifier',
      none: 'no tool evidence (answer from model only)',
    };
    const evidence = orchestration.tool_evidence;
    if (evidence) {
      rows.push({
        label: 'Evidence',
        value:
          (evidenceLabels[evidence] ?? evidence) +
          (orchestration.abandoned_steps
            ? ` (${orchestration.abandoned_steps} step(s) dropped their tool)`
            : ''),
        color:
          evidence === 'failed' || evidence === 'unverified'
            ? 'var(--color-warning)'
            : evidence === 'none'
              ? 'var(--color-text-tertiary)'
              : undefined,
      });
    }
    for (const step of orchestration.steps ?? []) {
      if (step.blocked) {
        // A blocked step never ran. Presenting it as a failure would blame the
        // wrong specialist, so it gets its own wording and no tool counts.
        rows.push({
          label: `Step ${step.step ?? '?'}`,
          value: `blocked${step.error ? `: ${step.error}` : ''}`,
          color: 'var(--color-warning)',
        });
        continue;
      }
      const counts: string[] = [];
      if (step.verified_tools) counts.push(`${step.verified_tools} verified`);
      if (step.failed_tools) counts.push(`${step.failed_tools} failed`);
      if (step.unverified_tools) counts.push(`${step.unverified_tools} unverified`);
      const detail = counts.length ? ` \u00B7 ${counts.join(', ')}` : '';
      // Measured, not estimated: a step that took 4s is visible without
      // correlating log timestamps.
      const stepLatency =
        typeof step.duration_ms === 'number' && step.duration_ms > 0
          ? ` \u00B7 ${formatMs(step.duration_ms)}`
          : '';
      const agent = step.agent || 'agent';
      const model = step.model ? ` @ ${step.model}` : '';
      const reassigned = step.reassigned_from
        ? ` (reassigned from ${step.reassigned_from})`
        : '';
      // "recovered" must not imply the tool work was repaired. When recovery
      // answered without a tool, say that instead of a bare "(recovered)".
      const recovery = step.abandoned_tool
        ? ' (recovered WITHOUT the tool: answer unverified)'
        : step.recovered
          ? ' (recovered)'
          : '';
      rows.push({
        label: `Step ${step.step ?? '?'}`,
        value: `${agent}${model}${recovery}${reassigned}${detail}${stepLatency}`,
        color:
          step.error || step.failed_tools || step.abandoned_tool
            ? 'var(--color-warning)'
            : undefined,
      });
      // Memory is shared across steps; show what each step actually recalled so
      // "it remembered" is a claim with a number behind it.
      if (step.memory?.used) {
        const parts: string[] = [];
        if (step.memory.facts) parts.push(`${step.memory.facts} fact(s)`);
        if (step.memory.results) parts.push(`${step.memory.results} document(s)`);
        // The step goal is usually the better query; saying when the user's own
        // wording was needed explains a recall the plan did not ask for.
        if (step.memory.query === 'turn') parts.push("matched your wording");
        rows.push({
          label: `Step ${step.step ?? '?'} memory`,
          value: parts.length ? parts.join(', ') : 'recalled context',
          color: 'var(--color-text-tertiary)',
        });
      } else if (step.memory?.error) {
        rows.push({
          label: `Step ${step.step ?? '?'} memory`,
          value: `unavailable: ${step.memory.error}`,
          color: 'var(--color-warning)',
        });
      } else if (step.memory?.dropped) {
        // A positive context_min_score is compared against a backend-specific
        // scale. Without this row the result is indistinguishable from "the
        // index had no match", which is a different problem with a different fix.
        rows.push({
          label: `Step ${step.step ?? '?'} memory`,
          value: `${step.memory.dropped} result(s) below context_min_score`,
          color: 'var(--color-warning)',
        });
      }
      // Capacity, not relevance. A budget that fits only one of several matches
      // (or evicts every fact) otherwise reads as an index that held less.
      const budgetDrops: string[] = [];
      if (step.memory?.dropped_by_budget) {
        budgetDrops.push(`${step.memory.dropped_by_budget} result(s)`);
      }
      if (step.memory?.facts_dropped) {
        budgetDrops.push(`${step.memory.facts_dropped} fact(s)`);
      }
      if (budgetDrops.length > 0) {
        rows.push({
          label: `Step ${step.step ?? '?'} memory budget`,
          value: `${budgetDrops.join(' and ')} did not fit context_max_tokens`,
          color: 'var(--color-warning)',
        });
      }
      // A tool named in the prose that never actually ran. The answer says so in
      // words; this row names it without the user expanding anything else.
      if (step.claimed_tools && step.claimed_tools.length > 0) {
        rows.push({
          label: `Step ${step.step ?? '?'} claimed tool`,
          value: `${step.claimed_tools.join(', ')} — no successful call`,
          color: 'var(--color-warning)',
        });
      }
      // Name the real reason. "1 failed" alone leaves the user guessing whether
      // the tool was wrong or the check was.
      if (step.tool_error) {
        rows.push({
          label: `Step ${step.step ?? '?'} error`,
          value: step.tool_error,
          color: 'var(--color-warning)',
        });
      } else if (step.prior_failure) {
        rows.push({
          label: `Step ${step.step ?? '?'} earlier failure`,
          value: step.prior_failure,
          color: 'var(--color-text-tertiary)',
        });
      }
    }
    // Concurrency is only claimed when the run actually overlapped in time.
    for (const group of orchestration.parallel_groups ?? []) {
      rows.push({
        label: 'Parallel',
        value: `steps ${group.join(', ')} ran concurrently`,
        color: 'var(--color-text-tertiary)',
      });
    }
    // Where the time went, measured per stage by the coordinator. Kept separate
    // from the transport `total_ms` row above: "slow model" and "slow tool" are
    // different problems with different fixes.
    const timings = orchestration.timings;
    if (timings && typeof timings.total_ms === 'number') {
      const stageParts: string[] = [];
      if (timings.plan_ms != null) stageParts.push(`plan ${formatMs(timings.plan_ms)}`);
      if (timings.steps_ms != null) stageParts.push(`steps ${formatMs(timings.steps_ms)}`);
      if (timings.synthesis_ms != null) {
        stageParts.push(`synthesis ${formatMs(timings.synthesis_ms)}`);
      }
      rows.push({
        label: 'Stage time',
        value: `${stageParts.join(' \u00B7 ')}${stageParts.length ? ' \u00B7 ' : ''}total ${formatMs(timings.total_ms)}`,
        color: 'var(--color-text-tertiary)',
      });
    }
    // Real contradictions between steps are shown, never silently resolved.
    for (const conflict of orchestration.conflicts ?? []) {
      rows.push({ label: 'Conflict', value: conflict, color: 'var(--color-warning)' });
    }
    // An agent that cannot run here was withheld from the planner. Saying so is
    // better than a step that fails after the user has waited for it.
    for (const item of orchestration.unavailable_agents ?? []) {
      rows.push({
        label: `${item.agent} unavailable`,
        value: item.reason,
        color: 'var(--color-text-tertiary)',
      });
    }
    // The run's identity, so an answer can be joined to its receipts.
    if (orchestration.task_id || orchestration.project) {
      rows.push({
        label: 'Run',
        value: `${orchestration.task_id ?? ''}${orchestration.project ? ` (project: ${orchestration.project})` : ''}`,
        color: 'var(--color-text-tertiary)',
      });
    }
    // Step tallies as numbers. `failed` includes a step that "recovered" by
    // dropping its tool, because the requested work still did not happen.
    const progress = orchestration.progress;
    if (progress && progress.total > 0) {
      const tally = [`${progress.completed} completed`];
      if (progress.blocked) tally.push(`${progress.blocked} blocked`);
      if (progress.failed) tally.push(`${progress.failed} failed`);
      rows.push({
        label: 'Progress',
        value: `${progress.total} step(s) — ${tally.join(', ')}${progress.partial ? ' (partial)' : ''}`,
        color: progress.partial ? 'var(--color-warning)' : undefined,
      });
    }
    const receipts = orchestration.receipts_summary;
    if (receipts && receipts.total > 0) {
      const exec = Object.entries(receipts.execution ?? {})
        .map(([key, value]) => `${key} ${value}`)
        .join(', ');
      const verif = Object.entries(receipts.verification ?? {})
        .map(([key, value]) => `${key} ${value}`)
        .join(', ');
      rows.push({
        label: 'Receipts',
        value: `${receipts.total} operation receipt(s)${exec ? `; execution ${exec}` : ''}${verif ? `; verification ${verif}` : ''}`,
        color: 'var(--color-text-tertiary)',
      });
    }
    // One row per recorded operation. Four states are kept distinct because
    // collapsing them is how "it worked" becomes an unearned claim:
    //   verified   - ran and an independent check agreed
    //   executed   - ran, nothing checked it
    //   blocked    - never ran (denial, cancellation, dependency)
    //   failed     - ran and did not complete
    for (const receipt of orchestration.receipts ?? []) {
      const action = receipt.requested_action || receipt.type || 'operation';
      const id = receipt.operation_id ? receipt.operation_id.slice(0, 8) : '?';
      const label = `Op ${id}`;
      if (receipt.execution_status === 'blocked') {
        rows.push({
          label,
          value: `${action} — blocked${receipt.error ? `: ${receipt.error}` : ''}`,
          color: 'var(--color-warning)',
        });
        continue;
      }
      const state =
        receipt.execution_status !== 'succeeded'
          ? 'failed'
          : receipt.verification_status === 'verified'
            ? 'verified'
            : receipt.verification_status === 'verification_failed'
              ? 'ran, verification FAILED'
              : 'executed, not verified';
      const confirmation = receipt.confirmation_id
        ? ` · approved by ${receipt.confirmation_id.slice(0, 12)}`
        : '';
      rows.push({
        label,
        value: `${action} — ${state}${confirmation}`,
        color:
          state === 'verified'
            ? undefined
            : state === 'executed, not verified'
              ? 'var(--color-text-tertiary)'
              : 'var(--color-warning)',
      });
    }
    // Failures survive the retry that fixed them, so this row is not redundant
    // with the step rows: it is the only place a recovered failure stays visible.
    const failures = orchestration.failures;
    if (failures && Object.keys(failures.by_category ?? {}).length > 0) {
      const listed = Object.entries(failures.by_category)
        .map(([key, value]) => `${key} x${value}`)
        .join(', ');
      const recovered = failures.recovered ? ` (${failures.recovered} recovered)` : '';
      const blocked = failures.retry_blocked
        ? `; ${failures.retry_blocked} retry refused as unsafe`
        : '';
      rows.push({
        label: 'Failures',
        value: `${listed}${recovered}${blocked}`,
        color: 'var(--color-warning)',
      });
    }
    if (orchestration.synthesis?.withheld) {
      // The sentence was replaced by verified values, so the delivered answer is
      // grounded even though the model was wrong. Both facts belong on screen.
      rows.push({
        label: 'Synthesis',
        value: `model text withheld — it stated ${orchestration.synthesis.conflicts.join(', ')}; verified values ${orchestration.synthesis.verified_values.join(', ')}`,
        color: 'var(--color-warning)',
      });
    }
    const quality = orchestration.research_quality;
    if (quality) {
      const statuses = Object.entries(quality.claim_status ?? {})
        .map(([key, value]) => `${key} ${value}`)
        .join(', ');
      rows.push({
        label: 'Research',
        value: `${quality.sources_used} source(s) used${quality.sources_verified != null ? ` (${quality.sources_verified} re-fetch verified)` : ''}, ${quality.sources_rejected} rejected${statuses ? `; claims ${statuses}` : ''}`,
        color: quality.sources_rejected > 0 ? 'var(--color-warning)' : undefined,
      });
      for (const item of quality.rejected ?? []) {
        rows.push({
          label: `Not used: ${item.host || item.url}`,
          value: item.reason,
          color: 'var(--color-text-tertiary)',
        });
      }
      for (const item of quality.contradictions ?? []) {
        rows.push({
          label: 'Sources disagree',
          value: `${item.subject.join(', ')}: ${item.left} vs ${item.right}`,
          color: 'var(--color-warning)',
        });
      }
    }
    for (const item of orchestration.errors ?? []) {
      // `recovered` is not "did not happen": the run still hit this first.
      rows.push({
        label: item.step != null ? `Error (step ${item.step})` : 'Error',
        value: `${item.message}${item.recovered ? ' (recovered)' : ''}`,
        color: 'var(--color-warning)',
      });
    }
    for (const note of orchestration.needs_attention) {
      rows.push({ label: 'Attention', value: note, color: 'var(--color-warning)' });
    }
    for (const item of orchestration.limitations ?? []) {
      rows.push({
        label: 'Limitation',
        value: item,
        color: 'var(--color-text-tertiary)',
      });
    }
  }

  return (
    <div style={{ borderTop: '1px solid var(--color-border-subtle)', marginTop: '0.375rem' }}>
      {/* Collapsed row */}
      <button
        onClick={() => rows.length > 0 && setExpanded(!expanded)}
        className="flex items-center gap-2 w-full text-left py-1"
        style={{ cursor: rows.length > 0 ? 'pointer' : 'default' }}
      >
        <span
          className="w-1 h-1 rounded-full shrink-0"
          style={{ background: 'var(--color-accent)' }}
        />
        <span
          className="text-[11px] flex-1"
          style={{ color: 'var(--color-text-tertiary)', fontFamily: 'system-ui' }}
        >
          {summary}
        </span>
        {rows.length > 0 && (
          expanded
            ? <ChevronUp size={10} style={{ color: 'var(--color-text-tertiary)' }} />
            : <ChevronDown size={10} style={{ color: 'var(--color-text-tertiary)' }} />
        )}
      </button>

      {/* Expanded trace */}
      {expanded && rows.length > 0 && (
        <div
          className="rounded-lg mt-1 px-3 py-2"
          style={{ background: 'rgba(0, 0, 0, 0.15)' }}
        >
          <div className="grid gap-y-0.5" style={{ gridTemplateColumns: 'auto 1fr', columnGap: '1rem' }}>
            {rows.map((row) => (
              <div key={row.label} className="contents">
                <span className="text-[11px]" style={{ color: 'var(--color-text-tertiary)', fontFamily: 'monospace' }}>
                  {row.label}
                </span>
                <span
                  className="text-[11px]"
                  style={{ color: row.color || 'var(--color-text-secondary)', fontFamily: 'monospace' }}
                >
                  {row.value}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
