import type { ReactNode } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Inbox,
  Loader2,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
import type { HacklessPhase } from '../../lib/api';

export function Card({
  children,
  className = '',
}: {
  children: ReactNode;
  className?: string;
}) {
  return <section className={'hl-card ' + className}>{children}</section>;
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="hl-page-head">
      <div>
        <div className="hl-eyebrow">{eyebrow}</div>
        <h1 className="hl-page-title">{title}</h1>
        {description && <p className="hl-page-desc">{description}</p>}
      </div>
      {actions && <div className="hl-head-actions">{actions}</div>}
    </header>
  );
}

export function Badge({
  children,
  tone = 'muted',
  dot = false,
}: {
  children: ReactNode;
  tone?: 'muted' | 'cyan' | 'green' | 'red' | 'orange' | 'amber';
  dot?: boolean;
}) {
  return (
    <span className={'hl-badge' + (tone === 'muted' ? '' : ' hl-badge-' + tone)}>
      {dot && <span className="hl-badge-dot" />}
      {children}
    </span>
  );
}

export function statusTone(
  status: string,
): 'muted' | 'cyan' | 'green' | 'red' | 'orange' | 'amber' {
  const value = (status || '').toLowerCase();
  if (value === 'completed' || value === 'complete' || value === 'ok' || value === 'valid')
    return 'green';
  if (value === 'running' || value === 'queued' || value === 'pending') return 'cyan';
  if (value === 'failed' || value === 'error' || value === 'broken') return 'red';
  if (value === 'refused' || value === 'blocked') return 'orange';
  return 'muted';
}

export function SeverityBadge({ severity }: { severity: string }) {
  const value = (severity || '').toLowerCase();
  const cls =
    value === 'critical'
      ? 'hl-sev-critical'
      : value === 'high'
        ? 'hl-sev-high'
        : value === 'medium'
          ? 'hl-sev-medium'
          : 'hl-sev-low';
  return (
    <span className={'hl-badge ' + cls}>
      <span className="hl-sev-dot" />
      {value || 'unknown'}
    </span>
  );
}

const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const;

export function normalizeSeverityCounts(
  counts?: Record<string, number> | null,
): Record<string, number> {
  const out: Record<string, number> = {
    critical: 0,
    high: 0,
    medium: 0,
    low: 0,
  };
  for (const [key, value] of Object.entries(counts || {})) {
    out[String(key).toLowerCase()] = Number(value) || 0;
  }
  return out;
}

export function severityCountsFromFindings(
  findings: Array<{ severity: string }>,
): Record<string, number> {
  const counts: Record<string, number> = {
    critical: 0,
    high: 0,
    medium: 0,
    low: 0,
  };
  for (const finding of findings) {
    const key = String(finding.severity || 'unknown').toLowerCase();
    counts[key] = (counts[key] || 0) + 1;
  }
  return counts;
}

export function SeveritySummary({
  counts,
  compact = false,
}: {
  counts?: Record<string, number> | null;
  compact?: boolean;
}) {
  const normalized = normalizeSeverityCounts(counts);
  const total = SEVERITIES.reduce((sum, key) => sum + normalized[key], 0);
  return (
    <div>
      {!compact && total > 0 && (
        <div className="hl-sev-bar" aria-label="Severity distribution">
          {SEVERITIES.map((key) =>
            normalized[key] > 0 ? (
              <span
                key={key}
                className={'hl-sev-seg-' + key}
                style={{ width: (normalized[key] / total) * 100 + '%' }}
              />
            ) : null,
          )}
        </div>
      )}
      <div className="hl-sev-counts">
        {SEVERITIES.map((key) => (
          <span key={key} className={'hl-sev-count hl-sev-' + key}>
            <span className="hl-sev-dot" />
            <span className="hl-muted">{key}</span>
            <strong>{normalized[key]}</strong>
          </span>
        ))}
      </div>
    </div>
  );
}

export function StatCard({
  label,
  value,
  sub,
  accent = false,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  accent?: boolean;
}) {
  return (
    <div className={'hl-stat' + (accent ? ' accent' : '')}>
      <div className="hl-stat-label">{label}</div>
      <div className="hl-stat-value">{value}</div>
      {sub && <div className="hl-stat-sub">{sub}</div>}
    </div>
  );
}

