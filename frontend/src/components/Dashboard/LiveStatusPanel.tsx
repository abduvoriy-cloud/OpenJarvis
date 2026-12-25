import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Check,
  Clock,
  Cpu,
  HardDrive,
  Mic,
  Plug,
  X,
} from 'lucide-react';
import { fetchLiveStatus } from '../../lib/api';
import type {
  LiveConnector,
  LiveStatus,
  LiveStatusJobs,
  LiveStatusMicrophone,
  LiveStatusSystem,
} from '../../lib/api';

const POLL_MS = 3000;

function fmt(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return value.toFixed(digits);
}

function timeAgoOrLocal(iso: string | null | undefined): string {
  if (!iso) return '—';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString();
}

function Meter({ percent }: { percent: number | null | undefined }) {
  const safe =
    typeof percent === 'number' && Number.isFinite(percent)
      ? Math.max(0, Math.min(100, percent))
      : null;
  return (
    <div
      className="h-1.5 rounded-full overflow-hidden"
      style={{ background: 'var(--color-border-subtle)' }}
    >
      {safe !== null && (
        <div
          className="h-full rounded-full transition-all duration-500"
          style={{
            width: `${safe}%`,
            background:
              safe >= 85
                ? 'var(--color-error)'
                : safe >= 65
                  ? 'var(--color-warning)'
                  : 'var(--color-accent)',
          }}
        />
      )}
    </div>
  );
}

function SectionError({ message }: { message?: string | null }) {
  if (!message) return null;
  return (
    <div
      className="flex items-start gap-1.5 text-[11px] mt-2"
      style={{ color: 'var(--color-warning)' }}
    >
      <AlertTriangle size={12} className="mt-0.5 shrink-0" />
      <span className="break-words">{message}</span>
    </div>
  );
}

function SystemCard({ system }: { system: LiveStatusSystem }) {
  const { cpu, memory, gpu } = system;
  return (
    <div className="hud-panel p-5">
      <h3 className="hud-label flex items-center gap-2 mb-4">
        <Activity size={12} style={{ color: 'var(--color-accent)' }} />
        System
      </h3>

      <div className="space-y-4">
        <div>
          <div className="flex items-center justify-between mb-1.5">
            <span className="flex items-center gap-1.5 text-xs" style={{ color: 'var(--color-text)' }}>
              <Cpu size={13} style={{ color: 'var(--color-text-tertiary)' }} />
              CPU
            </span>
            <span className="hud-mono text-xs font-semibold" style={{ color: 'var(--color-text)' }}>
              {cpu.percent === null || cpu.percent === undefined ? '—' : `${fmt(cpu.percent)}%`}
            </span>
          </div>
          <Meter percent={cpu.percent} />
          <div className="text-[10px] mt-1 truncate" style={{ color: 'var(--color-text-tertiary)' }}>
            {cpu.brand || 'Unknown CPU'} · {cpu.count ?? '?'} cores
          </div>
        </div>

        <div>
          <div className="flex items-center justify-between mb-1.5">
            <span className="flex items-center gap-1.5 text-xs" style={{ color: 'var(--color-text)' }}>
              <HardDrive size={13} style={{ color: 'var(--color-text-tertiary)' }} />
              Memory
            </span>
            <span className="hud-mono text-xs font-semibold" style={{ color: 'var(--color-text)' }}>
              {memory.percent === null || memory.percent === undefined
                ? '—'
                : `${fmt(memory.percent)}%`}
            </span>
          </div>
          <Meter percent={memory.percent} />
          <div className="text-[10px] mt-1 hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
            {fmt(memory.used_gb, 1)} / {fmt(memory.total_gb, 1)} GB
          </div>
        </div>

        <div
          className="rounded-lg p-3"
          style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border-subtle)' }}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium truncate" style={{ color: 'var(--color-text)' }}>
              {gpu?.name || 'No GPU detected'}
            </span>
            <span
              className="text-[10px] px-1.5 py-0.5 rounded-full shrink-0"
              style={{
                color: gpu?.live ? 'var(--color-success)' : 'var(--color-text-tertiary)',
                background: gpu?.live
                  ? 'color-mix(in srgb, var(--color-success) 12%, transparent)'
                  : 'var(--color-bg)',
              }}
            >
              {gpu?.live ? 'live' : 'unavailable'}
            </span>
          </div>
          {gpu?.live ? (
            <>
              <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 mt-2 text-[11px] hud-mono">
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--color-text-tertiary)' }}>Load</span>
                  <span style={{ color: 'var(--color-text)' }}>{fmt(gpu.utilization_percent)}%</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--color-text-tertiary)' }}>Temp</span>
                  <span style={{ color: 'var(--color-text)' }}>
                    {gpu.temperature_c === null || gpu.temperature_c === undefined
                      ? '—'
                      : `${fmt(gpu.temperature_c)}°C`}
                  </span>
                </div>
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--color-text-tertiary)' }}>VRAM</span>
                  <span style={{ color: 'var(--color-text)' }}>
                    {gpu.memory_used_mb === null || gpu.memory_used_mb === undefined
                      ? '—'
                      : `${fmt(gpu.memory_used_mb)} / ${fmt(gpu.memory_total_mb)} MB`}
                  </span>
                </div>
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--color-text-tertiary)' }}>Power</span>
                  <span style={{ color: 'var(--color-text)' }}>
                    {gpu.power_w === null || gpu.power_w === undefined ? '—' : `${fmt(gpu.power_w, 1)} W`}
                  </span>
                </div>
              </div>
              {gpu.vram_gb ? (
                <div className="text-[10px] mt-2" style={{ color: 'var(--color-text-tertiary)' }}>
                  {gpu.vendor} · {fmt(gpu.vram_gb, 1)} GB · compute {gpu.compute_capability || '—'}
                </div>
              ) : null}
            </>
          ) : (
            <div className="text-[11px] mt-1.5" style={{ color: 'var(--color-text-tertiary)' }}>
              {gpu?.reason || 'Live GPU telemetry is not available on this machine.'}
            </div>
          )}
        </div>
      </div>

      <SectionError message={system.error} />
    </div>
  );
}

