import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Check,
  Eye,
  Globe,
  History,
  ListChecks,
  Loader2,
  Mic,
  Monitor,
  Plug,
  RefreshCw,
  ShieldCheck,
  X,
} from 'lucide-react';
import {
  fetchActivityTraces,
  fetchAgentsHealth,
  fetchAvailableTools,
  fetchChannelStatus,
  fetchErrorAgents,
  fetchHudMode,
  fetchHudVoice,
  fetchLiveStatus,
  fetchPendingApprovals,
  fetchRuntimeStatus,
  fetchSecurityScan,
} from '../lib/api';
import type {
  ActivityTrace,
  AgentsHealth,
  ChannelStatus,
  HudModeState,
  HudVoiceState,
  LiveCapability,
  LiveStatus,
  ManagedAgent,
  PendingApproval,
  RuntimeComponentStatus,
  RuntimeStatus,
  SecurityScan,
  ToolInfo,
} from '../lib/api';
import { listConnectors } from '../lib/connectors-api';
import type { ConnectorInfo } from '../types/connectors';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type ControlCenterSection =
  | 'system'
  | 'voice'
  | 'computer'
  | 'vision'
  | 'research'
  | 'tasks'
  | 'integrations'
  | 'security'
  | 'activity';

export interface Slice<T> {
  data: T | null;
  error: string | null;
}

export interface ControlCenterData {
  liveStatus: Slice<LiveStatus>;
  runtimeStatus: Slice<RuntimeStatus>;
  tools: Slice<ToolInfo[]>;
  connectors: Slice<ConnectorInfo[]>;
  channelStatus: Slice<ChannelStatus>;
  approvals: Slice<PendingApproval[]>;
  securityScan: Slice<SecurityScan>;
  hudMode: Slice<HudModeState>;
  hudVoice: Slice<HudVoiceState>;
  traces: Slice<ActivityTrace[]>;
  agentsHealth: Slice<AgentsHealth>;
  errorAgents: Slice<ManagedAgent[]>;
}

const SECTIONS: Array<{
  id: ControlCenterSection;
  label: string;
  icon: typeof Activity;
  blurb: string;
}> = [
  { id: 'system', label: 'System Monitoring', icon: Activity, blurb: 'Runtime component health and live hardware telemetry.' },
  { id: 'voice', label: 'Voice Control', icon: Mic, blurb: 'Microphone, wake listener, speech pipeline and HUD voice state.' },
  { id: 'computer', label: 'Computer Control', icon: Monitor, blurb: 'Desktop automation tools and pending approval queue.' },
  { id: 'vision', label: 'Vision Center', icon: Eye, blurb: 'Vision runtime status and screen/OCR tools.' },
  { id: 'research', label: 'Browser & Research', icon: Globe, blurb: 'Browser automation readiness and recent research activity.' },
  { id: 'tasks', label: 'Task Manager', icon: ListChecks, blurb: 'Scheduled jobs, managed agents and agent errors.' },
  { id: 'integrations', label: 'Integrations', icon: Plug, blurb: 'Connectors, message channels and live connection state.' },
  { id: 'security', label: 'Security Center', icon: ShieldCheck, blurb: 'Read-only environment scan, approvals and degraded components.' },
  { id: 'activity', label: 'Activity History', icon: History, blurb: 'Recent execution traces recorded by the local runtime.' },
];

function emptyData(): ControlCenterData {
  return {
    liveStatus: { data: null, error: null },
    runtimeStatus: { data: null, error: null },
    tools: { data: null, error: null },
    connectors: { data: null, error: null },
    channelStatus: { data: null, error: null },
    approvals: { data: null, error: null },
    securityScan: { data: null, error: null },
    hudMode: { data: null, error: null },
    hudVoice: { data: null, error: null },
    traces: { data: null, error: null },
    agentsHealth: { data: null, error: null },
    errorAgents: { data: null, error: null },
  };
}

// ---------------------------------------------------------------------------
// Shared presentation helpers
// ---------------------------------------------------------------------------

export function stateColor(state?: string | null): string {
  switch ((state || '').toUpperCase()) {
    case 'READY':
    case 'OK':
    case 'PASS':
      return 'var(--color-success)';
    case 'STANDBY':
      return 'var(--color-accent)';
    case 'DEGRADED':
    case 'WARN':
    case 'WARNING':
      return 'var(--color-warning)';
    case 'FAILED':
    case 'FAIL':
    case 'ERROR':
      return 'var(--color-error)';
    default:
      return 'var(--color-text-tertiary)';
  }
}

