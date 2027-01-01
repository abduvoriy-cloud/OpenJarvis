import { useEffect, useState } from 'react';
import {
  ShieldCheck,
  Play,
  CheckCircle2,
  FileSearch,
  Wrench,
  BadgeCheck,
  Undo2,
  History,
  ScrollText,
  Plug,
  Download,
  Link2,
} from 'lucide-react';
import {
  fetchHacklessEngines,
  fetchHacklessAssessments,
  fetchHacklessAssessment,
  fetchHacklessPlugins,
  enableHacklessPlugin,
  disableHacklessPlugin,
  fetchHacklessReportMarkdown,
  verifyHacklessEvidence,
  runHacklessAssessment,
  planHacklessFinding,
  approveHacklessFinding,
  applyHacklessFinding,
  verifyHacklessFinding,
  rollbackHacklessFinding,
  type HacklessAssessment,
  type HacklessAssessmentSummary,
  type HacklessEngine,
  type HacklessFinding,
  type HacklessPlugin,
} from '../lib/api';

const sevColor: Record<string, string> = {
  critical: 'text-red-500',
  high: 'text-orange-500',
  medium: 'text-yellow-500',
  low: 'text-emerald-500',
};

const ENGINE_IDS = [
  'attack',
  'defense',
  'vulnerability',
  'ai_security',
  'web_api',
  'network',
  'malware_forensics',
  'osint',
  'threat_intel',
  'research',
  'remediation',
  'orchestrator',
];