export function EmptyState({
  title,
  children,
  icon,
  action,
}: {
  title: string;
  children?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="hl-empty">
      <div className="hl-empty-icon">{icon ?? <Inbox size={18} />}</div>
      <strong>{title}</strong>
      {children && <div>{children}</div>}
      {action && <div style={{ marginTop: 4 }}>{action}</div>}
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
  retryLabel = 'Retry',
}: {
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
}) {
  return (
    <div className="hl-error-box" role="alert">
      <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div className="hl-break">{message}</div>
        {onRetry && (
          <button
            type="button"
            className="hl-btn hl-btn-sm hl-btn-danger"
            style={{ marginTop: 8 }}
            onClick={onRetry}
          >
            <RefreshCw size={12} /> {retryLabel}
          </button>
        )}
      </div>
    </div>
  );
}

export function LoadingLine({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="hl-loading" role="status">
      <Loader2 size={14} className="hl-spin" />
      <span>{label}</span>
    </div>
  );
}

export function Notice({
  tone = 'info',
  children,
}: {
  tone?: 'info' | 'warn' | 'ok' | 'error';
  children: ReactNode;
}) {
  if (tone === 'error') return <ErrorBanner message={String(children)} />;
  if (tone === 'warn') return <div className="hl-warn-box">{children}</div>;
  if (tone === 'ok') return <div className="hl-ok-box">{children}</div>;
  return <div className="hl-info-box">{children}</div>;
}

export function formatTs(ts?: number | null): string {
  if (!ts) return '—';
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString();
}

export function formatAgo(ts?: number | null): string {
  if (!ts) return '—';
  const seconds = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (seconds < 5) return 'just now';
  if (seconds < 60) return seconds + 's ago';
  if (seconds < 3600) return Math.floor(seconds / 60) + 'm ago';
  if (seconds < 86400) return Math.floor(seconds / 3600) + 'h ago';
  return Math.floor(seconds / 86400) + 'd ago';
}

export function formatElapsed(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return mins > 0 ? mins + 'm ' + String(secs).padStart(2, '0') + 's' : secs + 's';
}

export function errorMessage(err: unknown): string {
  if (err instanceof Error) return err.message;
  if (typeof err === 'string') return err;
  try {
    return JSON.stringify(err);
  } catch {
    return String(err);
  }
}

const PHASE_ORDER = [
  'DISCOVER',
  'ANALYZE',
  'VALIDATE',
  'PRIORITIZE',
  'REMEDIATE',
  'VERIFY',
  'REPORT',
];

export function PhasePipeline({
  phase,
  history,
  status,
}: {
  phase: string;
  history?: HacklessPhase[];
  status?: string;
}) {
  const seen = new Set((history || []).map((item) => String(item.phase).toUpperCase()));
  const current = String(phase || '').toUpperCase();
  const isDone = ['completed', 'complete', 'succeeded'].includes(
    String(status || '').toLowerCase(),
  );
  const phases =
    history && history.length > 0
      ? history.map((item) => String(item.phase).toUpperCase())
      : current
        ? [current]
        : [];
  const unique = Array.from(new Set(phases));
  const display = unique.length > 0 ? unique : PHASE_ORDER.slice(0, 1);
  return (
    <div className="hl-pipeline">
      {display.map((name, index) => {
        const active = !isDone && index === display.length - 1 && name === current;
        const done = isDone || seen.has(name) && index < display.length - 1;
        return (
          <span key={name + index} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            {index > 0 && <span className="hl-pipe-arrow">→</span>}
            <span
              className={
                'hl-pipe-step' + (active ? ' current' : done ? ' done' : '')
              }
            >
              {name}
            </span>
          </span>
        );
      })}
    </div>
  );
}

export function ScopeMissing({ onOpen }: { onOpen: () => void }) {
  return (
    <EmptyState
      icon={<ShieldAlert size={18} />}
      title="Assessment tanlanmagan"
      action={
        <button type="button" className="hl-btn hl-btn-primary" onClick={onOpen}>
          Operations bo‘limiga o‘tish
        </button>
      }
    >
      Avval scope va owner confirmation bilan assessment ishga tushiring yoki
      mavjud assessmentni tanlang.
    </EmptyState>
  );
}

export function ValidMark({ ok }: { ok: boolean }) {
  return ok ? (
    <span className="hl-badge hl-badge-green">
      <CheckCircle2 size={11} /> valid
    </span>
  ) : (
    <span className="hl-badge hl-badge-red">
      <AlertTriangle size={11} /> invalid
    </span>
  );
}
