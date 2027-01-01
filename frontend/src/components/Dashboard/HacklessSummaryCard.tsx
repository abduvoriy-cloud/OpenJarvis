import { useEffect } from 'react';
import { useNavigate } from 'react-router';
import {
  AlertTriangle,
  ArrowRight,
  FileCheck2,
  Play,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { useHacklessStore } from '../../lib/hacklessStore';

function statusColor(status: string): string {
  const value = (status || '').toLowerCase();
  if (value === 'completed' || value === 'complete') return '#22c55e';
  if (value === 'running' || value === 'queued' || value === 'pending') return '#22d3ee';
  if (value === 'failed' || value === 'error') return '#ef4444';
  if (value === 'refused' || value === 'blocked') return '#f97316';
  return 'var(--color-text-tertiary)';
}

export function HacklessSummaryCard() {
  const navigate = useNavigate();
  const assessments = useHacklessStore((state) => state.assessments);
  const loading = useHacklessStore((state) => state.assessmentsLoading);
  const error = useHacklessStore((state) => state.assessmentsError);
  const loadAssessments = useHacklessStore((state) => state.loadAssessments);

  useEffect(() => {
    void loadAssessments();
  }, [loadAssessments]);

  const latest = assessments[0];
  const counts = {
    critical: Number(latest?.severity_counts?.critical || 0),
    high: Number(latest?.severity_counts?.high || 0),
    medium: Number(latest?.severity_counts?.medium || 0),
    low: Number(latest?.severity_counts?.low || 0),
  };

  return (
    <section
      className="mb-4 rounded-xl p-4"
      style={{
        background: 'var(--color-bg-secondary)',
        border: '1px solid var(--color-border)',
      }}
    >
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
        <div className="flex items-start gap-3 min-w-0">
          <div
            className="flex items-center justify-center w-10 h-10 rounded-xl shrink-0"
            style={{
              background: 'var(--color-accent-subtle)',
              color: 'var(--color-accent)',
              border: '1px solid var(--color-border)',
            }}
          >
            <ShieldCheck size={19} />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h2
                className="text-base font-semibold"
                style={{ color: 'var(--color-text)' }}
              >
                HACKLESS Lab Security
              </h2>
              <span
                className="text-[10px] px-2 py-0.5 rounded-full"
                style={{
                  background: 'var(--color-accent-subtle)',
                  color: 'var(--color-accent)',
                  border: '1px solid var(--color-border)',
                }}
              >
                Lab-only
              </span>
              <span
                className="text-[10px] px-2 py-0.5 rounded-full"
                style={{
                  background: 'var(--color-bg-tertiary)',
                  color: 'var(--color-text-secondary)',
                  border: '1px solid var(--color-border)',
                }}
              >
                Scope-guarded
              </span>
            </div>
            <p
              className="text-xs mt-1.5 max-w-2xl"
              style={{ color: 'var(--color-text-secondary)' }}
            >
              Real assessments, hash-chained evidence, approval-gated
              remediation, tool inventory, plugins and reports in a dedicated
              A–H workspace. Public targets are refused by the backend.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0 flex-wrap">
          <button
            type="button"
            onClick={() => navigate('/hackless')}
            className="flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-semibold transition-opacity cursor-pointer"
            style={{
              background: 'var(--color-accent)',
              color: 'var(--color-text-inverse)',
            }}
            title="Open the HACKLESS workspace"
          >
            <Play size={13} /> Run HACKLESS <ArrowRight size={13} />
          </button>
          <button
            type="button"
            onClick={() => navigate('/hackless/operations')}
            className="flex items-center gap-2 px-3 py-2 rounded-lg text-xs cursor-pointer"
            style={{
              background: 'var(--color-bg-tertiary)',
              color: 'var(--color-text)',
              border: '1px solid var(--color-border)',
            }}
          >
            New assessment
          </button>
        </div>
      </div>

      <div
        className="mt-4 pt-4"
        style={{ borderTop: '1px solid var(--color-border)' }}
      >
        {loading && !latest ? (
          <div
            className="flex items-center gap-2 text-xs"
            style={{ color: 'var(--color-text-secondary)' }}
          >
            <RefreshCw size={13} className="animate-spin" />
            Loading HACKLESS assessments…
          </div>
        ) : error && !latest ? (
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
            <div
              className="flex items-start gap-2 text-xs"
              style={{ color: 'var(--color-text-secondary)' }}
            >
              <AlertTriangle size={14} style={{ color: '#f97316', flexShrink: 0, marginTop: 1 }} />
              <span className="break-words">
                HACKLESS assessments could not be loaded: {error}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void loadAssessments()}
              className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs cursor-pointer"
              style={{
                background: 'var(--color-bg-tertiary)',
                color: 'var(--color-text)',
                border: '1px solid var(--color-border)',
              }}
            >
              <RefreshCw size={12} /> Retry
            </button>
          </div>
        ) : !latest ? (
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div
              className="text-xs"
              style={{ color: 'var(--color-text-secondary)' }}
            >
              No HACKLESS assessments yet. Launch one from the workspace only
              after defining an explicit localhost/LAN/lab scope and owner
              confirmation.
            </div>
            <button
              type="button"
              onClick={() => navigate('/hackless/operations')}
              className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs cursor-pointer shrink-0"
              style={{
                background: 'var(--color-bg-tertiary)',
                color: 'var(--color-text)',
                border: '1px solid var(--color-border)',
              }}
            >
              <Play size={12} /> Open Operations
            </button>
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
              <div className="flex items-center gap-2 flex-wrap min-w-0">
                <span
                  className="text-[10px] uppercase tracking-wide"
                  style={{ color: 'var(--color-text-tertiary)' }}
                >
                  Latest assessment
                </span>
                <span
                  className="text-xs font-mono px-2 py-0.5 rounded"
                  style={{
                    background: 'var(--color-bg-tertiary)',
                    color: 'var(--color-text)',
                    border: '1px solid var(--color-border)',
                  }}
                >
                  {latest.id}
                </span>
                <span
                  className="inline-flex items-center gap-1.5 text-xs px-2 py-0.5 rounded-full"
                  style={{
                    background: 'var(--color-bg-tertiary)',
                    color: 'var(--color-text-secondary)',
                    border: '1px solid var(--color-border)',
                  }}
                >
                  <span
                    className="w-1.5 h-1.5 rounded-full"
                    style={{ background: statusColor(latest.status) }}
                  />
                  {latest.status || 'unknown'}
                </span>
                <span
                  className="text-xs truncate max-w-[280px]"
                  style={{ color: 'var(--color-text-secondary)' }}
                  title={latest.target || '(workspace)'}
                >
                  {latest.target || '(workspace)'}
                </span>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <span
                  className="text-xs"
                  style={{ color: 'var(--color-text-secondary)' }}
                >
                  {latest.findings} findings · {latest.evidence} evidence
                </span>
                <span
                  className="inline-flex items-center gap-1 text-xs"
                  style={{ color: '#ef4444' }}
                >
                  critical {counts.critical}
                </span>
                <span
                  className="inline-flex items-center gap-1 text-xs"
                  style={{ color: '#f97316' }}
                >
                  high {counts.high}
                </span>
                <span
                  className="inline-flex items-center gap-1 text-xs"
                  style={{ color: '#d97706' }}
                >
                  medium {counts.medium}
                </span>
                <span
                  className="inline-flex items-center gap-1 text-xs"
                  style={{ color: 'var(--color-text-tertiary)' }}
                >
                  low {counts.low}
                </span>
              </div>
            </div>

            {latest.error && (
              <div
                className="text-xs break-words px-3 py-2 rounded-lg"
                style={{
                  background: 'var(--color-accent-amber-subtle)',
                  color: 'var(--color-text-secondary)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <strong style={{ color: 'var(--color-text)' }}>Last error:</strong>{' '}
                {latest.error}
              </div>
            )}

            <div className="flex items-center gap-2 flex-wrap">
              <button
                type="button"
                onClick={() => navigate('/hackless/evidence')}
                className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs cursor-pointer"
                style={{
                  background: 'var(--color-bg-tertiary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <FileCheck2 size={12} /> Evidence &amp; reports
              </button>
              <button
                type="button"
                onClick={() => navigate('/hackless/remediation')}
                className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs cursor-pointer"
                style={{
                  background: 'var(--color-bg-tertiary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                Remediation
              </button>
              <button
                type="button"
                onClick={() => void loadAssessments()}
                disabled={loading}
                className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs cursor-pointer"
                style={{
                  background: 'transparent',
                  color: 'var(--color-text-secondary)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <RefreshCw size={12} className={loading ? 'animate-spin' : undefined} />
                Refresh
              </button>
              {assessments.length > 1 && (
                <span
                  className="text-[11px]"
                  style={{ color: 'var(--color-text-tertiary)' }}
                >
                  {assessments.length} saved assessments
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