function MicrophoneCard({
  microphone,
  speech,
}: {
  microphone: LiveStatusMicrophone;
  speech: LiveStatus['speech'];
}) {
  const { input, wake, voice } = microphone;
  return (
    <div className="hud-panel p-5">
      <h3 className="hud-label flex items-center gap-2 mb-4">
        <Mic size={12} style={{ color: 'var(--color-accent-purple)' }} />
        Microphone &amp; Voice
      </h3>

      <div className="space-y-3">
        <div>
          <div className="text-[10px] uppercase tracking-wide mb-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
            Input device
          </div>
          <div className="flex items-center gap-2 text-xs" style={{ color: 'var(--color-text)' }}>
            <span
              className="w-1.5 h-1.5 rounded-full shrink-0"
              style={{
                background: input?.resolved ? 'var(--color-success)' : 'var(--color-error)',
              }}
            />
            <span className="truncate">
              {input?.resolved
                ? input.name || 'Default input'
                : input?.error || 'No input device resolved'}
            </span>
          </div>
          {input?.resolved && input.default_samplerate ? (
            <div className="text-[10px] mt-0.5 hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
              {fmt(input.resolved_sample_rate ?? input.default_samplerate)} Hz ·{' '}
              {input.resolved_channels ?? input.max_input_channels} ch
            </div>
          ) : null}
        </div>

        <div className="flex items-center justify-between text-xs">
          <span style={{ color: 'var(--color-text-secondary)' }}>Microphone guard</span>
          <span
            className="text-[11px] px-1.5 py-0.5 rounded-full"
            style={{
              color: microphone.guard_held ? 'var(--color-accent)' : 'var(--color-text-tertiary)',
              background: microphone.guard_held
                ? 'var(--color-accent-subtle)'
                : 'var(--color-bg-secondary)',
            }}
          >
            {microphone.guard_held ? `held · ${microphone.guard_owner || 'unknown'}` : 'free'}
          </span>
        </div>

        <div>
          <div className="flex items-center justify-between text-xs">
            <span style={{ color: 'var(--color-text-secondary)' }}>Wake listener</span>
            <span className="hud-mono text-[11px]" style={{ color: 'var(--color-text)' }}>
              {wake.state || 'unknown'}
            </span>
          </div>
          {wake.reason ? (
            <div className="text-[10px] mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
              {wake.reason}
            </div>
          ) : null}
        </div>

        <div>
          <div className="flex items-center justify-between text-xs mb-1.5">
            <span style={{ color: 'var(--color-text-secondary)' }}>Voice pipeline</span>
            <span
              className="text-[11px]"
              style={{ color: voice.ready ? 'var(--color-success)' : 'var(--color-warning)' }}
            >
              {voice.ready ? 'ready' : 'incomplete'}
            </span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {voice.capabilities.map((cap) => (
              <span
                key={cap.key}
                title={cap.ready ? 'ready' : cap.reason || (cap.missing_packages || []).join(', ')}
                className="flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded-full"
                style={{
                  color: cap.ready ? 'var(--color-success)' : 'var(--color-text-tertiary)',
                  background: cap.ready
                    ? 'color-mix(in srgb, var(--color-success) 12%, transparent)'
                    : 'var(--color-bg-secondary)',
                }}
              >
                {cap.ready ? <Check size={10} /> : <X size={10} />}
                {cap.label}
              </span>
            ))}
            {voice.capabilities.length === 0 ? (
              <span className="text-[10px]" style={{ color: 'var(--color-text-tertiary)' }}>
                no capability data
              </span>
            ) : null}
          </div>
        </div>

        <div
          className="pt-2.5 text-[10px] space-y-1"
          style={{ borderTop: '1px solid var(--color-border-subtle)', color: 'var(--color-text-tertiary)' }}
        >
          <div className="flex justify-between gap-2">
            <span>STT</span>
            <span className="hud-mono truncate" style={{ color: 'var(--color-text-secondary)' }}>
              {speech.stt.backend || '—'} · {speech.stt.model || '—'}
              {speech.stt.language ? ` · ${speech.stt.language}` : ''}
            </span>
          </div>
          <div className="flex justify-between gap-2">
            <span>TTS</span>
            <span className="hud-mono truncate" style={{ color: 'var(--color-text-secondary)' }}>
              {speech.tts.backend || '—'} · {speech.tts.available ? 'available' : 'unavailable'}
              {speech.tts.configured_voice_id ? ` · ${speech.tts.configured_voice_id}` : ''}
            </span>
          </div>
        </div>
      </div>

      <SectionError message={microphone.error} />
    </div>
  );
}

