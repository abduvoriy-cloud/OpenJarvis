import { useEffect, useState } from 'react';
import { ShieldCheck, Play, CheckCircle2, FileSearch, Wrench, BadgeCheck } from 'lucide-react';
import {
  fetchHacklessEngines,
  runHacklessAssessment,
  planHacklessFinding,
  approveHacklessFinding,
  applyHacklessFinding,
  verifyHacklessFinding,
  type HacklessAssessment,
  type HacklessEngine,
  type HacklessFinding,
} from '../lib/api';

const sevColor: Record<string, string> = {
  critical: 'text-red-500',
  high: 'text-orange-500',
  medium: 'text-yellow-500',
  low: 'text-emerald-500',
};

export function HacklessPage() {
  const [engines, setEngines] = useState<HacklessEngine[]>([]);
  const [target, setTarget] = useState('http://127.0.0.1:8000/');
  const [owner, setOwner] = useState('lab-owner-confirmed');
  const [assessment, setAssessment] = useState<HacklessAssessment | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState<string>('');
  const [planInfo, setPlanInfo] = useState<Record<string, string>>({});

  useEffect(() => {
    fetchHacklessEngines().then(setEngines).catch((e) => setError(String(e)));
  }, []);

  const run = async () => {
    setRunning(true);
    setError('');
    try {
      const res = await runHacklessAssessment({
        target,
        owner_confirmation: owner,
        scope_entries: [
          { kind: 'host', value: '127.0.0.1' },
          { kind: 'localhost', value: 'localhost' },
          { kind: 'path', value: '.' },
        ],
      });
      setAssessment(res);
    } catch (e) {
      setError(String(e));
    } finally {
      setRunning(false);
    }
  };

  const act = async (f: HacklessFinding, action: 'plan' | 'approve' | 'apply' | 'verify') => {
    if (!assessment) return;
    setBusy(f.fingerprint + action);
    setError('');
    try {
      if (action === 'plan') {
        const p = await planHacklessFinding(assessment.id, f.fingerprint);
        setPlanInfo((prev) => ({ ...prev, [f.fingerprint]: String(p.plan ?? '') }));
      } else if (action === 'approve') {
        const tok = await approveHacklessFinding(assessment.id, f.fingerprint);
        setPlanInfo((prev) => ({ ...prev, [f.fingerprint]: 'Approved: ' + String(tok.approval_token ?? '') }));
      } else if (action === 'apply') {
        const tok = f.fingerprint;
        const res = await applyHacklessFinding(assessment.id, f.fingerprint, 'approve:' + tok);
        setPlanInfo((prev) => ({ ...prev, [f.fingerprint]: 'Applied: ' + JSON.stringify(res) }));
      } else {
        const res = await verifyHacklessFinding(assessment.id, f.fingerprint);
        setPlanInfo((prev) => ({ ...prev, [f.fingerprint]: 'Verify: ' + JSON.stringify(res) }));
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy('');
    }
  };

  return (
    <div className="oj-scroll h-full overflow-y-auto p-6 space-y-6">
      <header className="oj-fade-up flex items-center gap-3">
        <ShieldCheck size={28} className="text-emerald-500" />
        <div>
          <h1 className="text-2xl font-semibold">HACKLESS</h1>
          <p className="text-sm opacity-70">Hybrid AI Cybersecurity, Knowledge, Learning & Expert Security System — lab-only, scope-guarded.</p>
        </div>
      </header>

      <section className="oj-glass rounded-2xl p-5 space-y-3">
        <h2 className="text-lg font-medium">Launch assessment (DISCOVER → REPORT)</h2>
        <div className="flex flex-wrap gap-2 items-end">
          <label className="text-sm">
            Target
            <input value={target} onChange={(e) => setTarget(e.target.value)} className="ml-2 rounded border px-2 py-1 bg-transparent" />
          </label>
          <label className="text-sm">
            Owner confirmation
            <input value={owner} onChange={(e) => setOwner(e.target.value)} className="ml-2 rounded border px-2 py-1 bg-transparent" />
          </label>
          <button onClick={run} disabled={running} className="oj-fade-up flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-white disabled:opacity-50">
            <Play size={16} /> {running ? 'Running…' : 'Run assessment'}
          </button>
        </div>
        <p className="text-xs opacity-60">Active probes require an in-scope loopback/LAN host plus owner confirmation. Public targets are refused. Remediation always needs plan → approve → apply → verify.</p>
      </section>

      {error && <div className="rounded-xl border border-red-500/40 p-3 text-red-500 text-sm">{error}</div>}

      <section className="oj-glass rounded-2xl p-5">
        <h2 className="text-lg font-medium mb-3">Engines ({engines.length})</h2>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {engines.map((e) => (
            <div key={e.id} className="rounded-xl border p-3">
              <div className="font-medium">{e.id} <span className="opacity-60 text-xs">[{e.kind}]</span></div>
              <div className="text-xs opacity-70">{e.title}</div>
              <div className="text-xs mt-1">{e.tools.map((t) => t.name + ':' + (t.available ? 'yes' : 'no')).join(' · ') || 'native'}</div>
            </div>
          ))}
        </div>
      </section>

      {assessment && (
        <section className="oj-glass rounded-2xl p-5 space-y-4">
          <div className="flex items-center gap-2 text-sm">
            <CheckCircle2 size={16} className="text-emerald-500" />
            <span>Assessment {assessment.id} — {assessment.status} · phase {assessment.phase} · {assessment.findings.length} findings · {assessment.evidence.length} evidence records</span>
          </div>
          <div className="space-y-2">
            {assessment.findings.map((f) => (
              <div key={f.fingerprint} className="rounded-xl border p-3 space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <FileSearch size={14} />
                  <span className={`font-medium ${sevColor[f.severity] ?? ''}`}>[{f.severity}] {f.title}</span>
                  <span className="text-xs opacity-60">{f.engine} · {f.cwe || 'no-cwe'} · {f.fingerprint}</span>
                </div>
                <p className="text-xs opacity-80">{f.target} — {f.evidence}</p>
                {f.remediation && <p className="text-xs opacity-70">Fix: {f.remediation}</p>}
                {planInfo[f.fingerprint] && <p className="text-xs opacity-70 whitespace-pre-wrap">{planInfo[f.fingerprint]}</p>}
                <div className="flex flex-wrap gap-2">
                  {(['plan', 'approve', 'apply', 'verify'] as const).map((action) => (
                    <button key={action} onClick={() => act(f, action)} disabled={!!busy} className="flex items-center gap-2 rounded-lg border px-3 py-1 text-sm disabled:opacity-50">
                      {action === 'plan' && <Wrench size={14} />}
                      {action === 'approve' && <BadgeCheck size={14} />}
                      {action === 'apply' && <Play size={14} />}
                      {action === 'verify' && <ShieldCheck size={14} />}
                      {action === 'plan' ? 'Plan' : action === 'approve' ? 'Approve' : action === 'apply' ? 'Apply' : 'Verify'}
                    </button>
                  ))}
                </div>
              </div>
            ))}
            {assessment.findings.length === 0 && <p className="text-sm opacity-70">No findings — clean run.</p>}
          </div>
        </section>
      )}
    </div>
  );
}