function Panel({
  title,
  subtitle,
  right,
  children,
}: {
  title: string;
  subtitle?: string;
  right?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section
      className="p-5 rounded-xl"
      style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 mb-3">
        <div>
          <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>{title}</h2>
          {subtitle && (
            <p className="text-xs mt-1" style={{ color: 'var(--color-text-tertiary)' }}>{subtitle}</p>
          )}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}

function ErrorLine({ message }: { message?: string | null }) {
  if (!message) return null;
  return (
    <div
      className="flex items-start gap-1.5 text-xs mb-3"
      style={{ color: 'var(--color-warning)' }}
    >
      <AlertTriangle size={13} className="mt-0.5 shrink-0" />
      <span className="break-words">{message}</span>
    </div>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>{children}</div>
  );
}

function StatePill({ state }: { state?: string | null }) {
  const color = stateColor(state);
  return (
    <span
      className="text-[11px] px-2 py-0.5 rounded-full shrink-0"
      style={{
        color,
        background: `color-mix(in srgb, ${color} 12%, transparent)`,
      }}
    >
      {state || 'UNKNOWN'}
    </span>
  );
}

function fmtNumber(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'n/a';
  return value.toFixed(digits);
}

function runtimeComponent(
  slice: Slice<RuntimeStatus>,
  name: string,
): { component: RuntimeComponentStatus | undefined; error: string | null } {
  return {
    component: slice.data?.components.find((c) => c.name === name),
    error: slice.error || slice.data?.error || null,
  };
}

function RuntimeComponentCard({
  component,
  error,
  title,
}: {
  component?: RuntimeComponentStatus;
  error?: string | null;
  title: string;
}) {
  if (!component) {
    return (
      <div
        className="rounded-lg p-3"
        style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium" style={{ color: 'var(--color-text)' }}>{title}</span>
          <StatePill state="UNKNOWN" />
        </div>
        <div className="text-[11px] mt-1.5" style={{ color: 'var(--color-text-tertiary)' }}>
          {error || 'Runtime status did not report this component.'}
        </div>
      </div>
    );
  }
  return (
    <div
      className="rounded-lg p-3"
      style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium" style={{ color: 'var(--color-text)' }}>{title}</span>
        <StatePill state={component.state} />
      </div>
      <div className="text-[11px] mt-1.5 break-words" style={{ color: 'var(--color-text-secondary)' }}>
        {component.reason || 'No reason reported.'}
      </div>
      <div className="text-[10px] mt-1 flex flex-wrap gap-x-3 gap-y-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
        <span>{component.age_seconds === null ? 'age n/a' : `${fmtNumber(component.age_seconds, 1)}s ago`}</span>
        {component.stale && <span style={{ color: 'var(--color-warning)' }}>stale</span>}
        {Object.entries(component.details || {}).map(([key, value]) => (
          <span key={key} className="hud-mono">{key}: {String(value)}</span>
        ))}
      </div>
    </div>
  );
}

function ToolList({ tools, empty }: { tools: ToolInfo[]; empty: string }) {
  if (tools.length === 0) return <Empty>{empty}</Empty>;
  return (
    <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))' }}>
      {tools.map((tool) => (
        <div
          key={tool.name}
          className="rounded-lg p-3"
          style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium truncate" style={{ color: 'var(--color-text)' }}>{tool.name}</span>
            <span
              className="flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded-full shrink-0"
              style={{
                color: tool.configured ? 'var(--color-success)' : 'var(--color-warning)',
                background: tool.configured
                  ? 'color-mix(in srgb, var(--color-success) 12%, transparent)'
                  : 'color-mix(in srgb, var(--color-warning) 12%, transparent)',
              }}
            >
              {tool.configured ? <Check size={10} /> : <X size={10} />}
              {tool.configured ? 'configured' : 'needs setup'}
            </span>
          </div>
          <div className="text-[10px] mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
            {tool.category || 'uncategorized'} · {tool.source}
          </div>
          <p className="text-[11px] mt-1.5" style={{ color: 'var(--color-text-secondary)' }}>
            {tool.description || 'No description.'}
          </p>
          {tool.requires_credentials && tool.credential_keys.length > 0 && (
            <div className="text-[10px] mt-1 hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
              credentials: {tool.credential_keys.join(', ')}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function ConfirmNote() {
  return (
    <div className="text-[11px] mt-3" style={{ color: 'var(--color-text-tertiary)' }}>
      This view is read-only. It shows state reported by the local backend and never fabricates a ready indicator.
    </div>
  );
}

// ---------------------------------------------------------------------------
// Section panels
// ---------------------------------------------------------------------------

function SystemPanel({ data }: { data: ControlCenterData }) {
  const runtime = data.runtimeStatus;
  const live = data.liveStatus;
  const system = live.data?.system;
  return (
    <div className="space-y-4">
      <Panel
        title="Runtime components"
        subtitle="From /v1/status; UNKNOWN is shown whenever evidence is missing or stale."
        right={runtime.data ? <StatePill state={runtime.data.overall} /> : undefined}
      >
        <ErrorLine message={runtime.error || runtime.data?.error} />
        {!runtime.data ? (
          <Empty>Runtime status not loaded yet.</Empty>
        ) : (
          <>
            <div className="flex flex-wrap gap-2 mb-3 text-[11px]">
              {Object.entries(runtime.data.summary || {}).map(([state, count]) => (
                <span
                  key={state}
                  className="px-2 py-0.5 rounded-full hud-mono"
                  style={{
                    color: stateColor(state),
                    background: `color-mix(in srgb, ${stateColor(state)} 12%, transparent)`,
                  }}
                >
                  {state}: {count}
                </span>
              ))}
            </div>
            <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))' }}>
              {runtime.data.components.map((component) => (
                <RuntimeComponentCard key={component.name} component={component} title={component.name} />
              ))}
            </div>
          </>
        )}
      </Panel>

      <Panel title="Host telemetry" subtitle="From /v1/live-status.">
        <ErrorLine message={live.error || system?.error} />
        {!system ? (
          <Empty>Live system snapshot not loaded yet.</Empty>
        ) : (
          <div className="grid gap-3 sm:grid-cols-3">
            <div
              className="rounded-lg p-3"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
            >
              <div className="text-[10px] uppercase tracking-wide" style={{ color: 'var(--color-text-tertiary)' }}>CPU</div>
              <div className="text-lg font-semibold hud-mono mt-1" style={{ color: 'var(--color-text)' }}>
                {system.cpu.percent === null || system.cpu.percent === undefined ? 'n/a' : `${fmtNumber(system.cpu.percent)}%`}
              </div>
              <div className="text-[11px] mt-0.5 truncate" style={{ color: 'var(--color-text-tertiary)' }}>
                {system.cpu.brand || 'Unknown CPU'} · {system.cpu.count ?? '?'} cores
              </div>
            </div>
            <div
              className="rounded-lg p-3"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
            >
              <div className="text-[10px] uppercase tracking-wide" style={{ color: 'var(--color-text-tertiary)' }}>Memory</div>
              <div className="text-lg font-semibold hud-mono mt-1" style={{ color: 'var(--color-text)' }}>
                {system.memory.percent === null || system.memory.percent === undefined ? 'n/a' : `${fmtNumber(system.memory.percent)}%`}
              </div>
              <div className="text-[11px] mt-0.5 hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
                {fmtNumber(system.memory.used_gb, 1)} / {fmtNumber(system.memory.total_gb, 1)} GB
              </div>
            </div>
            <div
              className="rounded-lg p-3"
              style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
            >
              <div className="text-[10px] uppercase tracking-wide" style={{ color: 'var(--color-text-tertiary)' }}>GPU</div>
              <div className="text-sm font-semibold mt-1 truncate" style={{ color: 'var(--color-text)' }}>
                {system.gpu?.name || 'No GPU detected'}
              </div>
              <div className="text-[11px] mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
                {system.gpu?.live
                  ? `live · load ${fmtNumber(system.gpu.utilization_percent)}% · ${fmtNumber(system.gpu.memory_used_mb)}/${fmtNumber(system.gpu.memory_total_mb)} MB`
                  : system.gpu?.reason || 'Live GPU telemetry unavailable.'}
              </div>
            </div>
          </div>
        )}
        <ConfirmNote />
      </Panel>
    </div>
  );
}

function CapabilityChip({ cap }: { cap: LiveCapability }) {
  return (
    <span
      className="flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full"
      title={cap.ready ? cap.label : [cap.reason, ...(cap.missing_packages || []), ...(cap.missing_models || [])].filter(Boolean).join(', ') || cap.label}
      style={{
        color: cap.ready ? 'var(--color-success)' : 'var(--color-warning)',
        background: cap.ready
          ? 'color-mix(in srgb, var(--color-success) 12%, transparent)'
          : 'color-mix(in srgb, var(--color-warning) 12%, transparent)',
      }}
    >
      {cap.ready ? <Check size={11} /> : <X size={11} />}
      {cap.label}
    </span>
  );
}

function VoicePanel({ data }: { data: ControlCenterData }) {
  const live = data.liveStatus;
  const mic = live.data?.microphone;
  const speech = live.data?.speech;
  const wake = runtimeComponent(data.runtimeStatus, 'wake');
  return (
    <div className="space-y-4">
      <Panel title="Voice pipeline" subtitle="From /v1/live-status; read-only status.">
        <ErrorLine message={live.error || mic?.error} />
        {!mic || !speech ? (
          <Empty>Live voice snapshot not loaded yet.</Empty>
        ) : (
          <div className="space-y-3">
            <div className="text-xs" style={{ color: 'var(--color-text)' }}>
              <span className="text-[10px] uppercase tracking-wide block mb-0.5" style={{ color: 'var(--color-text-tertiary)' }}>Input device</span>
              <span
                className="inline-block w-1.5 h-1.5 rounded-full mr-1.5"
                style={{ background: mic.input?.resolved ? 'var(--color-success)' : 'var(--color-error)' }}
              />
              {mic.input?.resolved ? mic.input.name || 'Default input' : mic.input?.error || 'No input device resolved'}
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span style={{ color: 'var(--color-text-secondary)' }}>Wake listener:</span>
              <span className="hud-mono" style={{ color: 'var(--color-text)' }}>{mic.wake?.state || 'unknown'}</span>
              {mic.wake?.reason && (
                <span className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>{mic.wake.reason}</span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span style={{ color: 'var(--color-text-secondary)' }}>Microphone guard:</span>
              <span className="hud-mono" style={{ color: mic.guard_held ? 'var(--color-accent)' : 'var(--color-text-tertiary)' }}>
                {mic.guard_held ? `held by ${mic.guard_owner || 'unknown'}` : 'free'}
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <span
                className="text-[11px] px-2 py-0.5 rounded-full"
                style={{
                  color: mic.voice?.ready ? 'var(--color-success)' : 'var(--color-warning)',
                  background: mic.voice?.ready
                    ? 'color-mix(in srgb, var(--color-success) 12%, transparent)'
                    : 'color-mix(in srgb, var(--color-warning) 12%, transparent)',
                }}
              >
                pipeline {mic.voice?.ready ? 'ready' : 'incomplete'}
              </span>
              {(mic.voice?.capabilities || []).map((cap) => (
                <CapabilityChip key={cap.key} cap={cap} />
              ))}
              {(!mic.voice?.capabilities || mic.voice.capabilities.length === 0) && (
                <Empty>No capability data.</Empty>
              )}
            </div>
            <div
              className="pt-3 text-[11px] space-y-1"
              style={{ borderTop: '1px solid var(--color-border-subtle)', color: 'var(--color-text-tertiary)' }}
            >
              <div className="flex justify-between gap-2">
                <span>STT</span>
                <span className="hud-mono truncate" style={{ color: 'var(--color-text-secondary)' }}>
                  {speech.stt.backend || 'n/a'} · {speech.stt.model || 'n/a'}
                  {speech.stt.language ? ` · ${speech.stt.language}` : ''}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>TTS</span>
                <span className="hud-mono truncate" style={{ color: 'var(--color-text-secondary)' }}>
                  {speech.tts.active_backend || speech.tts.backend || 'n/a'} · {speech.tts.available ? 'available' : 'unavailable'}
                  {speech.tts.default_voice || speech.tts.configured_voice_id
                    ? ` · ${speech.tts.default_voice || speech.tts.configured_voice_id}`
                    : ''}
                </span>
              </div>
            </div>
          </div>
        )}
      </Panel>

      <Panel title="HUD mode &amp; wake component" subtitle="From /v1/hud/mode, /v1/hud/voice and /v1/status.">
        <div className="grid gap-3 sm:grid-cols-3">
          <div
            className="rounded-lg p-3"
            style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
          >
            <div className="text-[10px] uppercase tracking-wide" style={{ color: 'var(--color-text-tertiary)' }}>HUD mode</div>
            <div className="text-sm font-semibold hud-mono mt-1" style={{ color: 'var(--color-text)' }}>
              {data.hudMode.data?.mode || (data.hudMode.error ? 'unavailable' : 'loading')}
            </div>
            <ErrorLine message={data.hudMode.error} />
          </div>
          <div
            className="rounded-lg p-3"
            style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
          >
            <div className="text-[10px] uppercase tracking-wide" style={{ color: 'var(--color-text-tertiary)' }}>HUD voice</div>
            <div className="text-sm font-semibold mt-1 break-words" style={{ color: 'var(--color-text)' }}>
              {data.hudVoice.data
                ? [data.hudVoice.data.label, data.hudVoice.data.backend, data.hudVoice.data.voice_id].filter(Boolean).join(' · ') || 'reported without details'
                : data.hudVoice.error ? 'unavailable' : 'loading'}
            </div>
            <ErrorLine message={data.hudVoice.error} />
          </div>
          <RuntimeComponentCard component={wake.component} error={wake.error} title="wake" />
        </div>
        <ConfirmNote />
      </Panel>
    </div>
  );
}

function isComputerTool(tool: ToolInfo): boolean {
  const category = (tool.category || '').toLowerCase();
  const name = (tool.name || '').toLowerCase();
  return (
    ['desktop', 'computer', 'filesystem', 'shell', 'system'].includes(category) ||
    /(desktop|computer|shell|terminal|clipboard|window|keyboard|mouse)/.test(name)
  );
}

function ComputerPanel({ data }: { data: ControlCenterData }) {
  const tools = (data.tools.data || []).filter(isComputerTool);
  const approvals = data.approvals.data || [];
  return (
    <div className="space-y-4">
      <Panel
        title="Desktop & system tools"
        subtitle="Tool readiness from /v1/tools; unconfigured tools are flagged, not hidden."
        right={<span className="text-[11px] hud-mono" style={{ color: 'var(--color-text-secondary)' }}>{tools.length} tools</span>}
      >
        <ErrorLine message={data.tools.error} />
        {!data.tools.data ? (
          <Empty>Tool list not loaded yet.</Empty>
        ) : (
          <ToolList tools={tools} empty="No desktop or system tools are registered." />
        )}
      </Panel>

      <Panel
        title="Pending approvals"
        subtitle="From /v1/approvals/pending. Actions require explicit approval before execution."
        right={<span className="text-[11px] hud-mono" style={{ color: 'var(--color-text-secondary)' }}>{approvals.length} pending</span>}
      >
        <ErrorLine message={data.approvals.error} />
        {!data.approvals.data ? (
          <Empty>Approval queue not loaded yet.</Empty>
        ) : approvals.length === 0 ? (
          <Empty>No pending approvals.</Empty>
        ) : (
          <div className="space-y-2">
            {approvals.map((action) => (
              <div
                key={action.id}
                className="rounded-lg p-3"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-medium" style={{ color: 'var(--color-text)' }}>
                    {action.description || action.action_type}
                  </span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded-full" style={{ color: 'var(--color-warning)', background: 'color-mix(in srgb, var(--color-warning) 12%, transparent)' }}>
                    {action.tier} · {action.status}
                  </span>
                </div>
                <div className="text-[10px] mt-1 hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
                  {action.action_type} · created {action.created_at || 'n/a'}
                </div>
              </div>
            ))}
          </div>
        )}
        <ConfirmNote />
      </Panel>
    </div>
  );
}

function VisionPanel({ data }: { data: ControlCenterData }) {
  const vision = runtimeComponent(data.runtimeStatus, 'vision');
  const tools = (data.tools.data || []).filter((tool) => {
    const category = (tool.category || '').toLowerCase();
    const name = (tool.name || '').toLowerCase();
    return category === 'vision' || /(vision|ocr|screenshot|camera|screen)/.test(name);
  });
  return (
    <div className="space-y-4">
      <Panel title="Vision runtime" subtitle="From /v1/status (vision probe: OCR languages / capture readiness).">
        <RuntimeComponentCard component={vision.component} error={vision.error} title="vision" />
      </Panel>
      <Panel
        title="Vision tools"
        subtitle="Tool readiness from /v1/tools."
        right={<span className="text-[11px] hud-mono" style={{ color: 'var(--color-text-secondary)' }}>{tools.length} tools</span>}
      >
        <ErrorLine message={data.tools.error} />
        {!data.tools.data ? (
          <Empty>Tool list not loaded yet.</Empty>
        ) : (
          <ToolList tools={tools} empty="No vision or screen tools are registered." />
        )}
      </Panel>
      <ConfirmNote />
    </div>
  );
}

function isBrowserTool(tool: ToolInfo): boolean {
  const category = (tool.category || '').toLowerCase();
  const name = (tool.name || '').toLowerCase();
  return category === 'browser' || /(browser|web_|navigate|deep_research|research)/.test(name);
}

function traceMentions(trace: ActivityTrace, pattern: RegExp): boolean {
  const haystack = `${trace.id} ${JSON.stringify(trace.steps || [])}`.toLowerCase();
  return pattern.test(haystack);
}

function ResearchPanel({ data }: { data: ControlCenterData }) {
  const browser = runtimeComponent(data.runtimeStatus, 'browser');
  const tools = (data.tools.data || []).filter(isBrowserTool);
  const traces = (data.traces.data || []).filter((trace) =>
    traceMentions(trace, /(browser|research|web_|navigate)/),
  );
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <RuntimeComponentCard component={browser.component} error={browser.error} title="browser" />
        <div
          className="rounded-lg p-3"
          style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
        >
          <div className="text-xs font-medium" style={{ color: 'var(--color-text)' }}>Deep research route</div>
          <div className="text-[11px] mt-1.5" style={{ color: 'var(--color-text-secondary)' }}>
            Research runs are started from Chat (POST /api/research). This panel reports browser readiness and recent
            browser/research traces; it does not start a research job.
          </div>
        </div>
      </div>
      <Panel
        title="Browser tools"
        subtitle="Tool readiness from /v1/tools."
        right={<span className="text-[11px] hud-mono" style={{ color: 'var(--color-text-secondary)' }}>{tools.length} tools</span>}
      >
        <ErrorLine message={data.tools.error} />
        {!data.tools.data ? (
          <Empty>Tool list not loaded yet.</Empty>
        ) : (
          <ToolList tools={tools} empty="No browser tools are registered." />
        )}
      </Panel>
      <Panel title="Recent browser &amp; research traces" subtitle="Filtered from /v1/traces.">
        <ErrorLine message={data.traces.error} />
        {!data.traces.data ? (
          <Empty>Traces not loaded yet.</Empty>
        ) : traces.length === 0 ? (
          <Empty>No browser or research traces recorded.</Empty>
        ) : (
          <div className="space-y-1.5">
            {traces.slice(0, 10).map((trace) => (
              <div
                key={trace.id}
                className="flex flex-wrap items-center justify-between gap-2 text-[11px] px-2.5 py-2 rounded-lg"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
              >
                <span className="hud-mono truncate" style={{ color: 'var(--color-text)' }}>{trace.id}</span>
                <span className="hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
                  {trace.created_at || 'time n/a'} · {fmtNumber(trace.duration_ms)} ms · {trace.steps?.length ?? 0} steps
                  {(trace.steps || []).length > 0
                    ? ' · ' + Array.from(new Set((trace.steps || []).map((step) => String(step.step_type || 'step')))).join(', ')
                    : ''}
                </span>
              </div>
            ))}
          </div>
        )}
      </Panel>
      <ConfirmNote />
    </div>
  );
}

function TasksPanel({ data }: { data: ControlCenterData }) {
  const jobs = data.liveStatus.data?.jobs;
  const health = data.agentsHealth.data;
  const errors = data.errorAgents.data || [];
  return (
    <div className="space-y-4">
      <Panel title="Scheduled jobs" subtitle="From /v1/live-status scheduler section.">
        <ErrorLine message={data.liveStatus.error || jobs?.scheduler.error} />
        {!jobs ? (
          <Empty>Job snapshot not loaded yet.</Empty>
        ) : (
          <>
            <div className="flex flex-wrap gap-2 text-[11px] hud-mono mb-3">
              <span style={{ color: 'var(--color-text)' }}>{jobs.scheduler.active} active</span>
              <span style={{ color: 'var(--color-text-tertiary)' }}>{jobs.scheduler.total} total</span>
              <span style={{ color: 'var(--color-text-tertiary)' }}>{jobs.scheduler.paused} paused</span>
              <span style={{ color: 'var(--color-text-tertiary)' }}>{jobs.scheduler.cancelled} cancelled</span>
            </div>
            {jobs.scheduler.upcoming.length === 0 ? (
              <Empty>No upcoming scheduled jobs.</Empty>
            ) : (
              <div className="space-y-1.5">
                {jobs.scheduler.upcoming.map((job) => (
                  <div
                    key={job.id}
                    className="flex flex-wrap items-center justify-between gap-2 text-[11px] px-2.5 py-2 rounded-lg"
                    style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
                  >
                    <span className="truncate" style={{ color: 'var(--color-text)' }}>
                      {job.kind ? `[${job.kind}] ` : ''}{job.prompt || job.id}
                    </span>
                    <span className="hud-mono shrink-0" style={{ color: 'var(--color-text-tertiary)' }}>
                      {job.agent || 'simple'} · {job.next_run ? new Date(job.next_run).toLocaleString() : 'time n/a'}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </Panel>

      <Panel title="Managed agents" subtitle="From /v1/live-status, /v1/agents/health and /v1/agents/errors.">
        <ErrorLine message={jobs?.agents.error || data.agentsHealth.error} />
        {jobs ? (
          <div className="text-xs mb-3" style={{ color: 'var(--color-text)' }}>
            {jobs.agents.running} running / {jobs.agents.total} managed
            {jobs.agents.names.length > 0 && (
              <span className="ml-2 text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
                {jobs.agents.names.join(', ')}
              </span>
            )}
          </div>
        ) : (
          <Empty>Agent snapshot not loaded yet.</Empty>
        )}
        {health && (
          <div className="flex flex-wrap gap-1.5 mb-3 text-[11px]">
            <span className="px-2 py-0.5 rounded-full" style={{ color: 'var(--color-text)', background: 'var(--color-bg)' }}>
              total {health.total}
            </span>
            {Object.entries(health.by_status || {}).map(([status, count]) => (
              <span
                key={status}
                className="px-2 py-0.5 rounded-full hud-mono"
                style={{
                  color: status === 'error' || status === 'needs_attention' || status === 'stalled' || status === 'budget_exceeded'
                    ? 'var(--color-error)'
                    : status === 'running'
                      ? 'var(--color-success)'
                      : 'var(--color-text-secondary)',
                  background: 'var(--color-bg)',
                }}
              >
                {status}: {count}
              </span>
            ))}
          </div>
        )}
        <ErrorLine message={data.errorAgents.error} />
        {errors.length > 0 ? (
          <div className="space-y-1.5">
            {errors.map((agent) => (
              <div
                key={agent.id}
                className="flex flex-wrap items-center justify-between gap-2 text-[11px] px-2.5 py-2 rounded-lg"
                style={{ background: 'color-mix(in srgb, var(--color-error) 8%, var(--color-bg))', border: '1px solid var(--color-border-subtle)' }}
              >
                <span className="truncate" style={{ color: 'var(--color-text)' }}>{agent.name || agent.id}</span>
                <span className="hud-mono shrink-0" style={{ color: 'var(--color-error)' }}>{agent.status}</span>
              </div>
            ))}
          </div>
        ) : (
          <Empty>No agents are reporting error or attention states.</Empty>
        )}
      </Panel>
      <ConfirmNote />
    </div>
  );
}

function renderAdapterValue(value: unknown): string {
  if (value === null || value === undefined) return 'n/a';
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    const text = JSON.stringify(value);
    return text.length > 80 ? `${text.slice(0, 77)}...` : text;
  } catch {
    return String(value);
  }
}

function IntegrationsPanel({ data }: { data: ControlCenterData }) {
  const connectors = data.connectors.data || [];
  const connected = connectors.filter((c) => c.connected).length;
  const channels = data.channelStatus.data;
  return (
    <div className="space-y-4">
      <Panel
        title="Data-connected sources"
        subtitle="From /v1/connectors."
        right={<span className="text-[11px] hud-mono" style={{ color: 'var(--color-text-secondary)' }}>{connected}/{connectors.length} connected</span>}
      >
        <ErrorLine message={data.connectors.error} />
        {!data.connectors.data ? (
          <Empty>Connectors not loaded yet.</Empty>
        ) : connectors.length === 0 ? (
          <Empty>No connectors registered.</Empty>
        ) : (
          <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))' }}>
            {connectors.map((connector) => (
              <div
                key={connector.connector_id}
                className="rounded-lg p-3"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium truncate" style={{ color: 'var(--color-text)' }}>
                    {connector.display_name || connector.connector_id}
                  </span>
                  <span
                    className="w-1.5 h-1.5 rounded-full shrink-0"
                    style={{ background: connector.connected ? 'var(--color-success)' : 'var(--color-border)' }}
                  />
                </div>
                <div className="text-[10px] mt-1 hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
                  {connector.connector_id} · {connector.auth_type} · {connector.connected ? 'connected' : 'disconnected'}
                  {typeof connector.chunks === 'number' ? ` · ${connector.chunks} chunks` : ''}
                </div>
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel
        title="Messaging channels"
        subtitle="From /v1/channels/status."
        right={channels ? <StatePill state={channels.status === 'connected' ? 'READY' : channels.status} /> : undefined}
      >
        <ErrorLine message={data.channelStatus.error} />
        {!channels ? (
          <Empty>Channel status not loaded yet.</Empty>
        ) : channels.adapters.length === 0 ? (
          <Empty>No channel adapters are configured.</Empty>
        ) : (
          <div className="space-y-2">
            {channels.adapters.map((adapter, index) => (
              <div
                key={`${String(adapter.name ?? adapter.channel ?? index)}-${index}`}
                className="rounded-lg p-2.5 text-[11px]"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
              >
                <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                  {Object.entries(adapter).map(([key, value]) => (
                    <span key={key} className="hud-mono" style={{ color: key === 'status' ? stateColor(String(value)) : 'var(--color-text-secondary)' }}>
                      {key}: {renderAdapterValue(value)}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel title="Live integrations snapshot" subtitle="From /v1/live-status integrations section.">
        <ErrorLine message={data.liveStatus.error || data.liveStatus.data?.integrations.error} />
        {data.liveStatus.data ? (
          <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            {data.liveStatus.data.integrations.connected}/{data.liveStatus.data.integrations.total} connected
            {data.liveStatus.data.integrations.items.some((item) => item.error) && (
              <span className="ml-2" style={{ color: 'var(--color-warning)' }}>one or more connectors report an error</span>
            )}
          </div>
        ) : (
          <Empty>Live integration snapshot not loaded yet.</Empty>
        )}
      </Panel>
      <ConfirmNote />
    </div>
  );
}

function SecurityPanel({ data }: { data: ControlCenterData }) {
  const scan = data.securityScan.data;
  const approvals = data.approvals.data || [];
  const riskyComponents = (data.runtimeStatus.data?.components || []).filter((c) =>
    ['DEGRADED', 'FAILED'].includes((c.state || '').toUpperCase()),
  );
  return (
    <div className="space-y-4">
      <Panel
        title="Environment security scan"
        subtitle="Read-only audit from /v1/security/scan."
        right={scan ? (
          <StatePill state={scan.has_failures ? 'FAILED' : scan.has_warnings ? 'DEGRADED' : 'READY'} />
        ) : undefined}
      >
        <ErrorLine message={data.securityScan.error} />
        {!scan ? (
          <Empty>Security scan not loaded yet.</Empty>
        ) : scan.findings.length === 0 ? (
          <Empty>Scan returned no findings.</Empty>
        ) : (
          <div className="space-y-1.5">
            {scan.findings.map((finding) => (
              <div
                key={`${finding.name}-${finding.platform || ''}`}
                className="rounded-lg p-2.5"
                style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium" style={{ color: 'var(--color-text)' }}>{finding.name}</span>
                  <StatePill state={finding.status} />
                </div>
                <div className="text-[11px] mt-1 break-words" style={{ color: 'var(--color-text-secondary)' }}>
                  {finding.message}
                </div>
              </div>
            ))}
          </div>
        )}
        <ConfirmNote />
      </Panel>

      <div className="grid gap-3 sm:grid-cols-2">
        <Panel title="Pending approvals" subtitle="From /v1/approvals/pending.">
          <ErrorLine message={data.approvals.error} />
          {data.approvals.data ? (
            <div className="text-xs" style={{ color: approvals.length > 0 ? 'var(--color-warning)' : 'var(--color-text-secondary)' }}>
              {approvals.length} action{approvals.length === 1 ? '' : 's'} awaiting decision
            </div>
          ) : (
            <Empty>Approval queue not loaded yet.</Empty>
          )}
        </Panel>
        <Panel title="Degraded or failed components" subtitle="Filtered from /v1/status.">
          <ErrorLine message={data.runtimeStatus.error} />
          {!data.runtimeStatus.data ? (
            <Empty>Runtime status not loaded yet.</Empty>
          ) : riskyComponents.length === 0 ? (
            <Empty>No component reported DEGRADED or FAILED.</Empty>
          ) : (
            <div className="space-y-1.5">
              {riskyComponents.map((component) => (
                <div key={component.name} className="flex items-center justify-between gap-2 text-[11px]">
                  <span style={{ color: 'var(--color-text)' }}>{component.name}</span>
                  <StatePill state={component.state} />
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}

function ActivityPanel({ data }: { data: ControlCenterData }) {
  const traces = data.traces.data || [];
  return (
    <div className="space-y-4">
      <Panel
        title="Recent traces"
        subtitle="From /v1/traces?limit=50."
        right={<span className="text-[11px] hud-mono" style={{ color: 'var(--color-text-secondary)' }}>{traces.length} traces</span>}
      >
        <ErrorLine message={data.traces.error} />
        {!data.traces.data ? (
          <Empty>Activity history not loaded yet.</Empty>
        ) : traces.length === 0 ? (
          <Empty>No traces recorded yet.</Empty>
        ) : (
          <div className="space-y-1.5">
            {traces.map((trace) => {
              const steps = trace.steps || [];
              const stepTypes = Array.from(
                new Set(steps.map((step) => String(step.step_type || 'step'))),
              );
              return (
                <div
                  key={trace.id}
                  className="rounded-lg px-2.5 py-2"
                  style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-subtle)' }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <span className="hud-mono truncate" style={{ color: 'var(--color-text)' }}>{trace.id}</span>
                    <span className="hud-mono shrink-0" style={{ color: 'var(--color-text-tertiary)' }}>
                      {trace.created_at ? new Date(trace.created_at).toLocaleString() : 'time n/a'} · {fmtNumber(trace.duration_ms)} ms
                    </span>
                  </div>
                  <div className="text-[10px] mt-1 hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
                    {steps.length} steps{stepTypes.length > 0 ? ` · ${stepTypes.join(', ')}` : ''}
                  </div>
                </div>
              );
            })}
          </div>
        )}
        <ConfirmNote />
      </Panel>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Pure view (used by the page and static render tests)
// ---------------------------------------------------------------------------

export function ControlCenterView({
  section,
  data,
  onSelect,
  updatedAt,
  loading,
  onRefresh,
}: {
  section: ControlCenterSection;
  data: ControlCenterData;
  onSelect: (section: ControlCenterSection) => void;
  updatedAt?: number | null;
  loading?: boolean;
  onRefresh?: () => void;
}) {
  const active = SECTIONS.find((item) => item.id === section) || SECTIONS[0];
  return (
    <div className="flex-1 overflow-y-auto px-6 py-8">
      <div className="max-w-5xl mx-auto">
        <header className="mb-5 flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold" style={{ color: 'var(--color-text)' }}>Control Center</h1>
            <p className="text-sm mt-1 max-w-2xl" style={{ color: 'var(--color-text-secondary)' }}>
              Real backend-connected panels for voice, computer, vision, research, tasks, integrations, monitoring,
              security and activity. Values come from local API responses; missing data is shown as unavailable.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {updatedAt && (
              <span className="text-[11px] hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
                updated {new Date(updatedAt).toLocaleTimeString()}
              </span>
            )}
            {onRefresh && (
              <button
                type="button"
                onClick={onRefresh}
                disabled={loading}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-40"
                style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }}
              >
                <RefreshCw size={13} className={loading ? 'animate-spin' : undefined} />
                Refresh
              </button>
            )}
          </div>
        </header>

        <div className="flex flex-wrap gap-1.5 mb-5" role="tablist" aria-label="Control Center sections">
          {SECTIONS.map((item) => {
            const Icon = item.icon;
            const isActive = item.id === active.id;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => onSelect(item.id)}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs transition-colors cursor-pointer"
                style={{
                  background: isActive ? 'var(--color-accent-subtle)' : 'var(--color-bg-secondary)',
                  color: isActive ? 'var(--color-accent)' : 'var(--color-text-secondary)',
                  border: `1px solid ${isActive ? 'var(--color-accent)' : 'var(--color-border)'}`,
                  fontWeight: isActive ? 600 : 400,
                }}
              >
                <Icon size={13} />
                {item.label}
              </button>
            );
          })}
        </div>

        <p className="text-xs mb-4" style={{ color: 'var(--color-text-tertiary)' }}>{active.blurb}</p>

        {active.id === 'system' && <SystemPanel data={data} />}
        {active.id === 'voice' && <VoicePanel data={data} />}
        {active.id === 'computer' && <ComputerPanel data={data} />}
        {active.id === 'vision' && <VisionPanel data={data} />}
        {active.id === 'research' && <ResearchPanel data={data} />}
        {active.id === 'tasks' && <TasksPanel data={data} />}
        {active.id === 'integrations' && <IntegrationsPanel data={data} />}
        {active.id === 'security' && <SecurityPanel data={data} />}
        {active.id === 'activity' && <ActivityPanel data={data} />}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page container
// ---------------------------------------------------------------------------

function toSlice<T>(result: PromiseSettledResult<T>): Slice<T> {
  if (result.status === 'fulfilled') return { data: result.value, error: null };
  const reason = result.reason;
  return { data: null, error: reason instanceof Error ? reason.message : String(reason) };
}

export function ControlCenterPage() {
  const [section, setSection] = useState<ControlCenterSection>('system');
  const [data, setData] = useState<ControlCenterData>(emptyData);
  const [loading, setLoading] = useState(true);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    const results = await Promise.allSettled([
      fetchLiveStatus(),
      fetchRuntimeStatus(),
      fetchAvailableTools(),
      listConnectors(),
      fetchChannelStatus(),
      fetchPendingApprovals(),
      fetchSecurityScan(),
      fetchHudMode(),
      fetchHudVoice(),
      fetchActivityTraces(50),
      fetchAgentsHealth(),
      fetchErrorAgents(),
    ]);
    const [
      liveStatus,
      runtimeStatus,
      tools,
      connectors,
      channelStatus,
      approvals,
      securityScan,
      hudMode,
      hudVoice,
      traces,
      agentsHealth,
      errorAgents,
    ] = results as [
      PromiseSettledResult<LiveStatus>,
      PromiseSettledResult<RuntimeStatus>,
      PromiseSettledResult<ToolInfo[]>,
      PromiseSettledResult<ConnectorInfo[]>,
      PromiseSettledResult<ChannelStatus>,
      PromiseSettledResult<PendingApproval[]>,
      PromiseSettledResult<SecurityScan>,
      PromiseSettledResult<HudModeState>,
      PromiseSettledResult<HudVoiceState>,
      PromiseSettledResult<ActivityTrace[]>,
      PromiseSettledResult<AgentsHealth>,
      PromiseSettledResult<ManagedAgent[]>,
    ];
    setData({
      liveStatus: toSlice(liveStatus),
      runtimeStatus: toSlice(runtimeStatus),
      tools: toSlice(tools),
      connectors: toSlice(connectors),
      channelStatus: toSlice(channelStatus),
      approvals: toSlice(approvals),
      securityScan: toSlice(securityScan),
      hudMode: toSlice(hudMode),
      hudVoice: toSlice(hudVoice),
      traces: toSlice(traces),
      agentsHealth: toSlice(agentsHealth),
      errorAgents: toSlice(errorAgents),
    });
    setUpdatedAt(Date.now());
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <ControlCenterView
      section={section}
      data={data}
      onSelect={setSection}
      updatedAt={updatedAt}
      loading={loading}
      onRefresh={() => { void load(); }}
    />
  );
}