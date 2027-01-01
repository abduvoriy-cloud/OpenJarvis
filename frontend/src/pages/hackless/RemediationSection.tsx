import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  AlertTriangle,
  BadgeCheck,
  CheckCircle2,
  FileCheck2,
  History,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Undo2,
  Wrench,
} from 'lucide-react';
import {
  applyHacklessFinding,
  approveHacklessFinding,
  planHacklessFinding,
  rollbackHacklessFinding,
  verifyHacklessFinding,
  type HacklessFinding,
  type HacklessRemediationPlan,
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
  errorMessage,
  formatTs,
} from './ui';

const AUTO_KINDS = new Set(['header_add', 'secret_redact', 'config_patch']);
const FILE_KINDS = new Set(['secret_redact', 'config_patch']);

interface FindingFlow {
  busy?: string;
  plan?: Record<string, unknown>;
  approvalToken?: string;
  applyResult?: Record<string, unknown>;
  verifyResult?: Record<string, unknown>;
  rollbackResult?: Record<string, unknown>;
  rollbackToken?: string;
  error?: string;
}

type FilterMode = 'all' | 'auto' | 'manual';

export function RemediationSection() {
  const navigate = useNavigate();
  const assessments = useHacklessStore((state) => state.assessments);
  const assessmentsLoading = useHacklessStore((state) => state.assessmentsLoading);
  const selectedAssessmentId = useHacklessStore((state) => state.selectedAssessmentId);
  const assessment = useHacklessStore((state) => state.assessment);
  const assessmentLoading = useHacklessStore((state) => state.assessmentLoading);
  const assessmentError = useHacklessStore((state) => state.assessmentError);
  const selectAssessment = useHacklessStore((state) => state.selectAssessment);
  const refreshSelectedAssessment = useHacklessStore(
    (state) => state.refreshSelectedAssessment,
  );
  const loadAssessments = useHacklessStore((state) => state.loadAssessments);

  const [flows, setFlows] = useState<Record<string, FindingFlow>>({});
  const [filter, setFilter] = useState<FilterMode>('all');
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    if (selectedAssessmentId && (!assessment || assessment.id !== selectedAssessmentId)) {
      void selectAssessment(selectedAssessmentId);
    }
  }, [selectedAssessmentId, assessment, selectAssessment]);

  useEffect(() => {
    if (assessments.length === 0) void loadAssessments();
    // Only on first mount; the workspace also warms this list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const updateFlow = (fingerprint: string, patch: Partial<FindingFlow>) => {
    setFlows((prev) => ({
      ...prev,
      [fingerprint]: { ...(prev[fingerprint] || {}), ...patch },
    }));
  };

  const findings = useMemo(() => {
    const list = assessment?.id === selectedAssessmentId ? assessment.findings : [];
    return list.filter((finding) => {
      const auto = AUTO_KINDS.has(finding.remediation_kind);
      if (filter === 'auto') return auto;
      if (filter === 'manual') return !auto;
      return true;
    });
  }, [assessment, selectedAssessmentId, filter]);

  const allFindings = assessment?.id === selectedAssessmentId ? assessment.findings : [];
  const autoCount = allFindings.filter((finding) =>
    AUTO_KINDS.has(finding.remediation_kind),
  ).length;

  const refresh = async () => {
    setRefreshing(true);
    try {
      await refreshSelectedAssessment();
      await loadAssessments();
    } finally {
      setRefreshing(false);
    }
  };

  const runAction = async (
    finding: HacklessFinding,
    action: 'plan' | 'approve' | 'apply' | 'verify' | 'rollback',
  ) => {
    if (!assessment || assessment.id !== selectedAssessmentId) return;
    const fp = finding.fingerprint;
    const flow = flows[fp] || {};
    updateFlow(fp, { busy: action, error: '' });
    try {
      if (action === 'plan') {
        const result = await planHacklessFinding(assessment.id, fp);
        updateFlow(fp, { plan: result, busy: '' });
      } else if (action === 'approve') {
        const result = await approveHacklessFinding(assessment.id, fp);
        updateFlow(fp, {
          approvalToken: String(result.approval_token || ''),
          busy: '',
        });
      } else if (action === 'apply') {
        if (!flow.approvalToken) throw new Error('Approval token yo‘q: avval Approve qiling.');
        const result = await applyHacklessFinding(
          assessment.id,
          fp,
          flow.approvalToken,
        );
        const rollbackToken =
          typeof result.rollback_token === 'string' && result.rollback_token
            ? result.rollback_token
            : result.backup
              ? 'rollback:' + fp
              : flow.rollbackToken;
        updateFlow(fp, {
          applyResult: result,
          approvalToken: '',
          rollbackToken,
          rollbackResult: undefined,
          busy: '',
        });
      } else if (action === 'verify') {
        const result = await verifyHacklessFinding(assessment.id, fp);
        updateFlow(fp, { verifyResult: result, busy: '' });
      } else if (action === 'rollback') {
        if (!flow.rollbackToken) {
          throw new Error('Rollback token yo‘q: avval backup yaratadigan Apply bajarilsin.');
        }
        const result = await rollbackHacklessFinding(
          assessment.id,
          fp,
          flow.rollbackToken,
        );
        updateFlow(fp, {
          rollbackResult: result,
          rollbackToken: '',
          busy: '',
        });
      }
      await refreshSelectedAssessment();
      await loadAssessments();
    } catch (err) {
      updateFlow(fp, { busy: '', error: errorMessage(err) });
    }
  };

  const plans = Array.isArray(assessment?.remediation_plans)
    ? assessment?.remediation_plans || []
    : [];
  const logs = Array.isArray(assessment?.remediation_log)
    ? assessment?.remediation_log || []
    : [];

  return (
    <div className="hl-page">
      <PageHeader
        eyebrow="E · Remediation Center"
        title="Remediation Center"
        description="Finding’lar uchun real plan → approve → apply → verify → rollback oqimi. Apply faqat approval token bilan ishlaydi; fayl o‘zgartirishlari oldidan .hackless-bak backup yoziladi. Manual kind’lar avtomatik qo‘llanmaydi."
        actions={
          <>
            <select
              className="hl-select"
              style={{ width: 260 }}
              value={selectedAssessmentId || ''}
              onChange={(event) => {
                if (event.target.value) void selectAssessment(event.target.value);
              }}
              disabled={assessmentsLoading || assessments.length === 0}
              aria-label="Select assessment for remediation"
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
              className="hl-btn"
              onClick={() => void refresh()}
              disabled={!selectedAssessmentId || refreshing}
            >
              <RefreshCw size={14} className={refreshing ? 'hl-spin' : undefined} />
              {refreshing ? 'Refreshing…' : 'Refresh assessment'}
            </button>
          </>
        }
      />

      {assessmentError && (
        <ErrorBanner message={assessmentError} onRetry={() => void refresh()} />
      )}
      {assessmentLoading && !assessment && (
        <Card>
          <LoadingLine label="Loading assessment…" />
        </Card>
      )}

      {!selectedAssessmentId ? (
        <Card>
          <EmptyState
            icon={<Wrench size={18} />}
            title="Remediation uchun assessment tanlang"
            action={
              <div className="hl-row">
                <button
                  type="button"
                  className="hl-btn hl-btn-primary hl-btn-sm"
                  onClick={() => navigate('/hackless/evidence')}
                >
                  <FileCheck2 size={13} /> Evidence &amp; Reports
                </button>
                <button
                  type="button"
                  className="hl-btn hl-btn-sm"
                  onClick={() => navigate('/hackless/operations')}
                >
                  New assessment
                </button>
              </div>
            }
          >
            Bu assessment ro‘yxatidan tanlang yoki yangi lab assessment
            ishga tushiring. Remediation finding’ning o‘z assessment’i
            doirasida bajariladi.
          </EmptyState>
        </Card>
      ) : assessment && assessment.id === selectedAssessmentId ? (
        <>
          <div className="hl-stat-grid">
            <div className="hl-stat">
              <div className="hl-stat-label">Assessment</div>
              <div className="hl-stat-value" style={{ fontSize: 17 }}>
                <span className="hl-code">{assessment.id}</span>
              </div>
              <div className="hl-stat-sub hl-break">
                {assessment.target || '(workspace)'}
              </div>
            </div>
            <div className="hl-stat">
              <div className="hl-stat-label">Findings</div>
              <div className="hl-stat-value">{assessment.findings.length}</div>
              <div className="hl-stat-sub">{autoCount} auto-applicable kind</div>
            </div>
            <div className="hl-stat">
              <div className="hl-stat-label">Remediation plans</div>
              <div className="hl-stat-value">{plans.length}</div>
              <div className="hl-stat-sub">{logs.length} audit log entries</div>
            </div>
            <div className="hl-stat">
              <div className="hl-stat-label">Validation</div>
              <div className="hl-stat-value" style={{ fontSize: 17 }}>
                {assessment.validation?.evidence_chain_valid === false
                  ? 'CHAIN BROKEN'
                  : assessment.validation?.summary
                    ? 'Validated'
                    : assessment.status}
              </div>
              <div className="hl-stat-sub hl-break">
                {assessment.validation?.summary || 'No validation summary'}
              </div>
            </div>
          </div>

          <div className="hl-info-box">
            <strong className="hl-strong">Muhim:</strong> Plan faqat tavsiya
            qaytaradi. Approve token beradi. Apply faqat shu token bilan
            ishlaydi; <span className="hl-code">header_add</span> serving
            app’ni o‘zgartirmaydi (qayta probe natijasini halol ko‘rsatadi),{' '}
            <span className="hl-code">secret_redact</span> va{' '}
            <span className="hl-code">config_patch</span> esa{' '}
            <span className="hl-code">.hackless-bak</span> backup yaratadi.
            Rollback faqat backup mavjud bo‘lganda ishlaydi. Manual finding’lar
            avtomatik qo‘llanmaydi.
          </div>

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <Wrench size={15} className="hl-icon-cyan" /> Findings &amp;
                remediation workflow
              </h2>
              <div className="hl-card-actions">
                {(['all', 'auto', 'manual'] as FilterMode[]).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    className={
                      'hl-preset' + (filter === mode ? ' hl-badge-cyan' : '')
                    }
                    onClick={() => setFilter(mode)}
                  >
                    {mode}
                  </button>
                ))}
              </div>
            </div>

            {findings.length === 0 ? (
              <EmptyState
                icon={<CheckCircle2 size={18} />}
                title={
                  allFindings.length === 0
                    ? 'Bu assessment’da finding yo‘q'
                    : 'Filtrga mos finding yo‘q'
                }
              >
                {allFindings.length === 0
                  ? 'Clean run yoki findinglar qayd etilmagan. Evidence bo‘limida to‘liq hisobotni ko‘ring.'
                  : 'Boshqa filtrni tanlang.'}
              </EmptyState>
            ) : (
              <div className="hl-list">
                {findings.map((finding) => {
                  const fp = finding.fingerprint;
                  const flow = flows[fp] || {};
                  const auto = AUTO_KINDS.has(finding.remediation_kind);
                  const busy = !!flow.busy;
                  const canRollback =
                    FILE_KINDS.has(finding.remediation_kind) && !!flow.rollbackToken;
                  const applied =
                    flow.applyResult && flow.applyResult.applied === true;
                  const verified =
                    flow.verifyResult && flow.verifyResult.verified === true;
                  const rolledBack =
                    flow.rollbackResult && flow.rollbackResult.rolled_back === true;
                  return (
                    <div key={fp} className="hl-finding-card">
                      <div className="hl-row-between">
                        <div className="hl-row" style={{ gap: 8 }}>
                          <SeverityBadge severity={finding.severity} />
                          <span className="hl-strong hl-break" style={{ fontSize: 13.5 }}>
                            {finding.title}
                          </span>
                        </div>
                        <div className="hl-row" style={{ gap: 6 }}>
                          <Badge tone={auto ? 'cyan' : 'muted'}>
                            {finding.remediation_kind || 'manual'}
                          </Badge>
                          {!auto && <Badge tone="amber">manual only</Badge>}
                        </div>
                      </div>

                      <div className="hl-xs hl-dim hl-break">
                        engine {finding.engine} · target {finding.target || '—'} · CWE{' '}
                        {finding.cwe || '—'} · fp <span className="hl-code">{fp}</span>
                      </div>

                      {finding.evidence && (
                        <div className="hl-small hl-muted hl-break">
                          <span className="hl-strong">Evidence:</span> {finding.evidence}
                        </div>
                      )}
                      {finding.remediation && (
                        <div className="hl-small hl-muted hl-break">
                          <span className="hl-strong">Tavsiya:</span> {finding.remediation}
                        </div>
                      )}

                      <div className="hl-row" style={{ gap: 6 }}>
                        <Badge tone={flow.plan ? 'green' : 'muted'}>
                          1. plan {flow.plan ? '✓' : ''}
                        </Badge>
                        <Badge tone={flow.approvalToken ? 'green' : 'muted'}>
                          2. approve {flow.approvalToken ? '✓' : ''}
                        </Badge>
                        <Badge tone={applied ? 'green' : 'muted'}>
                          3. apply {applied ? '✓' : ''}
                        </Badge>
                        <Badge tone={verified ? 'green' : 'muted'}>
                          4. verify {verified ? '✓' : ''}
                        </Badge>
                        <Badge tone={rolledBack ? 'amber' : 'muted'}>
                          5. rollback {rolledBack ? '✓' : ''}
                        </Badge>
                      </div>

                      <div className="hl-row">
                        <button
                          type="button"
                          className="hl-btn hl-btn-sm"
                          onClick={() => void runAction(finding, 'plan')}
                          disabled={busy}
                        >
                          {flow.busy === 'plan' ? (
                            <Loader2 size={12} className="hl-spin" />
                          ) : (
                            <Wrench size={12} />
                          )}{' '}
                          Plan
                        </button>
                        <button
                          type="button"
                          className="hl-btn hl-btn-sm"
                          onClick={() => void runAction(finding, 'approve')}
                          disabled={busy || !auto || !!flow.approvalToken}
                          title={
                            !auto
                              ? 'Manual-only finding uchun approve/apply oqimi yo‘q'
                              : flow.approvalToken
                                ? 'Approval token allaqachon olingan'
                                : 'Approval token olish'
                          }
                        >
                          {flow.busy === 'approve' ? (
                            <Loader2 size={12} className="hl-spin" />
                          ) : (
                            <BadgeCheck size={12} />
                          )}{' '}
                          Approve
                        </button>
                        <button
                          type="button"
                          className="hl-btn hl-btn-sm hl-btn-primary"
                          onClick={() => void runAction(finding, 'apply')}
                          disabled={busy || !auto || !flow.approvalToken}
                          title={
                            !auto
                              ? 'Manual kind avtomatik qo‘llanmaydi'
                              : !flow.approvalToken
                                ? 'Avval Approve qilib token oling'
                                : 'Approval token bilan apply qilish'
                          }
                        >
                          {flow.busy === 'apply' ? (
                            <Loader2 size={12} className="hl-spin" />
                          ) : (
                            <Play size={12} />
                          )}{' '}
                          Apply
                        </button>
                        <button
                          type="button"
                          className="hl-btn hl-btn-sm"
                          onClick={() => void runAction(finding, 'verify')}
                          disabled={busy}
                          title="Finding’ni owning engine qayta tekshiruvi va evidence chain orqali verify qilish"
                        >
                          {flow.busy === 'verify' ? (
                            <Loader2 size={12} className="hl-spin" />
                          ) : (
                            <ShieldCheck size={12} />
                          )}{' '}
                          Verify
                        </button>
                        <button
                          type="button"
                          className="hl-btn hl-btn-sm hl-btn-danger"
                          onClick={() => void runAction(finding, 'rollback')}
                          disabled={busy || !canRollback}
                          title={
                            !FILE_KINDS.has(finding.remediation_kind)
                              ? 'Bu kind backup yaratmaydi; rollback mavjud emas'
                              : !flow.rollbackToken
                                ? 'Backup yaratadigan Apply’dan keyin rollback mumkin'
                                : 'Backup’dan faylni tiklash'
                          }
                        >
                          {flow.busy === 'rollback' ? (
                            <Loader2 size={12} className="hl-spin" />
                          ) : (
                            <Undo2 size={12} />
                          )}{' '}
                          Rollback
                        </button>
                      </div>

                      {!auto && (
                        <div className="hl-xs hl-amber">
                          <AlertTriangle size={12} style={{ verticalAlign: -2 }} />{' '}
                          Manual kind: Plan va Verify ishlaydi, lekin Approve/Apply
                          o‘chirilgan — backend manual finding’ni avtomatik
                          qo‘llamaydi.
                        </div>
                      )}

                      {(flow.plan || flow.approvalToken || flow.rollbackToken) && (
                        <div className="hl-info-box">
                          {flow.plan && (
                            <div className="hl-small">
                              <span className="hl-strong">Plan:</span>{' '}
                              {String(
                                flow.plan.plan || 'No plan text returned',
                              )}
                              {flow.plan.requires_backup === true && (
                                <span className="hl-amber"> · backup required</span>
                              )}
                              {flow.plan.requires_approval === true && (
                                <span className="hl-dim"> · approval required</span>
                              )}
                            </div>
                          )}
                          {flow.approvalToken && (
                            <div className="hl-xs" style={{ marginTop: 5 }}>
                              Approval token:{' '}
                              <span className="hl-code">{flow.approvalToken}</span>
                            </div>
                          )}
                          {flow.rollbackToken && (
                            <div className="hl-xs" style={{ marginTop: 5 }}>
                              Rollback token:{' '}
                              <span className="hl-code">{flow.rollbackToken}</span>
                            </div>
                          )}
                        </div>
                      )}

                      {flow.applyResult && (
                        <div
                          className={
                            flow.applyResult.applied === true
                              ? 'hl-ok-box'
                              : 'hl-warn-box'
                          }
                        >
                          <div className="hl-row-between">
                            <span className="hl-strong hl-small">Apply natijasi</span>
                            <Badge
                              tone={
                                flow.applyResult.applied === true ? 'green' : 'amber'
                              }
                            >
                              applied: {String(flow.applyResult.applied)}
                            </Badge>
                          </div>
                          {Boolean(flow.applyResult.backup) && (
                            <div className="hl-xs hl-break" style={{ marginTop: 4 }}>
                              Backup: <span className="hl-code">{String(flow.applyResult.backup)}</span>
                            </div>
                          )}
                          {Boolean(flow.applyResult.note) && (
                            <div className="hl-xs hl-break" style={{ marginTop: 4 }}>
                              {String(flow.applyResult.note)}
                            </div>
                          )}
                          {Boolean(flow.applyResult.reason) && (
                            <div className="hl-xs hl-break" style={{ marginTop: 4 }}>
                              Sabab: {String(flow.applyResult.reason)}
                            </div>
                          )}
                          {flow.applyResult.kind === 'header_add' && (
                            <div className="hl-xs hl-break" style={{ marginTop: 4 }}>
                              present_now: {String(flow.applyResult.present_now)}
                            </div>
                          )}
                        </div>
                      )}

                      {flow.verifyResult && (
                        <div
                          className={
                            flow.verifyResult.verified === true
                              ? 'hl-ok-box'
                              : 'hl-warn-box'
                          }
                        >
                          <div className="hl-row-between">
                            <span className="hl-strong hl-small">Verify natijasi</span>
                            <Badge
                              tone={
                                flow.verifyResult.verified === true ? 'green' : 'amber'
                              }
                            >
                              verified: {String(flow.verifyResult.verified)}
                            </Badge>
                          </div>
                          <div className="hl-xs" style={{ marginTop: 4 }}>
                            persisting: {String(flow.verifyResult.persisting)} · backup_valid:{' '}
                            {String(flow.verifyResult.backup_valid)} · chain:{' '}
                            {String(flow.verifyResult.evidence_chain_valid)}
                          </div>
                          {Boolean(flow.verifyResult.reason) && (
                            <div className="hl-xs hl-break" style={{ marginTop: 4 }}>
                              {String(flow.verifyResult.reason)}
                            </div>
                          )}
                        </div>
                      )}

                      {flow.rollbackResult && (
                        <div className="hl-ok-box">
                          <div className="hl-row-between">
                            <span className="hl-strong hl-small">Rollback natijasi</span>
                            <Badge tone="green">
                              rolled_back: {String(flow.rollbackResult.rolled_back)}
                            </Badge>
                          </div>
                          {Boolean(flow.rollbackResult.backup_used) && (
                            <div className="hl-xs hl-break" style={{ marginTop: 4 }}>
                              Backup ishlatildi:{' '}
                              <span className="hl-code">
                                {String(flow.rollbackResult.backup_used)}
                              </span>
                            </div>
                          )}
                        </div>
                      )}

                      {flow.error && <ErrorBanner message={flow.error} />}
                    </div>
                  );
                })}
              </div>
            )}
          </Card>

          <div className="hl-grid hl-grid-2">
            <Card>
              <div className="hl-card-head">
                <h2 className="hl-card-title">
                  <Wrench size={15} className="hl-icon-cyan" /> Remediation plans
                  ({plans.length})
                </h2>
              </div>
              {plans.length === 0 ? (
                <EmptyState title="Saqlangan plan yo‘q">
                  Cycle REMEDIATE bosqichida plan yozmagan bo‘lishi mumkin yoki
                  hali hech qanday plan saqlanmagan.
                </EmptyState>
              ) : (
                <div className="hl-list">
                  {plans.map((plan, index) => (
                    <div key={index} className="hl-list-item">
                      <div className="hl-row">
                        <span className="hl-code">
                          {String(
                            (plan as HacklessRemediationPlan).fingerprint ||
                              plan.fingerprint ||
                              'plan-' + index,
                          )}
                        </span>
                        {Boolean((plan as HacklessRemediationPlan).kind) && (
                          <Badge tone="muted">
                            {String((plan as HacklessRemediationPlan).kind)}
                          </Badge>
                        )}
                        {(plan as HacklessRemediationPlan).requires_backup === true && (
                          <Badge tone="amber">backup</Badge>
                        )}
                      </div>
                      <div className="hl-small hl-muted hl-break" style={{ marginTop: 5 }}>
                        {String(
                          plan.plan || plan.title || JSON.stringify(plan),
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </Card>

            <Card>
              <div className="hl-card-head">
                <h2 className="hl-card-title">
                  <History size={15} className="hl-icon-cyan" /> Remediation log
                  ({logs.length})
                </h2>
              </div>
              {logs.length === 0 ? (
                <EmptyState title="Audit log bo‘sh">
                  Approve, Apply, Verify yoki Rollback bajarilgach yozuvlar shu
                  yerda paydo bo‘ladi.
                </EmptyState>
              ) : (
                <div className="hl-table-wrap">
                  <table className="hl-table">
                    <thead>
                      <tr>
                        <th>Action</th>
                        <th>Fingerprint</th>
                        <th>Kind</th>
                        <th>Result</th>
                        <th>Time</th>
                      </tr>
                    </thead>
                    <tbody>
                      {logs
                        .slice()
                        .reverse()
                        .map((entry, index) => (
                          <tr key={index}>
                            <td>
                              <Badge tone="cyan">{String(entry.action || '—')}</Badge>
                            </td>
                            <td>
                              <span className="hl-code">
                                {String(entry.fingerprint || '—')}
                              </span>
                            </td>
                            <td>{String(entry.kind || '—')}</td>
                            <td className="hl-break">{String(entry.result || '—')}</td>
                            <td className="hl-xs hl-muted">
                              {typeof entry.at === 'number'
                                ? formatTs(entry.at)
                                : '—'}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          </div>
        </>
      ) : (
        <Card>
          <EmptyState
            icon={<RotateCcw size={18} />}
            title="Assessment ma’lumotlari yuklanmoqda"
          >
            Tanlangan assessment tafsilotlarini olish uchun biroz kuting yoki
            Refresh tugmasini bosing.
          </EmptyState>
        </Card>
      )}
    </div>
  );
}