function IntegrationsCard({ integrations }: { integrations: LiveStatus['integrations'] }) {
  const sorted: LiveConnector[] = [...integrations.items].sort((a, b) => {
    if (a.connected !== b.connected) return a.connected ? -1 : 1;
    return a.display_name.localeCompare(b.display_name);
  });
  return (
    <div className="hud-panel p-5">
      <h3 className="hud-label flex items-center justify-between gap-2 mb-4">
        <span className="flex items-center gap-2">
          <Plug size={12} style={{ color: 'var(--color-success)' }} />
          Integrations
        </span>
        <span className="hud-mono text-[11px]" style={{ color: 'var(--color-text-secondary)' }}>
          {integrations.connected}/{integrations.total} connected
        </span>
      </h3>

      {sorted.length === 0 ? (
        <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
          No connectors registered.
        </div>
      ) : (
        <div className="space-y-1 max-h-48 overflow-y-auto pr-1">
          {sorted.map((item) => (
            <div
              key={item.connector_id}
              className="flex items-center justify-between gap-2 text-[11px] py-0.5"
            >
              <span className="flex items-center gap-1.5 min-w-0">
                <span
                  className="w-1.5 h-1.5 rounded-full shrink-0"
                  style={{
                    background: item.connected ? 'var(--color-success)' : 'var(--color-border)',
                  }}
                />
                <span className="truncate" style={{ color: item.connected ? 'var(--color-text)' : 'var(--color-text-tertiary)' }}>
                  {item.display_name || item.connector_id}
                </span>
              </span>
              <span className="hud-mono text-[10px] shrink-0 flex items-center gap-1.5" style={{ color: 'var(--color-text-tertiary)' }}>
                {item.chunks > 0 ? `${item.chunks} chunks` : ''}
                {item.error ? (
                  <AlertTriangle size={11} style={{ color: 'var(--color-warning)' }} />
                ) : null}
              </span>
            </div>
          ))}
        </div>
      )}

      <SectionError message={integrations.error} />
    </div>
  );
}

