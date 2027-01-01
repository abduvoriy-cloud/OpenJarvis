import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardList,
  Clock,
  FolderOpen,
  RefreshCw,
  Search,
  Terminal,
  Wrench,
} from 'lucide-react';
import {
  fetchHacklessTools,
  type HacklessToolsResponse,
} from '../../lib/api';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  LoadingLine,
  PageHeader,
  StatCard,
  errorMessage,
  formatTs,
} from './ui';

type AvailabilityFilter = 'all' | 'available' | 'missing';

export function ToolsSection() {
  const navigate = useNavigate();
  const [data, setData] = useState<HacklessToolsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [availability, setAvailability] = useState<AvailabilityFilter>('all');

  const load = async (refresh = false) => {
    if (refresh) setRefreshing(true);
    else setLoading(true);
    setError('');
    try {
      const result = await fetchHacklessTools(refresh);
      setData(result);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  useEffect(() => {
    void load(false);
    // Load once on mount; Refresh explicitly re-probes the backend.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const tools = data?.tools || [];
  const available = tools.filter((tool) => tool.available);
  const missing = tools.filter((tool) => !tool.available);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return tools.filter((tool) => {
      if (availability === 'available' && !tool.available) return false;
      if (availability === 'missing' && tool.available) return false;
      if (!needle) return true;
      return (
        tool.name.toLowerCase().includes(needle) ||
        tool.label.toLowerCase().includes(needle) ||
        tool.category.toLowerCase().includes(needle) ||
        tool.description.toLowerCase().includes(needle) ||
        tool.engine_ids.some((id) => id.toLowerCase().includes(needle))
      );
    });
  }, [tools, query, availability]);

  return (
    <div className="hl-page">
      <PageHeader
        eyebrow="F · Security Tools Center"
        title="Security Tools Center"
        description="Backend tomonidan aniqlangan real tool inventari: qaysi binar topilgan, versiyasi, yo‘li, qaysi engine foydalanadi va oxirgi marta qachon ishlatilgani. Bu yerda hech narsa avtomatik o‘rnatilmaydi."
        actions={
          <button
            type="button"
            className="hl-btn hl-btn-outline-cyan hl-btn-sm"
            onClick={() => void load(true)}
            disabled={loading || refreshing}
          >
            <RefreshCw size={13} className={refreshing || loading ? 'hl-spin' : undefined} />
            {refreshing ? 'Re-probing…' : 'Refresh inventory'}
          </button>
        }
      />

      {error && (
        <ErrorBanner
          message={error}
          onRetry={() => void load(true)}
          retryLabel="Retry inventory"
        />
      )}

      {loading && !data ? (
        <Card>
          <LoadingLine label="Resolving installed tools and versions…" />
        </Card>
      ) : data ? (
        <>
          <div className="hl-stat-grid">
            <StatCard
              label="Available tools"
              value={available.length}
              sub={'of ' + tools.length + ' catalogued'}
              accent
            />
            <StatCard
              label="Unavailable"
              value={missing.length}
              sub={missing.length > 0 ? missing.map((t) => t.name).join(', ') : 'none missing'}
            />
            <StatCard
              label="Engine mappings"
              value={new Set(tools.flatMap((tool) => tool.engine_ids)).size}
              sub="engines referencing tools"
            />
            <StatCard
              label="Inventory generated"
              value={<span style={{ fontSize: 16 }}>{formatTs(data.generated_at)}</span>}
              sub={'cache TTL ' + data.cache_ttl_s + 's'}
            />
          </div>

          <Card>
            <div className="hl-row-between">
              <div className="hl-row" style={{ gap: 8, minWidth: 0 }}>
                <FolderOpen size={15} className="hl-icon-cyan" />
                <span className="hl-small hl-strong">Tools directory</span>
              </div>
              <span className="hl-code hl-xs hl-break">{data.tools_dir || '—'}</span>
            </div>
            <div className="hl-small hl-muted" style={{ marginTop: 8 }}>
              Tool availability faqat shu kompyuterda topilgan binar va versiya
              probe natijasiga asoslanadi. Yo‘q tool uchun UI o‘rnatishni
              taklif qilmaydi; quyidagi install hint faqat qo‘lda o‘rnatish
              uchun ma’lumot.
            </div>
          </Card>

          {data.unavailable.length > 0 && (
            <div className="hl-warn-box">
              <div className="hl-row" style={{ gap: 8 }}>
                <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                <div>
                  <strong className="hl-strong">Backend unavailable ro‘yxati:</strong>{' '}
                  <span className="hl-code">{data.unavailable.join(', ')}</span>
                </div>
              </div>
            </div>
          )}

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <Terminal size={15} className="hl-icon-cyan" /> Tool inventory
                ({filtered.length}/{tools.length})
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
                      width: 150,
                    }}
                    placeholder="Search tool or engine…"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    aria-label="Search tools"
                  />
                </div>
                <select
                  className="hl-select"
                  style={{ width: 150 }}
                  value={availability}
                  onChange={(event) =>
                    setAvailability(event.target.value as AvailabilityFilter)
                  }
                  aria-label="Filter by availability"
                >
                  <option value="all">All tools</option>
                  <option value="available">Available only</option>
                  <option value="missing">Unavailable only</option>
                </select>
              </div>
            </div>

            {tools.length === 0 ? (
              <EmptyState icon={<ClipboardList size={18} />} title="Tool katalogi bo‘sh">
                Backend hozircha hech qanday tool qaytarmadi. Inventory
                endpointini qayta tekshiring yoki backend loglarini ko‘ring.
              </EmptyState>
            ) : filtered.length === 0 ? (
              <EmptyState icon={<Search size={18} />} title="Filtrga mos tool yo‘q">
                Qidiruv yoki availability filtrini o‘zgartiring.
              </EmptyState>
            ) : (
              <div className="hl-list">
                {filtered.map((tool) => (
                  <div key={tool.name} className="hl-list-item">
                    <div className="hl-row-between">
                      <div className="hl-row" style={{ gap: 8, minWidth: 0 }}>
                        <span
                          className={tool.available ? 'hl-green' : 'hl-amber'}
                          style={{ display: 'inline-flex' }}
                        >
                          {tool.available ? (
                            <CheckCircle2 size={15} />
                          ) : (
                            <AlertTriangle size={15} />
                          )}
                        </span>
                        <div style={{ minWidth: 0 }}>
                          <div className="hl-strong" style={{ fontSize: 13.5 }}>
                            {tool.label}{' '}
                            <span className="hl-code hl-muted">{tool.name}</span>
                          </div>
                          <div className="hl-xs hl-dim">
                            {tool.category} · {tool.description}
                          </div>
                        </div>
                      </div>
                      <div className="hl-row" style={{ gap: 6 }}>
                        <Badge tone={tool.available ? 'green' : 'amber'}>
                          {tool.available ? 'available' : 'unavailable'}
                        </Badge>
                        <Badge tone="muted">
                          {tool.version ? 'v' + tool.version : 'version unknown'}
                        </Badge>
                      </div>
                    </div>

                    <div className="hl-xs hl-muted hl-break">
                      <span className="hl-strong">Path:</span>{' '}
                      <span className="hl-code">{tool.path || 'not found in PATH'}</span>
                    </div>

                    <div className="hl-row" style={{ gap: 6 }}>
                      <span className="hl-xs hl-dim">Engines:</span>
                      {tool.engine_ids.length === 0 ? (
                        <span className="hl-xs hl-dim">—</span>
                      ) : (
                        tool.engine_ids.map((engineId) => (
                          <button
                            key={engineId}
                            type="button"
                            className="hl-preset"
                            onClick={() => navigate('/hackless/engines')}
                            title={'Open engine list: ' + engineId}
                          >
                            {engineId}
                          </button>
                        ))
                      )}
                    </div>

                    {tool.last_used ? (
                      <div className="hl-xs hl-dim">
                        <Clock size={11} style={{ verticalAlign: -1, marginRight: 4 }} />
                        Last used {formatTs(tool.last_used.ts)} · assessment{' '}
                        <span className="hl-code">{tool.last_used.assessment_id}</span> ·{' '}
                        {tool.last_used.action}
                      </div>
                    ) : (
                      <div className="hl-xs hl-dim">
                        <Clock size={11} style={{ verticalAlign: -1, marginRight: 4 }} />
                        Hali evidence’da ishlatilgani qayd etilmagan.
                      </div>
                    )}

                    {!tool.available && tool.install_hint && (
                      <div className="hl-xs hl-muted hl-break">
                        <span className="hl-strong">Install hint (manual):</span>{' '}
                        {tool.install_hint}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </Card>
        </>
      ) : (
        <Card>
          <EmptyState
            icon={<Wrench size={18} />}
            title="Tool inventari yuklanmadi"
            action={
              <button
                type="button"
                className="hl-btn hl-btn-primary hl-btn-sm"
                onClick={() => void load(true)}
              >
                <RefreshCw size={13} /> Retry
              </button>
            }
          >
            Backend tool inventarini qaytarmadi. Qayta urinib ko‘ring.
          </EmptyState>
        </Card>
      )}
    </div>
  );
}
