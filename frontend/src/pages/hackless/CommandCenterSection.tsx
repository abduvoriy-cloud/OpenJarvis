import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BrainCircuit,
  CheckCircle2,
  Cpu,
  FileCheck2,
  Gauge,
  Plug,
  RefreshCw,
  ShieldCheck,
  Wrench,
} from 'lucide-react';
import {
  fetchHacklessPluginCatalog,
  fetchHacklessTools,
  fetchRuntimeResources,
  fetchRuntimeStatus,
  type HacklessPluginCatalog,
  type HacklessToolsResponse,
  type RuntimeResources,
  type RuntimeStatus,
} from '../../lib/api';
import { useHacklessStore } from '../../lib/hacklessStore';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  LoadingLine,
  PageHeader,
  PhasePipeline,
  SeveritySummary,
  StatCard,
  formatAgo,
  formatTs,
  statusTone,
} from './ui';

function formatMb(value?: number | null): string {
  if (value == null) return '—';
  if (value >= 1024) return (value / 1024).toFixed(1) + ' GB';
  return Math.round(value) + ' MB';
}

export function CommandCenterSection() {
  const navigate = useNavigate();
  const engines = useHacklessStore((state) => state.engines);
  const enginesLoading = useHacklessStore((state) => state.enginesLoading);
  const enginesError = useHacklessStore((state) => state.enginesError);
  const loadEngines = useHacklessStore((state) => state.loadEngines);
  const assessments = useHacklessStore((state) => state.assessments);
  const assessmentsLoading = useHacklessStore((state) => state.assessmentsLoading);
  const assessmentsError = useHacklessStore((state) => state.assessmentsError);
  const loadAssessments = useHacklessStore((state) => state.loadAssessments);
  const selectAssessment = useHacklessStore((state) => state.selectAssessment);
  const selectedAssessmentId = useHacklessStore((state) => state.selectedAssessmentId);

  const [status, setStatus] = useState<RuntimeStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [statusError, setStatusError] = useState('');
  const [resources, setResources] = useState<RuntimeResources | null>(null);
  const [resourcesLoading, setResourcesLoading] = useState(true);
  const [resourcesError, setResourcesError] = useState('');
  const [tools, setTools] = useState<HacklessToolsResponse | null>(null);
  const [toolsLoading, setToolsLoading] = useState(true);
  const [toolsError, setToolsError] = useState('');
  const [plugins, setPlugins] = useState<HacklessPluginCatalog | null>(null);
  const [pluginsError, setPluginsError] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const loadStatus = useCallback(async () => {
    setStatusLoading(true);
    setStatusError('');
    try {
      setStatus(await fetchRuntimeStatus());
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : String(err));
    } finally {
      setStatusLoading(false);
    }
  }, []);

  const loadResources = useCallback(async () => {
    setResourcesLoading(true);
    setResourcesError('');
    try {
      setResources(await fetchRuntimeResources());
    } catch (err) {
      setResourcesError(err instanceof Error ? err.message : String(err));
    } finally {
      setResourcesLoading(false);
    }
  }, []);

  const loadTools = useCallback(async (refresh = false) => {
    setToolsLoading(true);
    setToolsError('');
    try {
      setTools(await fetchHacklessTools(refresh));
    } catch (err) {
      setToolsError(err instanceof Error ? err.message : String(err));
    } finally {
      setToolsLoading(false);
    }
  }, []);

  const loadPlugins = useCallback(async () => {
    setPluginsError('');
    try {
      setPlugins(await fetchHacklessPluginCatalog());
    } catch (err) {
      setPluginsError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void loadStatus();
    void loadResources();
    void loadTools(false);
    void loadPlugins();
  }, [loadStatus, loadResources, loadTools, loadPlugins]);

  const refreshAll = async () => {
    setRefreshing(true);
    await Promise.allSettled([
      loadStatus(),
      loadResources(),
      loadTools(true),
      loadPlugins(),
      loadEngines(true),
      loadAssessments(),
    ]);
    setRefreshing(false);
  };

  const summary = useMemo(() => {
    const findingsTotal = assessments.reduce((sum, item) => sum + (item.findings || 0), 0);
    const evidenceTotal = assessments.reduce((sum, item) => sum + (item.evidence || 0), 0);
    let critical = 0;
    let high = 0;
    for (const item of assessments) {
      critical += item.severity_counts?.critical || 0;
      high += item.severity_counts?.high || 0;
    }
    return { findingsTotal, evidenceTotal, critical, high };
  }, [assessments]);

  const toolCounts = useMemo(() => {
    const list = tools?.tools || [];
    return {
      available: list.filter((tool) => tool.available).length,
      total: list.length,
    };
  }, [tools]);

  const pluginCounts = useMemo(() => {
    const list = plugins?.plugins || [];
    return {
      enabled: list.filter((plugin) => plugin.enabled).length,
      loaded: list.filter((plugin) => plugin.loaded).length,
      total: list.length,
    };
  }, [plugins]);

  const runtimeComponents = status?.components || [];
  const readyComponents = runtimeComponents.filter((component) =>
    ['ready', 'ok', 'running', 'healthy'].includes(String(component.state).toLowerCase()),
  ).length;
  const latest = assessments[0];
  const latestSelected = selectedAssessmentId && latest?.id === selectedAssessmentId;

  const openAssessment = async (id: string) => {
    await selectAssessment(id);
    navigate('/hackless/evidence');
  };

  return (
    <div className="hl-page">
      <PageHeader
        eyebrow="A · Command Center"
        title="HACKLESS Command Center"
        description="Lab-only cybersecurity ish stoli: real runtime holati, resurslar, engine’lar, assessmentlar va scope bo‘yicha umumiy ko‘rinish. Barcha ko‘rsatkichlar backend API’laridan olinadi."
        actions={
          <button
            type="button"
            className="hl-btn"
            onClick={() => void refreshAll()}
            disabled={refreshing}
          >
            <RefreshCw size={14} className={refreshing ? 'hl-spin' : undefined} />
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
        }
      />

      <div className="hl-stat-grid">
        <StatCard
          label="Runtime"
          value={status?.overall || (statusLoading ? '…' : '—')}
          sub={
            statusError
              ? 'Runtime status unavailable'
              : runtimeComponents.length > 0
                ? readyComponents + ' / ' + runtimeComponents.length + ' components ready'
                : statusLoading
                  ? 'Loading /v1/status'
                  : 'No components reported'
          }
          accent={String(status?.overall || '').toUpperCase() === 'READY'}
        />
        <StatCard
          label="Resources"
          value={resources?.pressure || (resourcesLoading ? '…' : '—')}
          sub={
            resourcesError
              ? 'Resource status unavailable'
              : resources
                ? 'RAM free ' +
                  formatMb(resources.memory?.available_mb) +
                  ' / ' +
                  formatMb(resources.memory?.total_mb) +
                  ' · VRAM free ' +
                  formatMb(resources.vram?.free_mb)
                : 'Loading /v1/resources'
          }
        />
        <StatCard
          label="Engines & tools"
          value={engines.length || (enginesLoading ? '…' : '0')}
          sub={
            toolsError
              ? 'Tool inventory unavailable'
              : tools
                ? toolCounts.available + ' / ' + toolCounts.total + ' external tools available'
                : toolsLoading
                  ? 'Probing tool inventory…'
                  : 'No engine data'
          }
        />
        <StatCard
          label="Assessments"
          value={assessments.length || (assessmentsLoading ? '…' : '0')}
          sub={
            assessmentsError
              ? 'Assessment list unavailable'
              : summary.findingsTotal +
                ' findings · ' +
                (summary.critical + summary.high) +
                ' high/critical'
          }
        />
      </div>

      {enginesError && (
        <ErrorBanner message={'Engines: ' + enginesError} onRetry={() => void loadEngines(true)} />
      )}
      {assessmentsError && (
        <ErrorBanner message={'Assessments: ' + assessmentsError} onRetry={() => void loadAssessments()} />
      )}

      <div className="hl-split">
        <Card>
          <div className="hl-card-head">
            <h2 className="hl-card-title">
              <Activity size={15} className="hl-icon-cyan" /> Runtime readiness
            </h2>
            <div className="hl-card-actions">
              {status && <Badge tone={statusTone(status.overall)} dot>{status.overall}</Badge>}
            </div>
          </div>
          {statusLoading && !status ? (
            <LoadingLine label="Fetching runtime status…" />
          ) : statusError ? (
            <ErrorBanner message={statusError} onRetry={() => void loadStatus()} />
          ) : runtimeComponents.length === 0 ? (
            <EmptyState title="No runtime components reported">
              Backend /v1/status hozircha komponent holatlarini qaytarmadi.
            </EmptyState>
          ) : (
            <div className="hl-list">
              {runtimeComponents.map((component) => (
                <div key={component.name} className="hl-row-between" style={{ padding: '6px 0' }}>
                  <div style={{ minWidth: 0 }}>
                    <div className="hl-strong" style={{ fontSize: 12.5 }}>
                      {component.name}
                    </div>
                    <div className="hl-xs hl-muted hl-break">
                      {component.reason || 'No reason reported'}
                      {component.stale ? ' · stale' : ''}
                    </div>
                  </div>
                  <Badge tone={statusTone(component.state)} dot>
                    {component.state}
                  </Badge>
                </div>
              ))}
            </div>
          )}

          <div className="hl-divider" style={{ margin: '12px 0' }} />

          {resourcesLoading && !resources ? (
            <LoadingLine label="Fetching resource state…" />
          ) : resourcesError ? (
            <ErrorBanner message={resourcesError} onRetry={() => void loadResources()} />
          ) : resources ? (
            <div className="hl-grid hl-grid-2" style={{ gap: 10 }}>
              <div className="hl-info-box">
                <div className="hl-label" style={{ marginBottom: 4 }}>Memory</div>
                <div className="hl-strong">
                  {formatMb(resources.memory?.available_mb)} free
                </div>
                <div className="hl-xs hl-muted">
                  {formatMb(resources.memory?.used_mb)} used of{' '}
                  {formatMb(resources.memory?.total_mb)} · pressure {resources.pressure || '—'}
                </div>
              </div>
              <div className="hl-info-box">
                <div className="hl-label" style={{ marginBottom: 4 }}>VRAM / CPU</div>
                <div className="hl-strong">
                  {formatMb(resources.vram?.free_mb)} VRAM free
                </div>
                <div className="hl-xs hl-muted">
                  CPU {resources.cpu?.percent != null ? resources.cpu.percent + '%' : '—'} ·{' '}
                  {resources.cpu?.count ?? '—'} cores · concurrency{' '}
                  {resources.concurrency?.active ?? 0}/
                  {resources.concurrency?.limit ?? '—'}
                </div>
              </div>
            </div>
          ) : null}
        </Card>

        <Card>
          <div className="hl-card-head">
            <h2 className="hl-card-title">
              <FileCheck2 size={15} className="hl-icon-cyan" /> Recent assessments
            </h2>
            <div className="hl-card-actions">
              <button
                type="button"
                className="hl-btn hl-btn-sm hl-btn-ghost"
                onClick={() => navigate('/hackless/evidence')}
              >
                View all <ArrowRight size={12} />
              </button>
            </div>
          </div>
          {assessmentsLoading && assessments.length === 0 ? (
            <LoadingLine label="Loading assessments…" />
          ) : assessments.length === 0 ? (
            <EmptyState
              title="Hozircha assessment yo‘q"
              action={
                <button
                  type="button"
                  className="hl-btn hl-btn-primary hl-btn-sm"
                  onClick={() => navigate('/hackless/operations')}
                >
                  Assessment boshlash
                </button>
              }
            >
              Scope va owner confirmation bilan birinchi lab assessmentni
              ishga tushiring.
            </EmptyState>
          ) : (
            <div className="hl-list">
              {assessments.slice(0, 5).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={
                    'hl-list-item selectable' +
                    (item.id === selectedAssessmentId || (!selectedAssessmentId && latestSelected)
                      ? ' selected'
                      : '')
                  }
                  onClick={() => void openAssessment(item.id)}
                >
                  <div className="hl-row-between">
                    <span className="hl-code">{item.id}</span>
                    <Badge tone={statusTone(item.status)} dot>
                      {item.status}
                    </Badge>
                  </div>
                  <div className="hl-small hl-muted hl-break" style={{ marginTop: 5 }}>
                    {item.target || '(workspace)'}
                  </div>
                  <div className="hl-xs hl-dim" style={{ marginTop: 4 }}>
                    {item.phase} · {item.findings} findings · {item.evidence} evidence ·{' '}
                    {formatAgo(item.created_at)}
                  </div>
                  <SeveritySummary counts={item.severity_counts} compact />
                </button>
              ))}
            </div>
          )}
        </Card>
      </div>

      <div className="hl-grid hl-grid-2">
        <Card>
          <div className="hl-card-head">
            <h2 className="hl-card-title">
              <Gauge size={15} className="hl-icon-cyan" /> Latest assessment pipeline
            </h2>
            {latest && (
              <div className="hl-card-actions">
                <Badge tone={statusTone(latest.status)} dot>
                  {latest.status}
                </Badge>
              </div>
            )}
          </div>
          {!latest ? (
            <EmptyState title="Pipeline ko‘rsatish uchun assessment kerak">
              Assessment ishga tushgach, real phase tarixi shu yerda ko‘rinadi.
            </EmptyState>
          ) : (
            <div className="hl-stack">
              <div className="hl-row">
                <span className="hl-code">{latest.id}</span>
                <span className="hl-small hl-muted hl-break">
                  {latest.target || '(workspace)'}
                </span>
              </div>
              <PhasePipeline
                phase={latest.phase}
                status={latest.status}
              />
              <div className="hl-row" style={{ gap: 14 }}>
                <span className="hl-xs hl-muted">
                  Created: <span className="hl-strong">{formatTs(latest.created_at)}</span>
                </span>
                <span className="hl-xs hl-muted">
                  Updated: <span className="hl-strong">{formatAgo(latest.updated_at)}</span>
                </span>
              </div>
              <SeveritySummary counts={latest.severity_counts} />
              {latest.error && <ErrorBanner message={latest.error} />}
              <div className="hl-row">
                <button
                  type="button"
                  className="hl-btn hl-btn-primary hl-btn-sm"
                  onClick={() => void openAssessment(latest.id)}
                >
                  <FileCheck2 size={13} /> Evidence &amp; report
                </button>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm"
                  onClick={() => navigate('/hackless/remediation')}
                >
                  <Wrench size={13} /> Remediation
                </button>
              </div>
            </div>
          )}
        </Card>

        <Card>
          <div className="hl-card-head">
            <h2 className="hl-card-title">
              <ShieldCheck size={15} className="hl-icon-cyan" /> Capability availability
            </h2>
          </div>
          <div className="hl-stack">
            <div>
              <div className="hl-label" style={{ marginBottom: 6 }}>
                External tools
              </div>
              {toolsLoading && !tools ? (
                <LoadingLine label="Probing tools…" />
              ) : toolsError ? (
                <ErrorBanner message={toolsError} onRetry={() => void loadTools(true)} />
              ) : tools ? (
                <>
                  <div className="hl-small hl-muted">
                    <span className="hl-strong hl-cyan">{toolCounts.available}</span> /{' '}
                    {toolCounts.total} available
                  </div>
                  {tools.unavailable.length > 0 ? (
                    <div className="hl-chip-list" style={{ marginTop: 7 }}>
                      {tools.unavailable.map((name) => (
                        <Badge key={name} tone="amber">
                          {name} unavailable
                        </Badge>
                      ))}
                    </div>
                  ) : (
                    <div className="hl-xs hl-green" style={{ marginTop: 6 }}>
                      <CheckCircle2 size={12} /> All catalogued tools resolved
                    </div>
                  )}
                </>
              ) : null}
            </div>

            <div className="hl-divider" />

            <div>
              <div className="hl-label" style={{ marginBottom: 6 }}>
                <Plug size={11} style={{ verticalAlign: -1 }} /> Plugins
              </div>
              {pluginsError ? (
                <ErrorBanner message={pluginsError} onRetry={() => void loadPlugins()} />
              ) : (
                <div className="hl-small hl-muted">
                  {plugins
                    ? pluginCounts.total +
                      ' discovered · ' +
                      pluginCounts.enabled +
                      ' enabled · ' +
                      pluginCounts.loaded +
                      ' loaded'
                    : 'Loading plugin catalog…'}
                  {plugins?.diagnostics && plugins.diagnostics.length > 0 && (
                    <div className="hl-xs hl-amber" style={{ marginTop: 5 }}>
                      <AlertTriangle size={12} style={{ verticalAlign: -2 }} />{' '}
                      {plugins.diagnostics.length} manifest diagnostic(s)
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="hl-divider" />

            <div className="hl-info-box">
              <strong className="hl-strong">Cheklovlar ochiq ko‘rsatiladi:</strong>{' '}
              Docker daemon yoqilganligi, Tier 3/4 og‘ir vositalar va pluginlar
              mavjudligi real inventar orqali tekshiriladi. Assessmentni bekor
              qilish (cancel) endpointi mavjud emas; AI Brain javoblari modelning
              real javobi bo‘lib, lab kontekstiga cheklangan.
            </div>
          </div>
        </Card>
      </div>

      <Card>
        <div className="hl-card-head">
          <h2 className="hl-card-title">
            <BrainCircuit size={15} className="hl-icon-cyan" /> Quick actions
          </h2>
        </div>
        <div className="hl-row">
          <button
            type="button"
            className="hl-btn hl-btn-primary"
            onClick={() => navigate('/hackless/operations')}
          >
            <Cpu size={14} /> New assessment
          </button>
          <button
            type="button"
            className="hl-btn"
            onClick={() => navigate('/hackless/brain')}
          >
            <BrainCircuit size={14} /> AI Security Brain
          </button>
          <button
            type="button"
            className="hl-btn"
            onClick={() => navigate('/hackless/engines')}
          >
            <Cpu size={14} /> Security engines
          </button>
          <button
            type="button"
            className="hl-btn"
            onClick={() => navigate('/hackless/remediation')}
          >
            <Wrench size={14} /> Remediation center
          </button>
          <button
            type="button"
            className="hl-btn"
            onClick={() => navigate('/hackless/tools')}
          >
            <ShieldCheck size={14} /> Tools center
          </button>
          <button
            type="button"
            className="hl-btn"
            onClick={() => navigate('/hackless/plugins')}
          >
            <Plug size={14} /> Plugin center
          </button>
        </div>
      </Card>
    </div>
  );
}