function JobsCard({ jobs }: { jobs: LiveStatusJobs }) {
  const { scheduler, agents } = jobs;
  return (
    <div className="hud-panel p-5">
      <h3 className="hud-label flex items-center gap-2 mb-4">
        <Clock size={12} style={{ color: 'var(--color-accent-amber)' }} />
        Jobs &amp; Agents
      </h3>

      <div className="space-y-3">
        <div className="flex items-center gap-3 text-[11px]">
          <span
            className="px-2 py-0.5 rounded-full hud-mono"
            style={{
              color: scheduler.active > 0 ? 'var(--color-success)' : 'var(--color-text-tertiary)',
              background: scheduler.active > 0
                ? 'color-mix(in srgb, var(--color-success) 12%, transparent)'
                : 'var(--color-bg-secondary)',
            }}
          >
            {scheduler.active} active
          </span>
          <span className="hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
            {scheduler.total} total · {scheduler.paused} paused · {scheduler.cancelled} cancelled
          </span>
        </div>

        {scheduler.upcoming.length === 0 ? (
          <div className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
            No upcoming scheduled jobs.
          </div>
        ) : (
          <div className="space-y-1.5">
            {scheduler.upcoming.map((job) => (
              <div
                key={job.id}
                className="rounded-lg px-2.5 py-2"
                style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border-subtle)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] truncate" style={{ color: 'var(--color-text)' }}>
                    {job.prompt || job.id}
                  </span>
                  {job.kind ? (
                    <span
                      className="text-[9px] uppercase tracking-wide px-1.5 py-0.5 rounded-full shrink-0"
                      style={{ color: 'var(--color-accent)', background: 'var(--color-accent-subtle)' }}
                    >
                      {job.kind}
                    </span>
                  ) : null}
                </div>
                <div className="flex items-center justify-between gap-2 mt-1 text-[10px] hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
                  <span className="truncate">{job.agent || 'simple'}</span>
                  <span className="shrink-0">{timeAgoOrLocal(job.next_run)}</span>
                </div>
              </div>
            ))}
          </div>
        )}

        <div
          className="pt-2.5 flex items-center justify-between gap-2 text-[11px]"
          style={{ borderTop: '1px solid var(--color-border-subtle)' }}
        >
          <span style={{ color: 'var(--color-text-secondary)' }}>Managed agents</span>
          <span className="hud-mono" style={{ color: 'var(--color-text)' }}>
            {agents.running} running / {agents.total}
          </span>
        </div>
        {agents.names.length > 0 ? (
          <div className="text-[10px] truncate" style={{ color: 'var(--color-text-tertiary)' }}>
            {agents.names.join(', ')}
          </div>
        ) : null}
      </div>

      <SectionError message={scheduler.error} />
      <SectionError message={agents.error} />
    </div>
  );
}

export function LiveStatusView({
  status,
  error,
}: {
  status: LiveStatus | null;
  error?: string | null;
}) {
  if (!status) {
    return (
      <div className="hud-panel p-6 mb-4">
        <h3 className="hud-label flex items-center gap-2 mb-2">
          <Activity size={12} style={{ color: 'var(--color-accent)' }} />
          Live Status
        </h3>
        <div className="text-sm" style={{ color: error ? 'var(--color-warning)' : 'var(--color-text-tertiary)' }}>
          {error ? `Live status unavailable: ${error}` : 'Connecting to local runtime…'}
        </div>
      </div>
    );
  }

  const updated = new Date(status.generated_at * 1000).toLocaleTimeString();

  return (
    <section className="mb-4">
      <div className="flex items-center justify-between mb-2 px-1">
        <span className="hud-label flex items-center gap-2">
          <span
            className="w-1.5 h-1.5 rounded-full"
            style={{ background: error ? 'var(--color-warning)' : 'var(--color-success)' }}
          />
          Live status · every 3s
        </span>
        <span className="text-[10px] hud-mono" style={{ color: 'var(--color-text-tertiary)' }}>
          {error ? `stale · ${error}` : `updated ${updated}`}
        </span>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <SystemCard system={status.system} />
        <MicrophoneCard microphone={status.microphone} speech={status.speech} />
        <IntegrationsCard integrations={status.integrations} />
        <JobsCard jobs={status.jobs} />
      </div>
    </section>
  );
}

export function LiveStatusPanel() {
  const [status, setStatus] = useState<LiveStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async (isCancelled: () => boolean) => {
    try {
      const next = await fetchLiveStatus();
      if (!isCancelled()) {
        setStatus(next);
        setError(null);
      }
    } catch (err) {
      if (!isCancelled()) {
        const message = err instanceof Error ? err.message : String(err);
        setError(message || 'request failed');
      }
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    const isCancelled = () => cancelled;
    void refresh(isCancelled);
    const timer = window.setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      void refresh(isCancelled);
    }, POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [refresh]);

  return <LiveStatusView status={status} error={error} />;
}