export function HacklessPage() {
  const [engines, setEngines] = useState<HacklessEngine[]>([]);
  const [plugins, setPlugins] = useState<HacklessPlugin[]>([]);
  const [history, setHistory] = useState<HacklessAssessmentSummary[]>([]);
  const [target, setTarget] = useState('http://127.0.0.1:8000/');
  const [owner, setOwner] = useState('lab-owner-confirmed');
  const [selected, setSelected] = useState<string[]>([...ENGINE_IDS]);
  const [assessment, setAssessment] = useState<HacklessAssessment | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState<string>('');
  const [planInfo, setPlanInfo] = useState<Record<string, string>>({});
  const [tokens, setTokens] = useState<Record<string, string>>({});

  const refreshHistory = async () => {
    try {
      setHistory(await fetchHacklessAssessments());
    } catch {
      /* history is best-effort */
    }
  };

  useEffect(() => {
    fetchHacklessEngines().then(setEngines).catch((e) => setError(String(e)));
    fetchHacklessPlugins().then(setPlugins).catch(() => undefined);
    refreshHistory();
  }, []);

  const openAssessment = async (id: string) => {
    setError('');
    try {
      setAssessment(await fetchHacklessAssessment(id));
    } catch (e) {
      setError(String(e));
    }
  };

  const run = async () => {
    setRunning(true);
    setError('');
    try {
      const res = await runHacklessAssessment({
        target,
        owner_confirmation: owner,
        engine_ids: selected,
        scope_entries: [
          { kind: 'host', value: '127.0.0.1' },
          { kind: 'localhost', value: 'localhost' },
          { kind: 'path', value: '.' },
        ],
      });
      setAssessment(res);
      refreshHistory();
    } catch (e) {
      setError(String(e));
    } finally {
      setRunning(false);
    }
  };

  const act = async (
    f: HacklessFinding,
    action: 'plan' | 'approve' | 'apply' | 'verify' | 'rollback',
  ) => {
    if (!assessment) return;
    setBusy(f.fingerprint + action);
    setError('');
    try {
      if (action === 'plan') {
        const p = await planHacklessFinding(assessment.id, f.fingerprint);
        setPlanInfo((prev) => ({
          ...prev,
          [f.fingerprint]:
            String(p.plan ?? '') + (p.requires_backup ? ' [backup required]' : ''),
        }));
      } else if (action === 'approve') {
        const tok = await approveHacklessFinding(assessment.id, f.fingerprint);
        setTokens((prev) => ({ ...prev, [f.fingerprint]: String(tok.approval_token ?? '') }));
        setPlanInfo((prev) => ({ ...prev, [f.fingerprint]: 'Approved. Use Apply next.' }));
      } else if (action === 'apply') {
        const token = tokens[f.fingerprint] || 'approve:' + f.fingerprint;
        const res = await applyHacklessFinding(assessment.id, f.fingerprint, token);
        setPlanInfo((prev) => ({
          ...prev,
          [f.fingerprint]: 'Applied: ' + JSON.stringify(res),
        }));
      } else if (action === 'rollback') {
        const token = tokens[f.fingerprint] || 'rollback:' + f.fingerprint;
        const res = await rollbackHacklessFinding(assessment.id, f.fingerprint, token);
        setPlanInfo((prev) => ({
          ...prev,
          [f.fingerprint]: 'Rolled back: ' + JSON.stringify(res),
        }));
      } else {
        const res = await verifyHacklessFinding(assessment.id, f.fingerprint);
        setPlanInfo((prev) => ({
          ...prev,
          [f.fingerprint]:
            'Verify (verified=' +
            String(res.verified) +
            ', persisting=' +
            String(res.persisting) +
            ', backup=' +
            String(res.backup_valid) +
            ', chain=' +
            String(res.evidence_chain_valid) +
            ')',
        }));
        openAssessment(assessment.id);
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy('');
    }
  };

  const toggleEngine = (id: string) =>
    setSelected((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );

  const togglePlugin = async (p: HacklessPlugin) => {
    setBusy('plugin' + p.id);
    setError('');
    try {
      if (p.enabled) {
        await disableHacklessPlugin(p.id);
      } else {
        await enableHacklessPlugin(p.id);
      }
      setPlugins(await fetchHacklessPlugins());
      setEngines(await fetchHacklessEngines());
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy('');
    }
  };

  const exportReport = async () => {
    if (!assessment) return;
    try {
      const md = await fetchHacklessReportMarkdown(assessment.id);
      const blob = new Blob([md], { type: 'text/markdown' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'hackless-report-' + assessment.id + '.md';
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(String(e));
    }
  };

  const checkChain = async () => {
    if (!assessment) return;
    try {
      const res = await verifyHacklessEvidence(assessment.id);
      setPlanInfo((prev) => ({
        ...prev,
        _chain:
          'Evidence chain valid=' +
          String(res.valid) +
          ' count=' +
          String(res.count) +
          ' head=' +
          String(res.head ?? '').slice(0, 16),
      }));
    } catch (e) {
      setError(String(e));
    }
  };

  const validation = assessment?.validation;

  return (
    <div className="oj-scroll h-full overflow-y-auto p-6 space-y-6">
      <header className="oj-fade-up flex items-center gap-3">
        <ShieldCheck size={28} className="text-emerald-500" />
        <div>
          <h1 className="text-2xl font-semibold">HACKLESS</h1>
          <p className="text-sm opacity-70">
            Hybrid AI Cybersecurity, Knowledge, Learning &amp; Expert Security
            System — lab-only, scope-guarded.
          </p>
        </div>
        <span className="ml-auto text-xs opacity-70">
          Orchestrator: DISCOVER → ANALYZE → VALIDATE → PRIORITIZE → REMEDIATE →
          VERIFY → REPORT
        </span>
      </header>

      <section className="oj-glass rounded-2xl p-5 space-y-3">
        <h2 className="text-lg font-medium">Launch assessment</h2>
        <div className="flex flex-wrap gap-2 items-end">
          <label className="text-sm">
            Target
            <input
              value={target}
              onChange={(e) => setTarget(e.target.value)}
              className="ml-2 rounded border px-2 py-1 bg-transparent"
            />
          </label>
          <label className="text-sm">
            Owner confirmation
            <input
              value={owner}
              onChange={(e) => setOwner(e.target.value)}
              className="ml-2 rounded border px-2 py-1 bg-transparent"
            />
          </label>
          <button
            onClick={run}
            disabled={running}
            className="oj-fade-up flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-white disabled:opacity-50"
          >
            <Play size={16} /> {running ? 'Running…' : 'Run assessment'}
          </button>
        </div>
        <div className="flex flex-wrap gap-2">
          {ENGINE_IDS.map((id) => (
            <button
              key={id}
              onClick={() => toggleEngine(id)}
              className={
                'rounded-full border px-2 py-1 text-xs ' +
                (selected.includes(id) ? 'bg-emerald-600 text-white' : 'opacity-70')
              }
            >
              {id}
            </button>
          ))}
        </div>
        <p className="text-xs opacity-60">
          Active probes need an in-scope loopback/LAN host + owner confirmation.
          Public targets refused. Each engine needs the matching scope permission
          (network/fs read-write/tool exec). Remediation: plan → approve → apply
          (backup) → verify → rollback.
        </p>
      </section>

      {error && (
        <div className="rounded-xl border border-red-500/40 p-3 text-red-500 text-sm">
          {error}
        </div>
      )}

      <section className="oj-glass rounded-2xl p-5">
        <h2 className="text-lg font-medium mb-3">
          Engines ({engines.length}) — tool availability
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {engines.map((e) => (
            <div
              key={e.id}
              className={
                'rounded-xl border p-3 ' +
                (selected.includes(e.id) ? '' : 'opacity-50')
              }
            >
              <div className="font-medium">
                {e.id}{' '}
                <span className="opacity-60 text-xs">[{e.kind}]</span>
              </div>
              <div className="text-xs opacity-70">{e.title}</div>
              <div className="text-xs mt-1">
                {e.tools
                  .map((t) => t.name + ':' + (t.available ? 'yes' : 'no'))
                  .join(' · ') || 'native'}
              </div>
              {e.permissions && e.permissions.length > 0 && (
                <div className="text-xs opacity-60 mt-1">
                  needs: {e.permissions.join(', ')}
                </div>
              )}
            </div>
          ))}
        </div>
      </section>

      <section className="oj-glass rounded-2xl p-5">
        <h2 className="text-lg font-medium mb-2 flex items-center gap-2">
          <Plug size={16} /> Plugins ({plugins.length})
        </h2>
        {plugins.length === 0 && (
          <p className="text-sm opacity-70">
            No plugins found. Place owner-authored plugin modules in the HACKLESS
            plugins folder; they are listed here and only loaded after you enable
            them.
          </p>
        )}
        <div className="space-y-1">
          {plugins.map((p) => (
            <div
              key={p.id}
              className="flex w-full items-center gap-2 rounded-lg border px-3 py-1 text-left text-sm"
            >
              <span className="font-mono">{p.id}</span>
              <span className="opacity-70">{p.name}</span>
              <span className="opacity-60 text-xs">
                v{p.version} · {p.kind} · perms: {p.permissions.join(',') || 'none'}
              </span>
              <button
                onClick={() => togglePlugin(p)}
                disabled={!!busy}
                className="ml-auto rounded-lg border px-3 py-1 text-xs disabled:opacity-50"
              >
                {p.enabled ? 'Disable' : 'Enable'}
              </button>
            </div>
          ))}
        </div>
      </section>

      <section className="oj-glass rounded-2xl p-5">
        <h2 className="text-lg font-medium mb-2 flex items-center gap-2">
          <History size={16} /> Assessment history ({history.length})
        </h2>
        {history.length === 0 && (
          <p className="text-sm opacity-70">No assessments yet.</p>
        )}
        <div className="space-y-1">
          {history.map((h) => (
            <button
              key={h.id}
              onClick={() => openAssessment(h.id)}
              className="flex w-full items-center gap-2 rounded-lg border px-3 py-1 text-left text-sm hover:bg-white/5"
            >
              <span className="font-mono">{h.id}</span>
              <span>{h.status}</span>
              <span className="opacity-60">{h.phase}</span>
              <span className="ml-auto opacity-70">
                {h.target} · {h.findings} findings · {h.evidence} evidence
              </span>
            </button>
          ))}
        </div>
      </section>

      {assessment && (
        <section className="oj-glass rounded-2xl p-5 space-y-4">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <CheckCircle2 size={16} className="text-emerald-500" />
            <span>
              Assessment {assessment.id} — {assessment.status} · phase{' '}
              {assessment.phase} · {assessment.findings.length} findings ·{' '}
              {assessment.evidence.length} evidence records
            </span>
            <button
              onClick={exportReport}
              className="ml-auto flex items-center gap-2 rounded-lg border px-3 py-1 text-xs"
            >
              <Download size={14} /> Export report (MD)
            </button>
            <button
              onClick={checkChain}
              className="flex items-center gap-2 rounded-lg border px-3 py-1 text-xs"
            >
              <Link2 size={14} /> Verify evidence chain
            </button>
          </div>
          {assessment.phase_history && assessment.phase_history.length > 0 && (
            <p className="text-xs opacity-70">
              Phases:{' '}
              {assessment.phase_history.map((p) => p.phase).join(' → ')}
            </p>
          )}
          {validation && (
            <p className="text-xs opacity-80">
              Orchestrator: {validation.summary ?? 'validated'} · auto-applicable=
              {String(validation.auto_applicable ?? 0)} · manual=
              {String(validation.manual_required ?? 0)} · chain=
              {String(validation.evidence_chain_valid)}
            </p>
          )}
          {planInfo._chain && (
            <p className="text-xs opacity-80">{planInfo._chain}</p>
          )}
          {assessment.error && (
            <p className="text-xs text-red-500">{assessment.error}</p>
          )}
          <div className="space-y-2">
            {assessment.findings.map((f) => (
              <div key={f.fingerprint} className="rounded-xl border p-3 space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <FileSearch size={14} />
                  <span className={'font-medium ' + (sevColor[f.severity] ?? '')}>
                    [{f.severity}] {f.title}
                  </span>
                  <span className="text-xs opacity-60">
                    {f.engine} · {f.cwe || 'no-cwe'} · {f.remediation_kind} ·{' '}
                    {f.fingerprint}
                  </span>
                </div>
                <p className="text-xs opacity-80">
                  {f.target} — {f.evidence}
                </p>
                {f.remediation && (
                  <p className="text-xs opacity-70">Fix: {f.remediation}</p>
                )}
                {planInfo[f.fingerprint] && (
                  <p className="text-xs opacity-70 whitespace-pre-wrap">
                    {planInfo[f.fingerprint]}
                  </p>
                )}
                <div className="flex flex-wrap gap-2">
                  {(['plan', 'approve', 'apply', 'verify', 'rollback'] as const).map(
                    (action) => (
                      <button
                        key={action}
                        onClick={() => act(f, action)}
                        disabled={!!busy}
                        className="flex items-center gap-2 rounded-lg border px-3 py-1 text-sm disabled:opacity-50"
                      >
                        {action === 'plan' && <Wrench size={14} />}
                        {action === 'approve' && <BadgeCheck size={14} />}
                        {action === 'apply' && <Play size={14} />}
                        {action === 'verify' && <ShieldCheck size={14} />}
                        {action === 'rollback' && <Undo2 size={14} />}
                        {action === 'plan'
                          ? 'Plan'
                          : action === 'approve'
                            ? 'Approve'
                            : action === 'apply'
                              ? 'Apply'
                              : action === 'verify'
                                ? 'Verify'
                                : 'Rollback'}
                      </button>
                    ),
                  )}
                </div>
              </div>
            ))}
            {assessment.findings.length === 0 && (
              <p className="text-sm opacity-70">No findings — clean run.</p>
            )}
          </div>
          <details className="rounded-xl border p-3">
            <summary className="flex items-center gap-2 cursor-pointer text-sm font-medium">
              <ScrollText size={14} /> Evidence trail ({assessment.evidence.length})
            </summary>
            <div className="mt-2 space-y-1 font-mono text-xs max-h-72 overflow-y-auto oj-scroll">
              {assessment.evidence.map((ev) => (
                <div key={ev.seq} className="opacity-80">
                  #{ev.seq} [{ev.engine}] {ev.action} · {ev.target} — {ev.detail}
                </div>
              ))}
            </div>
          </details>
        </section>
      )}
    </div>
  );
}
