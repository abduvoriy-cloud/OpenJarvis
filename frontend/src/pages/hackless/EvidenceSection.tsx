import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  CheckCircle2,
  Copy,
  Download,
  FileCheck2,
  FileText,
  GitCompare,
  History,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import {
  fetchHacklessAssessment,
  fetchHacklessReportJson,
  fetchHacklessReportMarkdown,
  verifyHacklessEvidence,
  type HacklessEvidenceVerify,
  type HacklessFinding,
} from '../../lib/api';
import { useHacklessStore } from '../../lib/hacklessStore';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  LoadingLine,
  PageHeader,
  SeverityBadge,
  SeveritySummary,
  StatCard,
  errorMessage,
  formatTs,
  severityCountsFromFindings,
  statusTone,
} from './ui';

type ReportKind = 'md' | 'json';
type ReportBusy = '' | 'md' | 'json' | 'copy';

interface ComparisonResult {
  currentId: string;
  baselineId: string;
  added: HacklessFinding[];
  removed: HacklessFinding[];
  unchanged: number;
}

const EVIDENCE_PAGE_SIZE = 50;

export function EvidenceSection() {
  const navigate = useNavigate();
  const assessments = useHacklessStore((state) => state.assessments);
  const assessmentsLoading = useHacklessStore((state) => state.assessmentsLoading);
  const selectedAssessmentId = useHacklessStore(
    (state) => state.selectedAssessmentId,
  );
  const assessment = useHacklessStore((state) => state.assessment);
  const assessmentLoading = useHacklessStore((state) => state.assessmentLoading);
  const assessmentError = useHacklessStore((state) => state.assessmentError);
  const selectAssessment = useHacklessStore((state) => state.selectAssessment);
  const refreshSelectedAssessment = useHacklessStore(
    (state) => state.refreshSelectedAssessment,
  );
  const loadAssessments = useHacklessStore((state) => state.loadAssessments);

  const [refreshing, setRefreshing] = useState(false);
  const [selectedFp, setSelectedFp] = useState('');
  const [query, setQuery] = useState('');
  const [severityFilter, setSeverityFilter] = useState('all');

  const [verifyResult, setVerifyResult] = useState<HacklessEvidenceVerify | null>(
    null,
  );
  const [verifyError, setVerifyError] = useState('');
  const [verifying, setVerifying] = useState(false);
  const [evidenceLimit, setEvidenceLimit] = useState(EVIDENCE_PAGE_SIZE);

  const [reportKind, setReportKind] = useState<ReportKind | ''>('');
  const [reportText, setReportText] = useState('');
  const [reportBusy, setReportBusy] = useState<ReportBusy>('');
  const [reportError, setReportError] = useState('');
  const [reportNotice, setReportNotice] = useState('');

  const [baselineId, setBaselineId] = useState('');
  const [comparison, setComparison] = useState<ComparisonResult | null>(null);
  const [compareError, setCompareError] = useState('');
  const [comparing, setComparing] = useState(false);

  useEffect(() => {
    if (assessments.length === 0) void loadAssessments();
    // Load once; workspace also warms the list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (
      selectedAssessmentId &&
      (!assessment || assessment.id !== selectedAssessmentId)
    ) {
      void selectAssessment(selectedAssessmentId);
    }
  }, [selectedAssessmentId, assessment, selectAssessment]);

  useEffect(() => {
    setSelectedFp('');
    setQuery('');
    setSeverityFilter('all');
    setVerifyResult(null);
    setVerifyError('');
    setEvidenceLimit(EVIDENCE_PAGE_SIZE);
    setReportKind('');
    setReportText('');
    setReportError('');
    setReportNotice('');
    setBaselineId('');
    setComparison(null);
    setCompareError('');
  }, [selectedAssessmentId]);

  const current = assessment && assessment.id === selectedAssessmentId ? assessment : null;
  const findings = current?.findings || [];
  const evidence = current?.evidence || [];

  const severityCounts = useMemo(
    () => severityCountsFromFindings(findings),
    [findings],
  );

  const visibleFindings = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return findings.filter((finding) => {
      if (severityFilter !== 'all' && finding.severity !== severityFilter) {
        return false;
      }
      if (!needle) return true;
      return (
        finding.title.toLowerCase().includes(needle) ||
        finding.engine.toLowerCase().includes(needle) ||
        finding.target.toLowerCase().includes(needle) ||
        finding.cwe.toLowerCase().includes(needle) ||
        (finding.cve || '').toLowerCase().includes(needle) ||
        finding.fingerprint.toLowerCase().includes(needle) ||
        finding.evidence.toLowerCase().includes(needle)
      );
    });
  }, [findings, query, severityFilter]);

  const selectedFinding =
    findings.find((finding) => finding.fingerprint === selectedFp) || null;
  const visibleEvidence = evidence.slice(0, evidenceLimit);
  const baselineOptions = assessments.filter(
    (item) => item.id !== selectedAssessmentId,
  );

  const refresh = async () => {
    setRefreshing(true);
    try {
      await refreshSelectedAssessment();
      await loadAssessments();
      setVerifyResult(null);
      setVerifyError('');
      setComparison(null);
      setCompareError('');
    } finally {
      setRefreshing(false);
    }
  };

  const handleVerify = async () => {
    if (!selectedAssessmentId) return;
    setVerifying(true);
    setVerifyError('');
    try {
      setVerifyResult(await verifyHacklessEvidence(selectedAssessmentId));
    } catch (err) {
      setVerifyError(errorMessage(err));
    } finally {
      setVerifying(false);
    }
  };

  const reportContent = async (kind: ReportKind): Promise<string> => {
    if (!selectedAssessmentId) throw new Error('Assessment tanlanmagan.');
    if (kind === 'md') return fetchHacklessReportMarkdown(selectedAssessmentId);
    const json = await fetchHacklessReportJson(selectedAssessmentId);
    return JSON.stringify(json, null, 2);
  };

  const handlePreview = async (kind: ReportKind) => {
    setReportBusy(kind);
    setReportError('');
    setReportNotice('');
    try {
      const content = await reportContent(kind);
      setReportKind(kind);
      setReportText(content);
    } catch (err) {
      setReportError(errorMessage(err));
    } finally {
      setReportBusy('');
    }
  };

  const handleDownload = async (kind: ReportKind) => {
    setReportBusy(kind);
    setReportError('');
    setReportNotice('');
    try {
      const content = await reportContent(kind);
      const blob = new Blob([content], {
        type:
          kind === 'md'
            ? 'text/markdown;charset=utf-8'
            : 'application/json;charset=utf-8',
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download =
        (selectedAssessmentId || 'assessment') + (kind === 'md' ? '.md' : '.json');
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      setReportNotice(
        'Report yuklab olindi: ' +
          anchor.download +
          ' (' +
          content.length +
          ' belgi)',
      );
    } catch (err) {
      setReportError(errorMessage(err));
    } finally {
      setReportBusy('');
    }
  };

  const handleCopyJson = async () => {
    setReportBusy('copy');
    setReportError('');
    setReportNotice('');
    try {
      if (!navigator.clipboard) {
        throw new Error('Clipboard API bu muhitda mavjud emas.');
      }
      const content = await reportContent('json');
      await navigator.clipboard.writeText(content);
      setReportNotice('JSON hisobot clipboardga nusxalandi.');
    } catch (err) {
      setReportError(errorMessage(err));
    } finally {
      setReportBusy('');
    }
  };

  const compareAssessments = async () => {
    if (!selectedAssessmentId || !baselineId || baselineId === selectedAssessmentId) {
      return;
    }
    setComparing(true);
    setCompareError('');
    try {
      const [currentAssessment, baselineAssessment] = await Promise.all([
        fetchHacklessAssessment(selectedAssessmentId),
        fetchHacklessAssessment(baselineId),
      ]);
      const currentMap = new Map(
        currentAssessment.findings.map((finding) => [finding.fingerprint, finding]),
      );
      const baselineMap = new Map(
        baselineAssessment.findings.map((finding) => [finding.fingerprint, finding]),
      );
      const added = currentAssessment.findings.filter(
        (finding) => !baselineMap.has(finding.fingerprint),
      );
      const removed = baselineAssessment.findings.filter(
        (finding) => !currentMap.has(finding.fingerprint),
      );
      let unchanged = 0;
      for (const fingerprint of currentMap.keys()) {
        if (baselineMap.has(fingerprint)) unchanged += 1;
      }
      setComparison({
        currentId: currentAssessment.id,
        baselineId: baselineAssessment.id,
        added,
        removed,
        unchanged,
      });
    } catch (err) {
      setCompareError(errorMessage(err));
    } finally {
      setComparing(false);
    }
  };

  return (
    <div className="hl-page">
      <PageHeader
        eyebrow="H · Evidence & Reports"
        title="Evidence & Reports"
        description="Findings, hash-zanjirli evidence trail, chain verifikatsiyasi, Markdown/JSON hisobot eksporti va ikki assessment’ni fingerprint bo‘yicha solishtirish. Barcha ma’lumotlar backend’dan real vaqtda olinadi."
        actions={
          <>
            <select
              className="hl-select"
              style={{ width: 270 }}
              value={selectedAssessmentId || ''}
              onChange={(event) => {
                if (event.target.value) void selectAssessment(event.target.value);
              }}
              disabled={assessmentsLoading || assessments.length === 0}
              aria-label="Select assessment for evidence"
            >
              <option value="">
                {assessments.length === 0
                  ? assessmentsLoading
                    ? 'Loading assessments…'
                    : 'No assessments'
                  : 'Select assessment…'}
              </option>
              {assessments.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.id} · {item.status} · {item.findings} findings
                </option>
              ))}
            </select>
            <button
              type="button"
              className="hl-btn hl-btn-outline-cyan hl-btn-sm"
              onClick={() => void refresh()}
              disabled={!selectedAssessmentId || refreshing}
            >
              <RefreshCw size={13} className={refreshing ? 'hl-spin' : undefined} />
              {refreshing ? 'Refreshing…' : 'Refresh'}
            </button>
          </>
        }
      />

      {assessmentError && (
        <ErrorBanner
          message={assessmentError}
          onRetry={() => void refresh()}
          retryLabel="Retry assessment"
        />
      )}

      {assessmentLoading && !current && (
        <Card>
          <LoadingLine label="Loading assessment evidence…" />
        </Card>
      )}

      {!selectedAssessmentId ? (
        <Card>
          <EmptyState
            icon={<FileCheck2 size={18} />}
            title="Evidence ko‘rish uchun assessment tanlang"
            action={
              <div className="hl-row">
                <button
                  type="button"
                  className="hl-btn hl-btn-primary hl-btn-sm"
                  onClick={() => navigate('/hackless/operations')}
                >
                  New assessment
                </button>
              </div>
            }
          >
            Yuqoridagi ro‘yxatdan mavjud assessment’ni tanlang yoki Operations
            bo‘limida yangi lab assessment ishga tushiring. Hisobot,
            evidence chain va comparison faqat haqiqiy assessment ma’lumotlari
            bilan ishlaydi.
          </EmptyState>
        </Card>
      ) : current ? (
        <>
          <div className="hl-stat-grid">
            <div className="hl-stat">
              <div className="hl-stat-label">Assessment</div>
              <div className="hl-stat-value" style={{ fontSize: 17 }}>
                <span className="hl-code">{current.id}</span>
              </div>
              <div className="hl-stat-sub hl-break">
                {current.target || '(workspace)'}
              </div>
            </div>
            <div className="hl-stat">
              <div className="hl-stat-label">Status</div>
              <div className="hl-stat-value" style={{ fontSize: 17 }}>
                <Badge tone={statusTone(current.status)} dot>
                  {current.status || 'unknown'}
                </Badge>
              </div>
              <div className="hl-stat-sub hl-break">
                phase {current.phase || '—'} · created {formatTs(current.created_at)}
              </div>
            </div>
            <div className="hl-stat">
              <div className="hl-stat-label">Findings</div>
              <div className="hl-stat-value">{findings.length}</div>
              <div className="hl-stat-sub">
                {new Set(findings.map((finding) => finding.engine)).size} engines ·
                severity distribution below
              </div>
            </div>
            <div className="hl-stat">
              <div className="hl-stat-label">Evidence records</div>
              <div className="hl-stat-value">{evidence.length}</div>
              <div className="hl-stat-sub hl-break">
                head <span className="hl-code">{current.evidence_head || '—'}</span>
              </div>
            </div>
          </div>

          {current.error && (
            <div className="hl-warn-box">
              <strong className="hl-strong">Assessment error:</strong>{' '}
              <span className="hl-break">{current.error}</span>
            </div>
          )}

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <FileText size={15} className="hl-icon-cyan" /> Findings
                ({visibleFindings.length}/{findings.length})
              </h2>
              <div className="hl-card-actions">
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    padding: '4px 10px',
                    borderRadius: 8,
                    border: '1px solid var(--hl-border)',
                    background: 'var(--hl-bg-2)',
                  }}
                >
                  <Search size={13} className="hl-dim" />
                  <input
                    className="hl-input"
                    style={{
                      border: 'none',
                      background: 'transparent',
                      padding: 0,
                      width: 170,
                    }}
                    placeholder="Search findings…"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    aria-label="Search findings"
                  />
                </div>
                <select
                  className="hl-select"
                  style={{ width: 140 }}
                  value={severityFilter}
                  onChange={(event) => setSeverityFilter(event.target.value)}
                  aria-label="Filter by severity"
                >
                  <option value="all">All severities</option>
                  <option value="critical">Critical</option>
                  <option value="high">High</option>
                  <option value="medium">Medium</option>
                  <option value="low">Low</option>
                </select>
              </div>
            </div>

            <div style={{ marginBottom: 12 }}>
              <SeveritySummary counts={severityCounts} />
            </div>

            {findings.length === 0 ? (
              <EmptyState
                icon={<CheckCircle2 size={18} />}
                title="Bu assessment’da finding yo‘q"
              >
                Clean run yoki findinglar qayd etilmagan. Evidence trail va
                hisobot baribir mavjud bo‘lishi mumkin.
              </EmptyState>
            ) : visibleFindings.length === 0 ? (
              <EmptyState icon={<Search size={18} />} title="Filtrga mos finding yo‘q">
                Qidiruv yoki severity filtrini o‘zgartiring.
              </EmptyState>
            ) : (
              <div className="hl-table-wrap">
                <table className="hl-table">
                  <thead>
                    <tr>
                      <th>Severity</th>
                      <th>Finding</th>
                      <th>Engine</th>
                      <th>Target</th>
                      <th>Kind</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleFindings.map((finding) => {
                      const selected = selectedFinding?.fingerprint === finding.fingerprint;
                      return (
                        <tr
                          key={finding.fingerprint}
                          style={
                            selected
                              ? { background: 'rgba(34, 211, 238, 0.06)' }
                              : undefined
                          }
                        >
                          <td>
                            <SeverityBadge severity={finding.severity} />
                          </td>
                          <td className="hl-break">
                            <div className="hl-strong hl-small">{finding.title}</div>
                            <div className="hl-xs hl-dim">
                              {finding.cve || finding.cwe || 'no CVE/CWE'} ·{' '}
                              <span className="hl-code">{finding.fingerprint}</span>
                            </div>
                          </td>
                          <td>{finding.engine}</td>
                          <td className="hl-break">{finding.target || '—'}</td>
                          <td>{finding.remediation_kind || 'manual'}</td>
                          <td>
                            <button
                              type="button"
                              className={
                                'hl-btn hl-btn-sm ' +
                                (selected ? 'hl-btn-outline-cyan' : 'hl-btn-ghost')
                              }
                              onClick={() => setSelectedFp(finding.fingerprint)}
                            >
                              {selected ? 'Selected' : 'Details'}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {selectedFinding && (
            <Card>
              <div className="hl-card-head">
                <h2 className="hl-card-title">
                  <ShieldCheck size={15} className="hl-icon-cyan" /> Finding
                  detail
                </h2>
                <div className="hl-row" style={{ gap: 6 }}>
                  <SeverityBadge severity={selectedFinding.severity} />
                  <Badge tone="muted">
                    {selectedFinding.remediation_kind || 'manual'}
                  </Badge>
                </div>
              </div>

              <div className="hl-strong" style={{ fontSize: 15, marginBottom: 10 }}>
                {selectedFinding.title}
              </div>
              <dl className="hl-kv">
                <dt>Fingerprint</dt>
                <dd>
                  <span className="hl-code">{selectedFinding.fingerprint}</span>
                </dd>
                <dt>Engine</dt>
                <dd>{selectedFinding.engine}</dd>
                <dt>Target</dt>
                <dd>{selectedFinding.target || '—'}</dd>
                <dt>CWE / CVE</dt>
                <dd>
                  {selectedFinding.cwe || '—'} / {selectedFinding.cve || '—'}
                </dd>
                <dt>Evidence</dt>
                <dd>{selectedFinding.evidence || '—'}</dd>
                <dt>Remediation</dt>
                <dd>{selectedFinding.remediation || 'Manual review required.'}</dd>
              </dl>
              {selectedFinding.remediation_payload &&
                Object.keys(selectedFinding.remediation_payload).length > 0 && (
                  <details style={{ marginTop: 12 }}>
                    <summary className="hl-small hl-muted" style={{ cursor: 'pointer' }}>
                      Remediation payload (JSON)
                    </summary>
                    <pre className="hl-pre hl-max-h" style={{ marginTop: 8 }}>
                      {JSON.stringify(selectedFinding.remediation_payload, null, 2)}
                    </pre>
                  </details>
                )}
              <div className="hl-row" style={{ marginTop: 12 }}>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm hl-btn-outline-cyan"
                  onClick={() => navigate('/hackless/remediation')}
                >
                  Remediation Center’da ochish
                </button>
              </div>
            </Card>
          )}

          <div className="hl-grid hl-grid-2">
            <Card>
              <div className="hl-card-head">
                <h2 className="hl-card-title">
                  <History size={15} className="hl-icon-cyan" /> Evidence trail
                  ({evidence.length})
                </h2>
                <div className="hl-card-actions">
                  <button
                    type="button"
                    className="hl-btn hl-btn-sm hl-btn-outline-cyan"
                    onClick={() => void handleVerify()}
                    disabled={verifying || evidence.length === 0}
                    title="Evidence hash zanjirini backend’da qayta hisoblab tekshirish"
                  >
                    {verifying ? (
                      <RefreshCw size={12} className="hl-spin" />
                    ) : (
                      <ShieldCheck size={12} />
                    )}
                    {verifying ? 'Verifying…' : 'Verify chain'}
                  </button>
                </div>
              </div>

              {verifyError && <ErrorBanner message={verifyError} />}
              {verifyResult && (
                <div
                  className={verifyResult.valid ? 'hl-ok-box' : 'hl-warn-box'}
                  style={{ marginBottom: 10 }}
                >
                  <div className="hl-row-between">
                    <span className="hl-strong hl-small">
                      Chain verification natijasi
                    </span>
                    <Badge tone={verifyResult.valid ? 'green' : 'red'}>
                      {verifyResult.valid ? 'valid' : 'invalid'}
                    </Badge>
                  </div>
                  <div className="hl-xs hl-break" style={{ marginTop: 5 }}>
                    count: {verifyResult.count ?? evidence.length}
                    {verifyResult.broken_at != null && (
                      <> · broken_at: {verifyResult.broken_at}</>
                    )}
                    {verifyResult.head && (
                      <>
                        {' '}
                        · head: <span className="hl-code">{verifyResult.head}</span>
                      </>
                    )}
                  </div>
                </div>
              )}
              {current.validation?.evidence_chain_valid !== undefined && (
                <div className="hl-small hl-muted" style={{ marginBottom: 10 }}>
                  Cycle validation:{' '}
                  <Badge
                    tone={
                      current.validation.evidence_chain_valid ? 'green' : 'red'
                    }
                  >
                    evidence chain{' '}
                    {current.validation.evidence_chain_valid ? 'valid' : 'invalid'}
                  </Badge>
                </div>
              )}

              {evidence.length === 0 ? (
                <EmptyState icon={<History size={18} />} title="Evidence trail bo‘sh">
                  Bu assessment uchun hali evidence yozuvi yo‘q.
                </EmptyState>
              ) : (
                <>
                  <div
                    className="hl-list hl-max-h"
                    style={{ maxHeight: 480, overflowY: 'auto' }}
                  >
                    {visibleEvidence.map((item) => (
                      <div key={item.seq} className="hl-evidence-row">
                        <div className="hl-row-between">
                          <div className="hl-row" style={{ gap: 6 }}>
                            <span className="hl-code">#{item.seq}</span>
                            <Badge tone="cyan">{item.action}</Badge>
                            <span className="hl-xs hl-dim">{item.engine}</span>
                          </div>
                          <span className="hl-xs hl-dim">{formatTs(item.ts)}</span>
                        </div>
                        <div className="hl-small hl-break" style={{ marginTop: 4 }}>
                          {item.detail || '—'}
                        </div>
                        <div className="hl-xs hl-muted hl-break" style={{ marginTop: 3 }}>
                          target: {item.target || '—'}
                          {item.finding_fp ? (
                            <>
                              {' '}
                              · fp: <span className="hl-code">{item.finding_fp}</span>
                            </>
                          ) : null}
                        </div>
                        {(item.prev_hash || item.record_hash) && (
                          <div className="hl-xs hl-dim hl-break" style={{ marginTop: 3 }}>
                            {item.prev_hash && (
                              <>
                                prev: <span className="hl-code">{item.prev_hash}</span>
                                {' · '}
                              </>
                            )}
                            record:{' '}
                            <span className="hl-code">{item.record_hash || '—'}</span>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                  {evidence.length > visibleEvidence.length && (
                    <div className="hl-row" style={{ marginTop: 10 }}>
                      <button
                        type="button"
                        className="hl-btn hl-btn-sm"
                        onClick={() =>
                          setEvidenceLimit((limit) => limit + EVIDENCE_PAGE_SIZE)
                        }
                      >
                        Show more ({visibleEvidence.length}/{evidence.length})
                      </button>
                    </div>
                  )}
                  {evidence.length <= visibleEvidence.length && evidence.length > 30 && (
                    <div className="hl-xs hl-dim" style={{ marginTop: 8 }}>
                      Barcha {evidence.length} evidence yozuvi ko‘rsatilgan.
                    </div>
                  )}
                </>
              )}
            </Card>

            <Card>
              <div className="hl-card-head">
                <h2 className="hl-card-title">
                  <Download size={15} className="hl-icon-cyan" /> Reports
                </h2>
              </div>
              <div className="hl-small hl-muted" style={{ marginBottom: 10 }}>
                Hisobot backend’da mavjud assessment, findings, remediation
                plan/log, validation va evidence chain asosida generatsiya
                qilinadi. Yuklab olish yoki preview real endpoint javobini
                ishlatadi.
              </div>
              <div className="hl-row">
                <button
                  type="button"
                  className="hl-btn hl-btn-sm hl-btn-primary"
                  onClick={() => void handlePreview('md')}
                  disabled={!!reportBusy}
                >
                  {reportBusy === 'md' ? (
                    <RefreshCw size={12} className="hl-spin" />
                  ) : (
                    <FileText size={12} />
                  )}
                  Preview Markdown
                </button>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm"
                  onClick={() => void handlePreview('json')}
                  disabled={!!reportBusy}
                >
                  {reportBusy === 'json' ? (
                    <RefreshCw size={12} className="hl-spin" />
                  ) : (
                    <FileText size={12} />
                  )}
                  Preview JSON
                </button>
              </div>
              <div className="hl-row" style={{ marginTop: 8 }}>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm hl-btn-outline-cyan"
                  onClick={() => void handleDownload('md')}
                  disabled={!!reportBusy}
                >
                  <Download size={12} /> Download .md
                </button>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm hl-btn-outline-cyan"
                  onClick={() => void handleDownload('json')}
                  disabled={!!reportBusy}
                >
                  <Download size={12} /> Download .json
                </button>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm"
                  onClick={() => void handleCopyJson()}
                  disabled={!!reportBusy}
                >
                  {reportBusy === 'copy' ? (
                    <RefreshCw size={12} className="hl-spin" />
                  ) : (
                    <Copy size={12} />
                  )}
                  Copy JSON
                </button>
              </div>

              {reportError && (
                <div style={{ marginTop: 10 }}>
                  <ErrorBanner message={reportError} />
                </div>
              )}
              {reportNotice && (
                <div className="hl-ok-box" style={{ marginTop: 10 }}>
                  <CheckCircle2 size={13} style={{ verticalAlign: -2, marginRight: 5 }} />
                  {reportNotice}
                </div>
              )}

              {reportKind && reportText ? (
                <div style={{ marginTop: 12 }}>
                  <div className="hl-row-between" style={{ marginBottom: 6 }}>
                    <span className="hl-small hl-strong">
                      Preview · {reportKind === 'md' ? 'Markdown' : 'JSON'}
                    </span>
                    <button
                      type="button"
                      className="hl-preset"
                      onClick={() => {
                        setReportKind('');
                        setReportText('');
                      }}
                    >
                      Close preview
                    </button>
                  </div>
                  <pre className="hl-pre hl-max-h" style={{ maxHeight: 360 }}>
                    {reportText}
                  </pre>
                </div>
              ) : (
                <div className="hl-info-box" style={{ marginTop: 12 }}>
                  Preview hali ochilmagan. Markdown yoki JSON tanlang.
                </div>
              )}
            </Card>
          </div>

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <GitCompare size={15} className="hl-icon-cyan" /> Assessment
                comparison
              </h2>
              <div className="hl-card-actions">
                <select
                  className="hl-select"
                  style={{ width: 250 }}
                  value={baselineId}
                  onChange={(event) => {
                    setBaselineId(event.target.value);
                    setComparison(null);
                    setCompareError('');
                  }}
                  disabled={baselineOptions.length === 0}
                  aria-label="Select baseline assessment"
                >
                  <option value="">
                    {baselineOptions.length === 0
                      ? 'Boshqa assessment yo‘q'
                      : 'Baseline assessment tanlang…'}
                  </option>
                  {baselineOptions.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.id} · {item.target || 'workspace'} · {item.findings} findings
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm hl-btn-outline-cyan"
                  onClick={() => void compareAssessments()}
                  disabled={
                    comparing ||
                    !baselineId ||
                    baselineId === selectedAssessmentId
                  }
                >
                  {comparing ? (
                    <RefreshCw size={12} className="hl-spin" />
                  ) : (
                    <GitCompare size={12} />
                  )}
                  {comparing ? 'Comparing…' : 'Compare by fingerprint'}
                </button>
              </div>
            </div>

            <div className="hl-small hl-muted" style={{ marginBottom: 10 }}>
              Joriy assessment (<span className="hl-code">{current.id}</span>) baseline
              bilan finding fingerprint’lari bo‘yicha solishtiriladi. Bu to‘liq
              konfiguratsiya diff’i emas: faqat qo‘shilgan, olib tashlangan va
              o‘zgarmagan findinglar sanaladi.
            </div>

            {baselineOptions.length === 0 && (
              <EmptyState icon={<GitCompare size={18} />} title="Solishtirish uchun boshqa assessment yo‘q">
                Kamida ikkita saqlangan assessment bo‘lsa, baseline tanlab
                solishtirish mumkin.
              </EmptyState>
            )}

            {compareError && <ErrorBanner message={compareError} />}

            {comparison && (
              <>
                <div className="hl-sev-counts" style={{ marginBottom: 12 }}>
                  <span className="hl-sev-count">
                    <Badge tone="red">added {comparison.added.length}</Badge>
                  </span>
                  <span className="hl-sev-count">
                    <Badge tone="amber">removed {comparison.removed.length}</Badge>
                  </span>
                  <span className="hl-sev-count">
                    <Badge tone="muted">unchanged {comparison.unchanged}</Badge>
                  </span>
                </div>
                <div className="hl-xs hl-dim" style={{ marginBottom: 10 }}>
                  Current <span className="hl-code">{comparison.currentId}</span> vs
                  baseline <span className="hl-code">{comparison.baselineId}</span>
                </div>
                <div className="hl-grid hl-grid-2">
                  <div>
                    <div className="hl-small hl-strong" style={{ marginBottom: 6 }}>
                      Added in current ({comparison.added.length})
                    </div>
                    {comparison.added.length === 0 ? (
                      <div className="hl-xs hl-dim">
                        Baseline’ga nisbatan yangi finding yo‘q.
                      </div>
                    ) : (
                      <div className="hl-list hl-max-h" style={{ maxHeight: 280, overflowY: 'auto' }}>
                        {comparison.added.map((finding) => (
                          <div key={finding.fingerprint} className="hl-list-item">
                            <div className="hl-row" style={{ gap: 6 }}>
                              <SeverityBadge severity={finding.severity} />
                              <span className="hl-small hl-strong hl-break">
                                {finding.title}
                              </span>
                            </div>
                            <div className="hl-xs hl-dim hl-break" style={{ marginTop: 4 }}>
                              {finding.engine} · <span className="hl-code">{finding.fingerprint}</span>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                  <div>
                    <div className="hl-small hl-strong" style={{ marginBottom: 6 }}>
                      Removed since baseline ({comparison.removed.length})
                    </div>
                    {comparison.removed.length === 0 ? (
                      <div className="hl-xs hl-dim">
                        Baseline’dagi barcha findinglar current’da ham bor.
                      </div>
                    ) : (
                      <div className="hl-list hl-max-h" style={{ maxHeight: 280, overflowY: 'auto' }}>
                        {comparison.removed.map((finding) => (
                          <div key={finding.fingerprint} className="hl-list-item">
                            <div className="hl-row" style={{ gap: 6 }}>
                              <SeverityBadge severity={finding.severity} />
                              <span className="hl-small hl-strong hl-break">
                                {finding.title}
                              </span>
                            </div>
                            <div className="hl-xs hl-dim hl-break" style={{ marginTop: 4 }}>
                              {finding.engine} · <span className="hl-code">{finding.fingerprint}</span>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </>
            )}

            {!comparison && !compareError && baselineOptions.length > 0 && (
              <div className="hl-info-box">
                Baseline tanlab “Compare by fingerprint” tugmasini bosing.
              </div>
            )}
          </Card>
        </>
      ) : !assessmentLoading ? (
        <Card>
          <EmptyState
            icon={<ShieldAlert size={18} />}
            title="Assessment ma’lumotlari yuklanmadi"
            action={
              <button
                type="button"
                className="hl-btn hl-btn-primary hl-btn-sm"
                onClick={() => void refresh()}
              >
                <RefreshCw size={13} /> Retry
              </button>
            }
          >
            Tanlangan assessment tafsilotlarini backend’dan olishning imkoni
            bo‘lmadi. Qayta urinib ko‘ring yoki boshqa assessment tanlang.
          </EmptyState>
        </Card>
      ) : null}
    </div>
  );
}
