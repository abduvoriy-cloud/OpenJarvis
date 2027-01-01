import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileCheck2,
  ListChecks,
  Play,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import {
  fetchHacklessAssessments,
  runHacklessAssessment,
  type HacklessAssessment,
} from '../../lib/api';
import {
  scopeEntriesFromDrafts,
  useHacklessStore,
} from '../../lib/hacklessStore';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  LoadingLine,
  PageHeader,
  SeveritySummary,
  errorMessage,
  formatElapsed,
  formatTs,
  statusTone,
} from './ui';

const SCOPE_KINDS = [
  { value: 'host', label: 'host' },
  { value: 'ip', label: 'ip' },
  { value: 'cidr', label: 'cidr' },
  { value: 'domain', label: 'domain' },
  { value: 'url_prefix', label: 'url_prefix' },
  { value: 'path', label: 'path' },
];

interface RunProgress {
  id: string;
  phase: string;
  status: string;
  findings: number;
  evidence: number;
}

export function OperationsSection() {
  const navigate = useNavigate();
  const target = useHacklessStore((state) => state.target);
  const setTarget = useHacklessStore((state) => state.setTarget);
  const workspaceRoot = useHacklessStore((state) => state.workspaceRoot);
  const setWorkspaceRoot = useHacklessStore((state) => state.setWorkspaceRoot);
  const scopeEntries = useHacklessStore((state) => state.scopeEntries);
  const addScopeEntry = useHacklessStore((state) => state.addScopeEntry);
  const updateScopeEntry = useHacklessStore((state) => state.updateScopeEntry);
  const removeScopeEntry = useHacklessStore((state) => state.removeScopeEntry);
  const ownerConfirmation = useHacklessStore((state) => state.ownerConfirmation);
  const setOwnerConfirmation = useHacklessStore((state) => state.setOwnerConfirmation);

  const engines = useHacklessStore((state) => state.engines);
  const enginesLoading = useHacklessStore((state) => state.enginesLoading);
  const enginesError = useHacklessStore((state) => state.enginesError);
  const loadEngines = useHacklessStore((state) => state.loadEngines);
  const selectedEngineIds = useHacklessStore((state) => state.selectedEngineIds);
  const setSelectedEngineIds = useHacklessStore((state) => state.setSelectedEngineIds);

  const validation = useHacklessStore((state) => state.validation);
  const validationLoading = useHacklessStore((state) => state.validationLoading);
  const validationError = useHacklessStore((state) => state.validationError);
  const validateScope = useHacklessStore((state) => state.validateScope);

  const assessments = useHacklessStore((state) => state.assessments);
  const assessmentsLoading = useHacklessStore((state) => state.assessmentsLoading);
  const loadAssessments = useHacklessStore((state) => state.loadAssessments);
  const selectedAssessmentId = useHacklessStore((state) => state.selectedAssessmentId);
  const selectAssessment = useHacklessStore((state) => state.selectAssessment);
  const upsertAssessmentSummary = useHacklessStore((state) => state.upsertAssessmentSummary);

  const [acknowledged, setAcknowledged] = useState(false);
  const [running, setRunning] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [progress, setProgress] = useState<RunProgress | null>(null);
  const [runError, setRunError] = useState('');
  const [runResult, setRunResult] = useState<HacklessAssessment | null>(null);

  const elapsedTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    void loadEngines();
    void loadAssessments();
  }, [loadEngines, loadAssessments]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (elapsedTimer.current) clearInterval(elapsedTimer.current);
      if (pollTimer.current) clearInterval(pollTimer.current);
    };
  }, []);

  // Live* validation via the backend: no probes are executed by this endpoint.
  useEffect(() => {
    const timer = setTimeout(() => {
      void validateScope();
    }, 450);
    return () => clearTimeout(timer);
  }, [target, workspaceRoot, ownerConfirmation, scopeEntries, validateScope]);

  const selectedIds = useMemo(
    () => selectedEngineIds ?? engines.map((engine) => engine.id),
    [selectedEngineIds, engines],
  );
  const scopePermissions = useMemo(
    () => new Set(validation?.permissions || []),
    [validation],
  );

  const toggleEngine = (id: string) => {
    const next = selectedIds.includes(id)
      ? selectedIds.filter((value) => value !== id)
      : [...selectedIds, id];
    setSelectedEngineIds(next);
  };

  const stopTimers = () => {
    if (elapsedTimer.current) {
      clearInterval(elapsedTimer.current);
      elapsedTimer.current = null;
    }
    if (pollTimer.current) {
      clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
  };

  const runDisabledReason = running
    ? 'Assessment bajarilmoqda…'
    : !ownerConfirmation.trim()
      ? 'Owner confirmation matni kerak.'
      : !acknowledged
        ? 'Laboratoriya/aktiv egasi ekanligingizni tasdiqlang.'
        : validationLoading && !validation
          ? 'Scope tekshirilmoqda…'
          : !validation
            ? 'Scope hali tekshirilmagan.'
            : !validation.active
              ? 'Scope faol emas: entry va owner confirmation qo‘shing.'
              : !validation.target_ok
                ? validation.target_reason || 'Target scope ichida emas.'
                : selectedIds.length === 0
                  ? 'Kamida bitta engine tanlang.'
                  : '';

  const run = async () => {
    if (runDisabledReason) return;
    setRunError('');
    setRunResult(null);
    setProgress(null);
    setElapsed(0);
    setRunning(true);
    const started = Date.now();

    const knownIds = new Set<string>(
      assessments.map((item) => item.id),
    );
    try {
      const before = await fetchHacklessAssessments();
      for (const item of before) knownIds.add(item.id);
    } catch {
      // The store list is still a valid baseline; polling is best-effort.
    }

    elapsedTimer.current = setInterval(() => {
      if (mountedRef.current) setElapsed((Date.now() - started) / 1000);
    }, 500);

    pollTimer.current = setInterval(() => {
      void fetchHacklessAssessments()
        .then((list) => {
          if (!mountedRef.current) return;
          const fresh = list.find((item) => !knownIds.has(item.id));
          if (fresh) {
            setProgress({
              id: fresh.id,
              phase: fresh.phase,
              status: fresh.status,
              findings: fresh.findings,
              evidence: fresh.evidence,
            });
          }
        })
        .catch(() => {
          // Keep the last real polled value; do not invent progress.
        });
    }, 1200);

    try {
      const body = {
        target: target.trim(),
        workspace_root: workspaceRoot.trim() || '.',
        owner_confirmation: ownerConfirmation.trim(),
        scope_entries: scopeEntriesFromDrafts(scopeEntries),
        engine_ids: selectedIds,
      };
      const result = await runHacklessAssessment(body);
      setRunResult(result);
      upsertAssessmentSummary(result);
      await selectAssessment(result.id);
      await loadAssessments();
    } catch (err) {
      if (mountedRef.current) setRunError(errorMessage(err));
    } finally {
      stopTimers();
      if (mountedRef.current) {
        setElapsed((Date.now() - started) / 1000);
        setRunning(false);
      }
    }
  };

  const openSelected = async (id: string, path: string) => {
    await selectAssessment(id);
    navigate(path);
  };

  return (
    <div className="hl-page">
      <PageHeader
        eyebrow="D · Security Operations"
        title="Security Operations"
        description="Target, workspace root, aniq scope entry’lari va owner confirmation asosida lab assessment ishga tushiring. Scope backend tomonidan tekshiriladi; public targetlar rad etiladi."
        actions={
          <button
            type="button"
            className="hl-btn"
            onClick={() => void validateScope()}
            disabled={validationLoading}
          >
            <ListChecks size={14} /> {validationLoading ? 'Validating…' : 'Validate scope'}
          </button>
        }
      />

      <div className="hl-split">
        <div className="hl-stack">
          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <ShieldCheck size={15} className="hl-icon-cyan" /> Target &amp; workspace
              </h2>
            </div>
            <div className="hl-grid hl-grid-2">
              <div className="hl-field">
                <label className="hl-label" htmlFor="hl-target">
                  Target (URL, host yoki path)
                </label>
                <input
                  id="hl-target"
                  className="hl-input"
                  value={target}
                  onChange={(event) => setTarget(event.target.value)}
                  placeholder="http://127.0.0.1:8000/ yoki bo‘sh (workspace)"
                  disabled={running}
                />
              </div>
              <div className="hl-field">
                <label className="hl-label" htmlFor="hl-workspace-root">
                  Workspace root
                </label>
                <input
                  id="hl-workspace-root"
                  className="hl-input"
                  value={workspaceRoot}
                  onChange={(event) => setWorkspaceRoot(event.target.value)}
                  placeholder="."
                  disabled={running}
                />
              </div>
            </div>
            <p className="hl-xs hl-dim" style={{ marginBottom: 0, marginTop: 8 }}>
              Target bo‘sh bo‘lsa workspace tekshiruvi; URL yoki host bo‘lsa
              scope entry’lari target’ni qamrab olishi shart. Path entry’lari
              workspace fayllariga ruxsat beradi.
            </p>
          </Card>

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <ListChecks size={15} className="hl-icon-cyan" /> Scope entries
                ({scopeEntries.length})
              </h2>
              <div className="hl-card-actions">
                <button
                  type="button"
                  className="hl-btn hl-btn-sm"
                  onClick={() => addScopeEntry('host', '', '')}
                  disabled={running}
                >
                  <Plus size={12} /> Add entry
                </button>
              </div>
            </div>

            <div className="hl-chip-list" style={{ marginBottom: 12 }}>
              <button
                type="button"
                className="hl-preset"
                onClick={() => addScopeEntry('host', '127.0.0.1', '')}
                disabled={running}
              >
                + host 127.0.0.1
              </button>
              <button
                type="button"
                className="hl-preset"
                onClick={() => addScopeEntry('host', 'localhost', '')}
                disabled={running}
              >
                + host localhost
              </button>
              <button
                type="button"
                className="hl-preset"
                onClick={() => addScopeEntry('url_prefix', 'http://127.0.0.1:8000/', '')}
                disabled={running}
              >
                + url_prefix local
              </button>
              <button
                type="button"
                className="hl-preset"
                onClick={() => addScopeEntry('path', '.', '')}
                disabled={running}
              >
                + path .
              </button>
            </div>

            {scopeEntries.length === 0 ? (
              <EmptyState
                icon={<ShieldAlert size={18} />}
                title="Scope entry yo‘q"
              >
                Active probe’lar uchun kamida bitta mos entry qo‘shing. Masalan,
                <span className="hl-code">host</span> ={' '}
                <span className="hl-code">127.0.0.1</span>.{' '}
                <span className="hl-amber">localhost</span> — bu kind emas,
                value: kind{' '}
                <span className="hl-code">host</span>, value{' '}
                <span className="hl-code">localhost</span>.
              </EmptyState>
            ) : (
              <div className="hl-stack" style={{ gap: 8 }}>
                {scopeEntries.map((entry) => (
                  <div key={entry.id} className="hl-scope-row">
                    <select
                      className="hl-select"
                      value={entry.kind}
                      onChange={(event) =>
                        updateScopeEntry(entry.id, { kind: event.target.value })
                      }
                      disabled={running}
                      aria-label="Scope entry kind"
                    >
                      {SCOPE_KINDS.map((kind) => (
                        <option key={kind.value} value={kind.value}>
                          {kind.label}
                        </option>
                      ))}
                    </select>
                    <input
                      className="hl-input"
                      value={entry.value}
                      onChange={(event) =>
                        updateScopeEntry(entry.id, { value: event.target.value })
                      }
                      placeholder={
                        entry.kind === 'path'
                          ? '. yoki absolut path'
                          : entry.kind === 'url_prefix'
                            ? 'http://127.0.0.1:8000/'
                            : '127.0.0.1, localhost, 10.0.0.0/24…'
                      }
                      disabled={running}
                      aria-label="Scope entry value"
                    />
                    <input
                      className="hl-input"
                      value={entry.portsText}
                      onChange={(event) =>
                        updateScopeEntry(entry.id, { portsText: event.target.value })
                      }
                      placeholder="ports: 80,443"
                      disabled={running}
                      aria-label="Scope entry ports"
                    />
                    <button
                      type="button"
                      className="hl-btn hl-btn-danger hl-btn-icon"
                      onClick={() => removeScopeEntry(entry.id)}
                      disabled={running}
                      aria-label="Remove scope entry"
                      title="Remove scope entry"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
              </div>
            )}
            <p className="hl-xs hl-dim" style={{ marginBottom: 0, marginTop: 9 }}>
              Qo‘llanadigan kind’lar: host, ip, cidr, domain, url_prefix, path.
              Portlar ixtiyoriy (vergul yoki bo‘shliq bilan). Scope entry’lari
              brauzerda saqlanadi.
            </p>
          </Card>

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <ShieldCheck size={15} className="hl-icon-cyan" /> Owner confirmation
              </h2>
              <div className="hl-card-actions">
                <Badge tone={validation?.active ? 'green' : 'amber'}>
                  {validation?.active ? 'scope active' : 'scope inactive'}
                </Badge>
              </div>
            </div>
            <div className="hl-field">
              <label className="hl-label" htmlFor="hl-owner-confirmation">
                Owner confirmation (majburiy, saqlanmaydi)
              </label>
              <input
                id="hl-owner-confirmation"
                className="hl-input"
                value={ownerConfirmation}
                onChange={(event) => setOwnerConfirmation(event.target.value)}
                placeholder="Masalan: lab-owner-2026 — o‘z matningizni kiriting"
                autoComplete="off"
                disabled={running}
              />
            </div>
            <label className="hl-check" style={{ marginTop: 10, alignItems: 'flex-start' }}>
              <input
                type="checkbox"
                checked={acknowledged}
                onChange={(event) => setAcknowledged(event.target.checked)}
                disabled={running}
                style={{ marginTop: 2 }}
              />
              <span>
                Men ushbu laboratoriya/aktivning egasi ekanligimni yoki yozma
                ruxsatga ega ekanligimni tasdiqlayman. Faqat localhost/LAN yoki
                ruxsat etilgan scope’da ishlayman.
              </span>
            </label>
            <p className="hl-xs hl-dim" style={{ marginBottom: 0, marginTop: 8 }}>
              Owner confirmation matni localStorage’ga yozilmaydi va sahifa
              yangilanganda tozalanadi. Backend bo‘sh matn yoki faol bo‘lmagan
              scope bilan active probe’larni rad etadi.
            </p>
          </Card>

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <ListChecks size={15} className="hl-icon-cyan" /> Engines
                ({selectedIds.length}/{engines.length})
              </h2>
              <div className="hl-card-actions">
                <button
                  type="button"
                  className="hl-btn hl-btn-sm hl-btn-ghost"
                  onClick={() => setSelectedEngineIds(engines.map((engine) => engine.id))}
                  disabled={running || engines.length === 0}
                >
                  Select all
                </button>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm hl-btn-ghost"
                  onClick={() => setSelectedEngineIds([])}
                  disabled={running || engines.length === 0}
                >
                  Clear
                </button>
              </div>
            </div>
            {enginesError && (
              <ErrorBanner message={enginesError} onRetry={() => void loadEngines(true)} />
            )}
            {enginesLoading && engines.length === 0 ? (
              <LoadingLine label="Loading engines…" />
            ) : engines.length === 0 ? (
              <EmptyState title="Engine’lar mavjud emas">
                Backend engine ro‘yxatini qaytarmadi.
              </EmptyState>
            ) : (
              <div className="hl-grid hl-grid-2" style={{ gap: 8 }}>
                {engines.map((engine) => {
                  const checked = selectedIds.includes(engine.id);
                  const missing = (engine.permissions || []).filter(
                    (permission) => !scopePermissions.has(permission),
                  );
                  return (
                    <label
                      key={engine.id}
                      className={'hl-list-item' + (checked ? ' selected' : '')}
                      style={{ cursor: running ? 'not-allowed' : 'pointer', display: 'flex', gap: 9, alignItems: 'flex-start' }}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleEngine(engine.id)}
                        disabled={running}
                        style={{ marginTop: 3, accentColor: 'var(--hl-cyan)' }}
                      />
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div className="hl-row-between">
                          <span className="hl-strong" style={{ fontSize: 12.5 }}>
                            {engine.title || engine.id}
                          </span>
                          <Badge tone="muted">{engine.kind}</Badge>
                        </div>
                        <div className="hl-xs hl-dim" style={{ marginTop: 3 }}>
                          <span className="hl-code">{engine.id}</span>
                          {engine.tools && engine.tools.length > 0 && (
                            <>
                              {' '}· tools:{' '}
                              {engine.tools
                                .map((tool) => tool.name + (tool.available ? '' : ' (missing)'))
                                .join(', ')}
                            </>
                          )}
                        </div>
                        {checked && (
                          <div style={{ marginTop: 5 }}>
                            {!validation ? (
                              <span className="hl-xs hl-dim">scope unchecked</span>
                            ) : missing.length === 0 ? (
                              <span className="hl-xs hl-green">
                                <CheckCircle2 size={11} style={{ verticalAlign: -1 }} />{' '}
                                scope permission’lari yetarli
                              </span>
                            ) : (
                              <span className="hl-xs hl-amber">
                                <AlertTriangle size={11} style={{ verticalAlign: -1 }} />{' '}
                                scope yetishmaydi: {missing.join(', ')}
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    </label>
                  );
                })}
              </div>
            )}
          </Card>
        </div>

        <div className="hl-stack hl-sticky">
          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <ShieldCheck size={15} className="hl-icon-cyan" /> Scope validation
              </h2>
              {validationLoading && <LoadingLine label="checking…" />}
            </div>
            {validationError && (
              <ErrorBanner message={validationError} onRetry={() => void validateScope()} />
            )}
            {!validation && !validationError ? (
              <div className="hl-info-box">Scope hali tekshirilmagan.</div>
            ) : validation ? (
              <div className="hl-stack" style={{ gap: 9 }}>
                <div className="hl-row">
                  <Badge tone={validation.active ? 'green' : 'amber'} dot>
                    {validation.active ? 'active' : 'inactive'}
                  </Badge>
                  <Badge tone={validation.target_ok ? 'green' : 'red'} dot>
                    {validation.target_ok ? 'target in scope' : 'target refused'}
                  </Badge>
                  {validation.target_kind && (
                    <Badge tone="muted">{validation.target_kind}</Badge>
                  )}
                </div>

                {validation.target_reason && (
                  <div className="hl-error-box">
                    <AlertTriangle size={14} style={{ flexShrink: 0 }} />
                    <span className="hl-break">{validation.target_reason}</span>
                  </div>
                )}
                {validation.entries_error && (
                  <div className="hl-warn-box hl-break">{validation.entries_error}</div>
                )}
                {validation.warnings.length > 0 && (
                  <div className="hl-warn-box">
                    <ul style={{ margin: 0, paddingLeft: 17 }}>
                      {validation.warnings.map((warning) => (
                        <li key={warning} className="hl-break">
                          {warning}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {validation.active && validation.target_ok && (
                  <div className="hl-ok-box">
                    <CheckCircle2 size={13} style={{ verticalAlign: -2 }} /> Target
                    scope ichida. Run tugmasi faqat owner tasdig‘i va engine
                    tanlovi bilan faollashadi.
                  </div>
                )}

                <div>
                  <div className="hl-label" style={{ marginBottom: 5 }}>
                    Effective permissions ({validation.permissions.length})
                  </div>
                  {validation.permissions.length === 0 ? (
                    <span className="hl-xs hl-dim">Hozircha permission yo‘q</span>
                  ) : (
                    <div className="hl-chip-list">
                      {validation.permissions.map((permission) => (
                        <Badge key={permission} tone="cyan">
                          {permission}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>

                {validation.entries.length > 0 && (
                  <div>
                    <div className="hl-label" style={{ marginBottom: 5 }}>
                      Valid entries ({validation.entries.length})
                    </div>
                    <div className="hl-stack" style={{ gap: 4 }}>
                      {validation.entries.map((entry, index) => (
                        <div key={index} className="hl-xs hl-muted hl-break">
                          <span className="hl-code">{entry.kind}</span> ={' '}
                          {entry.value}
                          {entry.ports && entry.ports.length > 0
                            ? ' · ports ' + entry.ports.join(',')
                            : ''}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : null}
          </Card>

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <Play size={15} className="hl-icon-cyan" /> Run assessment
              </h2>
            </div>
            <div className="hl-stack" style={{ gap: 10 }}>
              <button
                type="button"
                className="hl-btn hl-btn-primary hl-full"
                onClick={() => void run()}
                disabled={!!runDisabledReason}
              >
                <Play size={14} /> {running ? 'Running…' : 'Run assessment'}
              </button>
              {runDisabledReason && !running && (
                <div className="hl-xs hl-amber">{runDisabledReason}</div>
              )}

              {running && (
                <div className="hl-info-box">
                  <div className="hl-row-between">
                    <span className="hl-strong">
                      <Clock size={12} style={{ verticalAlign: -2 }} />{' '}
                      {formatElapsed(elapsed)}
                    </span>
                    <Badge tone="cyan" dot>
                      {progress?.status || 'submitted'}
                    </Badge>
                  </div>
                  {progress ? (
                    <div style={{ marginTop: 7 }} className="hl-stack">
                      <div className="hl-xs hl-muted">
                        Assessment: <span className="hl-code">{progress.id}</span>
                      </div>
                      <div className="hl-xs hl-muted">
                        Phase: <span className="hl-strong">{progress.phase}</span> ·{' '}
                        {progress.findings} findings · {progress.evidence} evidence
                      </div>
                      <div className="hl-xs hl-dim">
                        Bu qiymatlar backend’dan real poll qilinmoqda. POST so‘rovi
                        sinxron bajariladi; bekor qilish (cancel) endpointi mavjud
                        emas.
                      </div>
                    </div>
                  ) : (
                    <div className="hl-xs hl-dim" style={{ marginTop: 6 }}>
                      Assessment ro‘yxatdan o‘tishi kutilmoqda (real poll). Cancel
                      endpointi mavjud emas.
                    </div>
                  )}
                </div>
              )}

              {runError && <ErrorBanner message={runError} />}

              {runResult && (
                <div
                  className={
                    runResult.status === 'completed' ? 'hl-ok-box' : 'hl-warn-box'
                  }
                >
                  <div className="hl-row-between">
                    <span className="hl-strong hl-break">
                      <span className="hl-code">{runResult.id}</span>
                    </span>
                    <Badge tone={statusTone(runResult.status)} dot>
                      {runResult.status}
                    </Badge>
                  </div>
                  <div className="hl-xs" style={{ marginTop: 5 }}>
                    {runResult.findings.length} findings · {runResult.evidence.length}{' '}
                    evidence · phase {runResult.phase}
                  </div>
                  {runResult.error && (
                    <div className="hl-xs hl-red hl-break" style={{ marginTop: 5 }}>
                      {runResult.error}
                    </div>
                  )}
                  <div className="hl-row" style={{ marginTop: 8 }}>
                    <button
                      type="button"
                      className="hl-btn hl-btn-sm hl-btn-outline-cyan"
                      onClick={() => navigate('/hackless/evidence')}
                    >
                      <FileCheck2 size={12} /> Evidence
                    </button>
                    <button
                      type="button"
                      className="hl-btn hl-btn-sm"
                      onClick={() => navigate('/hackless/remediation')}
                    >
                      Remediation
                    </button>
                  </div>
                </div>
              )}
              <div className="hl-xs hl-dim">
                Har bir cycle: DISCOVER → ANALYZE → VALIDATE → PRIORITIZE →
                REMEDIATE → VERIFY → REPORT. Backend public targetlarni rad etadi
                va scope_refused evidence yozadi.
              </div>
            </div>
          </Card>
        </div>
      </div>

      <Card>
        <div className="hl-card-head">
          <h2 className="hl-card-title">
            <FileCheck2 size={15} className="hl-icon-cyan" /> Recent assessments
            ({assessments.length})
          </h2>
          <div className="hl-card-actions">
            <button
              type="button"
              className="hl-btn hl-btn-sm"
              onClick={() => void loadAssessments()}
              disabled={assessmentsLoading}
            >
              {assessmentsLoading ? 'Loading…' : 'Refresh'}
            </button>
          </div>
        </div>
        {assessments.length === 0 ? (
          <EmptyState title="Assessment tarixi bo‘sh">
            Birinchi lab assessmentni yuqoridagi forma orqali ishga tushiring.
          </EmptyState>
        ) : (
          <div className="hl-list">
            {assessments.slice(0, 6).map((item) => (
              <div
                key={item.id}
                className={
                  'hl-list-item' + (item.id === selectedAssessmentId ? ' selected' : '')
                }
              >
                <div className="hl-row-between">
                  <div className="hl-row" style={{ gap: 7 }}>
                    <span className="hl-code">{item.id}</span>
                    <Badge tone={statusTone(item.status)} dot>
                      {item.status}
                    </Badge>
                    <span className="hl-xs hl-dim">{item.phase}</span>
                  </div>
                  <div className="hl-row">
                    <button
                      type="button"
                      className="hl-btn hl-btn-sm hl-btn-outline-cyan"
                      onClick={() => void openSelected(item.id, '/hackless/evidence')}
                    >
                      <FileCheck2 size={12} /> Evidence
                    </button>
                    <button
                      type="button"
                      className="hl-btn hl-btn-sm"
                      onClick={() => void openSelected(item.id, '/hackless/remediation')}
                    >
                      Remediation
                    </button>
                  </div>
                </div>
                <div className="hl-small hl-muted hl-break" style={{ marginTop: 5 }}>
                  {item.target || '(workspace)'} · {item.findings} findings ·{' '}
                  {item.evidence} evidence · {formatTs(item.created_at)}
                </div>
                <SeveritySummary counts={item.severity_counts} compact />
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
