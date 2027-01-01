import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  CheckCircle2,
  Cpu,
  Filter,
  Search,
  ShieldCheck,
  Wrench,
  XCircle,
} from 'lucide-react';
import { useHacklessStore } from '../../lib/hacklessStore';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  LoadingLine,
  PageHeader,
} from './ui';

const KIND_LABEL: Record<string, string> = {
  attack: 'Attack',
  defense: 'Defense',
  vulnerability: 'Vulnerability',
  ai_security: 'AI Security',
  intelligence: 'Intelligence',
  orchestrator: 'Orchestrator',
};

export function EnginesSection() {
  const navigate = useNavigate();
  const engines = useHacklessStore((state) => state.engines);
  const loading = useHacklessStore((state) => state.enginesLoading);
  const error = useHacklessStore((state) => state.enginesError);
  const loadEngines = useHacklessStore((state) => state.loadEngines);

  const [query, setQuery] = useState('');
  const [kind, setKind] = useState('all');
  const [selectedId, setSelectedId] = useState('');

  useEffect(() => {
    void loadEngines();
  }, [loadEngines]);

  const kinds = useMemo(() => {
    const set = new Set(engines.map((engine) => engine.kind).filter(Boolean));
    return ['all', ...Array.from(set).sort()];
  }, [engines]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return engines.filter((engine) => {
      if (kind !== 'all' && engine.kind !== kind) return false;
      if (!needle) return true;
      const haystack = [
        engine.id,
        engine.title,
        engine.kind,
        engine.description || '',
        ...(engine.permissions || []),
        ...(engine.tools || []).map((tool) => tool.name),
      ]
        .join(' ')
        .toLowerCase();
      return haystack.includes(needle);
    });
  }, [engines, kind, query]);

  const selected =
    filtered.find((engine) => engine.id === selectedId) ||
    engines.find((engine) => engine.id === selectedId) ||
    filtered[0] ||
    engines[0] ||
    null;

  return (
    <div className="hl-page">
      <PageHeader
        eyebrow="C · Security Engines"
        title="Security Engines"
        description="Backend orchestrator’ga ro‘yxatdan o‘tgan real engine’lar, ularning turi, talab qiladigan scope permission’lari, phase hook’i va tashqi vositalar mavjudligi."
        actions={
          <button
            type="button"
            className="hl-btn"
            onClick={() => void loadEngines(true)}
            disabled={loading}
          >
            <Cpu size={14} /> {loading ? 'Loading…' : 'Refresh engines'}
          </button>
        }
      />

      {error && <ErrorBanner message={error} onRetry={() => void loadEngines(true)} />}

      <div className="hl-split hl-split-rev">
        <div className="hl-stack">
          <Card className="hl-card-tight">
            <div className="hl-field">
              <label className="hl-label" htmlFor="hl-engine-search">
                Qidirish
              </label>
              <div style={{ position: 'relative' }}>
                <Search
                  size={14}
                  className="hl-dim"
                  style={{ position: 'absolute', left: 10, top: 11 }}
                />
                <input
                  id="hl-engine-search"
                  className="hl-input"
                  style={{ paddingLeft: 32 }}
                  placeholder="Engine, permission yoki tool…"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
              </div>
            </div>
            <div className="hl-chip-list" style={{ marginTop: 10 }}>
              <button
                type="button"
                className={
                  'hl-preset' + (kind === 'all' ? ' hl-badge-cyan' : '')
                }
                onClick={() => setKind('all')}
              >
                all ({engines.length})
              </button>
              {kinds
                .filter((item) => item !== 'all')
                .map((item) => (
                  <button
                    key={item}
                    type="button"
                    className={
                      'hl-preset' + (kind === item ? ' hl-badge-cyan' : '')
                    }
                    onClick={() => setKind(item)}
                  >
                    {KIND_LABEL[item] || item}
                  </button>
                ))}
            </div>
          </Card>

          {loading && engines.length === 0 ? (
            <Card>
              <LoadingLine label="Fetching engines…" />
            </Card>
          ) : filtered.length === 0 ? (
            <Card>
              <EmptyState
                icon={<Filter size={18} />}
                title={engines.length === 0 ? 'Engine’lar topilmadi' : 'Filtrga mos engine yo‘q'}
              >
                {engines.length === 0
                  ? 'Backend hozircha engine ro‘yxatini qaytarmadi.'
                  : 'Qidiruv yoki kind filtrini o‘zgartirib ko‘ring.'}
              </EmptyState>
            </Card>
          ) : (
            <div className="hl-list">
              {filtered.map((engine) => {
                const available = (engine.tools || []).filter((tool) => tool.available).length;
                const total = (engine.tools || []).length;
                return (
                  <button
                    key={engine.id}
                    type="button"
                    className={
                      'hl-list-item selectable' +
                      (selected?.id === engine.id ? ' selected' : '')
                    }
                    onClick={() => setSelectedId(engine.id)}
                  >
                    <div className="hl-row-between">
                      <div className="hl-row" style={{ gap: 7 }}>
                        <span className="hl-strong" style={{ fontSize: 13 }}>
                          {engine.title || engine.id}
                        </span>
                        <span className="hl-code">{engine.id}</span>
                      </div>
                      <Badge
                        tone={
                          engine.kind === 'attack'
                            ? 'orange'
                            : engine.kind === 'defense'
                              ? 'green'
                              : 'cyan'
                        }
                      >
                        {KIND_LABEL[engine.kind] || engine.kind}
                      </Badge>
                    </div>
                    {engine.description && (
                      <div className="hl-small hl-muted hl-break" style={{ marginTop: 5 }}>
                        {engine.description}
                      </div>
                    )}
                    <div className="hl-row" style={{ gap: 10, marginTop: 7 }}>
                      <span className="hl-xs hl-dim">
                        {total === 0
                          ? 'native engine'
                          : available + ' / ' + total + ' tools available'}
                      </span>
                      {(engine.permissions || []).length > 0 && (
                        <span className="hl-xs hl-dim">
                          perms: {(engine.permissions || []).join(', ')}
                        </span>
                      )}
                      {engine.phase_hook && (
                        <span className="hl-xs hl-dim">hook: {engine.phase_hook}</span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="hl-sticky">
          <Card>
            {!selected ? (
              <EmptyState title="Engine tanlanmagan">
                Ro‘yxatdan engine tanlang yoki backend ulanishini tekshiring.
              </EmptyState>
            ) : (
              <div className="hl-stack">
                <div>
                  <div className="hl-eyebrow" style={{ marginBottom: 4 }}>
                    {KIND_LABEL[selected.kind] || selected.kind}
                  </div>
                  <h2 className="hl-card-title" style={{ fontSize: 16 }}>
                    {selected.title || selected.id}
                  </h2>
                  <div className="hl-row" style={{ marginTop: 6 }}>
                    <span className="hl-code">{selected.id}</span>
                    {selected.phase_hook && (
                      <Badge tone="muted">phase hook: {selected.phase_hook}</Badge>
                    )}
                  </div>
                </div>

                {selected.description && (
                  <p className="hl-small hl-muted" style={{ margin: 0 }}>
                    {selected.description}
                  </p>
                )}
                {selected.phase_hook === 'validate' && (
                  <div className="hl-info-box">
                    Bu engine validation bosqichida ishlaydi va to‘g‘ridan-to‘g‘ri
                    discovery probe’larini bajarmaydi; u orchestrator natijalarini
                    tekshiradi.
                  </div>
                )}

                <div>
                  <div className="hl-label" style={{ marginBottom: 6 }}>
                    Required permissions
                  </div>
                  {(selected.permissions || []).length === 0 ? (
                    <Badge tone="green">
                      <CheckCircle2 size={11} /> No extra scope permission
                    </Badge>
                  ) : (
                    <div className="hl-chip-list">
                      {(selected.permissions || []).map((permission) => (
                        <Badge key={permission} tone="cyan">
                          {permission}
                        </Badge>
                      ))}
                    </div>
                  )}
                  <p className="hl-xs hl-dim" style={{ marginBottom: 0, marginTop: 6 }}>
                    Bu permission’lar Operations’dagi scope entry’lari va owner
                    confirmation orqali beriladi.
                  </p>
                </div>

                <div className="hl-divider" />

                <div>
                  <div className="hl-row-between" style={{ marginBottom: 7 }}>
                    <div className="hl-label">External tools</div>
                    <button
                      type="button"
                      className="hl-btn hl-btn-sm hl-btn-ghost"
                      onClick={() => navigate('/hackless/tools')}
                    >
                      <Wrench size={12} /> Tools Center
                    </button>
                  </div>
                  {(selected.tools || []).length === 0 ? (
                    <div className="hl-info-box">
                      Bu engine tashqi binary talab qilmaydi — stdlib/native
                      tekshiruvlar bilan ishlaydi.
                    </div>
                  ) : (
                    <div className="hl-list" style={{ gap: 6 }}>
                      {(selected.tools || []).map((tool) => (
                        <div
                          key={tool.name}
                          className="hl-row-between"
                          style={{
                            border: '1px solid var(--hl-border)',
                            borderRadius: 8,
                            padding: '7px 9px',
                            background: 'rgba(11,20,30,0.45)',
                          }}
                        >
                          <span className="hl-code">{tool.name}</span>
                          {tool.available ? (
                            <Badge tone="green">
                              <CheckCircle2 size={11} /> available
                            </Badge>
                          ) : (
                            <Badge tone="amber">
                              <XCircle size={11} /> unavailable
                            </Badge>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <button
                  type="button"
                  className="hl-btn hl-btn-primary"
                  onClick={() => navigate('/hackless/operations')}
                >
                  <ShieldCheck size={14} /> Operations’da ishlatish
                </button>
              </div>
            )}
          </Card>
        </div>
      </div>

      {filtered.length > 0 && (
        <div className="hl-xs hl-dim">
          Ko‘rsatilgan: {filtered.length} / {engines.length} engine
        </div>
      )}
    </div>
  );
}
