import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  FolderOpen,
  Plug,
  Power,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
import {
  disableHacklessPlugin,
  enableHacklessPlugin,
  fetchHacklessPluginCatalog,
  type HacklessPlugin,
  type HacklessPluginCatalog,
} from '../../lib/api';
import { useHacklessStore } from '../../lib/hacklessStore';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  LoadingLine,
  PageHeader,
  StatCard,
  errorMessage,
} from './ui';

export function PluginsSection() {
  const loadEngines = useHacklessStore((state) => state.loadEngines);
  const [catalog, setCatalog] = useState<HacklessPluginCatalog | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');
  const [busyId, setBusyId] = useState('');
  const [query, setQuery] = useState('');

  const load = async (refresh = false) => {
    if (refresh) setRefreshing(true);
    else setLoading(true);
    setError('');
    try {
      setCatalog(await fetchHacklessPluginCatalog());
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  useEffect(() => {
    void load(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const togglePlugin = async (plugin: HacklessPlugin) => {
    setBusyId(plugin.id);
    setActionError('');
    setNotice('');
    try {
      if (plugin.enabled) {
        await disableHacklessPlugin(plugin.id);
        setNotice('Plugin disabled: ' + plugin.id);
      } else {
        await enableHacklessPlugin(plugin.id);
        setNotice('Plugin enabled and loaded: ' + plugin.id);
      }
      const next = await fetchHacklessPluginCatalog();
      setCatalog(next);
      // Enabled plugins register an engine with the orchestrator.
      await loadEngines(true);
    } catch (err) {
      setActionError(errorMessage(err));
      try {
        setCatalog(await fetchHacklessPluginCatalog());
        await loadEngines(true);
      } catch {
        // Keep the original action error; a refresh failure is secondary.
      }
    } finally {
      setBusyId('');
    }
  };

  const plugins = (catalog?.plugins || []).filter((plugin) => {
    const needle = query.trim().toLowerCase();
    if (!needle) return true;
    return (
      plugin.id.toLowerCase().includes(needle) ||
      plugin.name.toLowerCase().includes(needle) ||
      plugin.kind.toLowerCase().includes(needle) ||
      plugin.description.toLowerCase().includes(needle)
    );
  });
  const enabledCount = (catalog?.plugins || []).filter((p) => p.enabled).length;
  const loadedCount = (catalog?.plugins || []).filter((p) => p.loaded).length;

  return (
    <div className="hl-page">
      <PageHeader
        eyebrow="G · Plugin Center"
        title="Plugin Center"
        description="Owner-authored HACKLESS pluginlarini ko‘rish, yoqish va o‘chirish. Disabled plugin kodi ishga tushmaydi; Enable bosilganda plugin kodi yuklanadi va u ham xuddi built-in engine kabi Scope va evidence guard ostida ishlaydi."
        actions={
          <button
            type="button"
            className="hl-btn hl-btn-outline-cyan hl-btn-sm"
            onClick={() => void load(true)}
            disabled={loading || refreshing}
          >
            <RefreshCw size={13} className={refreshing || loading ? 'hl-spin' : undefined} />
            {refreshing ? 'Refreshing…' : 'Refresh plugins'}
          </button>
        }
      />

      {error && (
        <ErrorBanner
          message={error}
          onRetry={() => void load(true)}
          retryLabel="Retry plugins"
        />
      )}
      {actionError && <ErrorBanner message={actionError} />}
      {notice && (
        <div className="hl-ok-box">
          <CheckCircle2 size={14} style={{ verticalAlign: -2, marginRight: 6 }} />
          {notice}
        </div>
      )}

      {loading && !catalog ? (
        <Card>
          <LoadingLine label="Discovering plugin manifests…" />
        </Card>
      ) : catalog ? (
        <>
          <div className="hl-stat-grid">
            <StatCard
              label="Discovered plugins"
              value={catalog.plugins.length}
              sub={'in ' + (catalog.directory || 'plugin directory')}
              accent
            />
            <StatCard
              label="Enabled"
              value={enabledCount}
              sub="saved in enabled.json"
            />
            <StatCard
              label="Loaded engines"
              value={loadedCount}
              sub="currently registered"
            />
            <StatCard
              label="Manifest diagnostics"
              value={catalog.diagnostics.length}
              sub={catalog.diagnostics.length > 0 ? 'invalid files skipped' : 'no errors'}
            />
          </div>

          <Card>
            <div className="hl-row-between">
              <div className="hl-row" style={{ gap: 8, minWidth: 0 }}>
                <FolderOpen size={15} className="hl-icon-cyan" />
                <span className="hl-small hl-strong">Plugin directory</span>
              </div>
              <span className="hl-code hl-xs hl-break">
                {catalog.directory || '—'}
              </span>
            </div>
            <div className="hl-info-box" style={{ marginTop: 10 }}>
              <strong className="hl-strong">Xavfsizlik modeli:</strong> manifestlar
              faqat AST/literal orqali o‘qiladi, plugin kodi Enable
              qilinmaguncha ishga tushmaydi. Built-in engine ID’larini
              shadow qilish taqiqlanadi. Plugin ham scope ruxsatlarisiz
              hech narsa qila olmaydi.
            </div>
          </Card>

          {catalog.diagnostics.length > 0 && (
            <Card>
              <div className="hl-card-head">
                <h2 className="hl-card-title">
                  <ShieldAlert size={15} className="hl-icon-cyan" /> Manifest
                  diagnostics ({catalog.diagnostics.length})
                </h2>
              </div>
              <div className="hl-list">
                {catalog.diagnostics.map((diagnostic, index) => (
                  <div key={diagnostic.file + index} className="hl-warn-box">
                    <div className="hl-strong hl-small hl-break">
                      {diagnostic.file}
                    </div>
                    <div className="hl-xs hl-break" style={{ marginTop: 4 }}>
                      {diagnostic.error}
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}

          <Card>
            <div className="hl-card-head">
              <h2 className="hl-card-title">
                <Plug size={15} className="hl-icon-cyan" /> Plugins
                ({plugins.length}/{catalog.plugins.length})
              </h2>
              <div className="hl-card-actions">
                <input
                  className="hl-input"
                  style={{ width: 190 }}
                  placeholder="Search plugins…"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  aria-label="Search plugins"
                />
              </div>
            </div>

            {catalog.plugins.length === 0 ? (
              <EmptyState
                icon={<Plug size={18} />}
                title="O‘rnatilgan plugin yo‘q"
              >
                <div style={{ textAlign: 'left', maxWidth: 620, margin: '0 auto' }}>
                  <p style={{ margin: '0 0 8px' }}>
                    Plugin qo‘shish uchun quyidagi papkaga owner-authored{' '}
                    <span className="hl-code">.py</span> yoki{' '}
                    <span className="hl-code">.json</span> manifest faylini
                    qo‘ying:
                  </p>
                  <div className="hl-code hl-break" style={{ marginBottom: 8 }}>
                    {catalog.directory || '<plugin directory>'}
                  </div>
                  <p style={{ margin: '0 0 6px' }}>
                    Minimal manifest:{' '}
                    <span className="hl-code">
                      PLUGIN_MANIFEST = {'{'} id, name, version, kind,
                      description, permissions {'}'}
                    </span>{' '}
                    va{' '}
                    <span className="hl-code">create_engine()</span> funksiyasi.
                  </p>
                  <p style={{ margin: 0 }}>
                    UI bu fayllarni o‘zi yaratmaydi yoki o‘rnatmaydi. Fayl
                    qo‘yilgach Refresh tugmasini bosing; xato manifestlar
                    diagnostics ro‘yxatida ko‘rinadi.
                  </p>
                </div>
              </EmptyState>
            ) : plugins.length === 0 ? (
              <EmptyState icon={<Plug size={18} />} title="Qidiruvga mos plugin yo‘q">
                Boshqa nom yoki kind bilan qidiring.
              </EmptyState>
            ) : (
              <div className="hl-list">
                {plugins.map((plugin) => {
                  const busy = busyId === plugin.id;
                  return (
                    <div key={plugin.id} className="hl-list-item">
                      <div className="hl-row-between">
                        <div style={{ minWidth: 0 }}>
                          <div className="hl-row" style={{ gap: 8 }}>
                            <span className="hl-strong" style={{ fontSize: 14 }}>
                              {plugin.name}
                            </span>
                            <span className="hl-code hl-muted">{plugin.id}</span>
                            <Badge tone="muted">v{plugin.version}</Badge>
                            <Badge tone="cyan">{plugin.kind}</Badge>
                          </div>
                          {plugin.description && (
                            <div
                              className="hl-small hl-muted hl-break"
                              style={{ marginTop: 5 }}
                            >
                              {plugin.description}
                            </div>
                          )}
                        </div>
                        <div className="hl-row" style={{ gap: 6, flexShrink: 0 }}>
                          <Badge tone={plugin.enabled ? 'green' : 'muted'} dot>
                            {plugin.enabled ? 'enabled' : 'disabled'}
                          </Badge>
                          <Badge tone={plugin.loaded ? 'green' : plugin.enabled ? 'amber' : 'muted'} dot>
                            {plugin.loaded
                              ? 'loaded'
                              : plugin.enabled
                                ? 'not loaded'
                                : 'unloaded'}
                          </Badge>
                        </div>
                      </div>

                      <div className="hl-row" style={{ gap: 6 }}>
                        <span className="hl-xs hl-dim">Permissions:</span>
                        {plugin.permissions.length === 0 ? (
                          <span className="hl-xs hl-dim">none declared</span>
                        ) : (
                          plugin.permissions.map((permission) => (
                            <Badge key={permission} tone="muted">
                              {permission}
                            </Badge>
                          ))
                        )}
                      </div>

                      <div className="hl-xs hl-muted hl-break">
                        <span className="hl-strong">File:</span>{' '}
                        <span className="hl-code">{plugin.file_name || '—'}</span>
                      </div>
                      {plugin.sha256 && (
                        <div className="hl-xs hl-muted hl-break">
                          <span className="hl-strong">SHA-256:</span>{' '}
                          <span className="hl-code">{plugin.sha256}</span>
                        </div>
                      )}

                      <div className="hl-row">
                        <button
                          type="button"
                          className={
                            'hl-btn hl-btn-sm ' +
                            (plugin.enabled ? 'hl-btn-danger' : 'hl-btn-primary')
                          }
                          onClick={() => void togglePlugin(plugin)}
                          disabled={!!busyId}
                          title={
                            plugin.enabled
                              ? 'Plugin engine’ni ro‘yxatdan chiqarish va enabled.json’dan olib tashlash'
                              : 'Plugin kodini yuklash (manifest permissions scope bilan tekshiriladi)'
                          }
                        >
                          {busy ? (
                            <RefreshCw size={12} className="hl-spin" />
                          ) : (
                            <Power size={12} />
                          )}
                          {busy
                            ? plugin.enabled
                              ? 'Disabling…'
                              : 'Enabling…'
                            : plugin.enabled
                              ? 'Disable plugin'
                              : 'Enable plugin'}
                        </button>
                        {!plugin.enabled && (
                          <span className="hl-xs hl-dim">
                            Enable plugin kodini ishga tushiradi.
                          </span>
                        )}
                        {plugin.enabled && !plugin.loaded && (
                          <span className="hl-xs hl-amber">
                            <AlertTriangle size={11} style={{ verticalAlign: -1 }} />{' '}
                            Enabled deb belgilangan, lekin engine hozir loaded emas.
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </>
      ) : (
        <Card>
          <EmptyState
            icon={<Plug size={18} />}
            title="Plugin katalogi yuklanmadi"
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
            Backend plugin ro‘yxatini qaytarmadi. Qayta urinib ko‘ring.
          </EmptyState>
        </Card>
      )}
    </div>
  );
}
