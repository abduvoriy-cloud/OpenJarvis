import { useEffect, useMemo, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router';
import {
  Activity,
  ArrowLeft,
  BrainCircuit,
  ClipboardList,
  Cpu,
  FileCheck2,
  Menu,
  Plug,
  Play,
  ShieldCheck,
  Wrench,
  X,
} from 'lucide-react';
import { useHacklessStore } from '../../lib/hacklessStore';
import './hackless.css';

export interface HacklessSection {
  key: string;
  letter: string;
  path: string;
  label: string;
  short: string;
  icon: typeof Activity;
  end?: boolean;
}

export const HACKLESS_SECTIONS: HacklessSection[] = [
  {
    key: 'command',
    letter: 'A',
    path: '/hackless',
    label: 'Command Center',
    short: 'Command Center',
    icon: Activity,
    end: true,
  },
  {
    key: 'brain',
    letter: 'B',
    path: '/hackless/brain',
    label: 'AI Security Brain',
    short: 'Security Brain',
    icon: BrainCircuit,
  },
  {
    key: 'engines',
    letter: 'C',
    path: '/hackless/engines',
    label: 'Security Engines',
    short: 'Engines',
    icon: Cpu,
  },
  {
    key: 'operations',
    letter: 'D',
    path: '/hackless/operations',
    label: 'Security Operations',
    short: 'Operations',
    icon: Play,
  },
  {
    key: 'remediation',
    letter: 'E',
    path: '/hackless/remediation',
    label: 'Remediation Center',
    short: 'Remediation',
    icon: Wrench,
  },
  {
    key: 'tools',
    letter: 'F',
    path: '/hackless/tools',
    label: 'Security Tools Center',
    short: 'Tools',
    icon: ClipboardList,
  },
  {
    key: 'plugins',
    letter: 'G',
    path: '/hackless/plugins',
    label: 'Plugin Center',
    short: 'Plugins',
    icon: Plug,
  },
  {
    key: 'evidence',
    letter: 'H',
    path: '/hackless/evidence',
    label: 'Evidence & Reports',
    short: 'Evidence',
    icon: FileCheck2,
  },
];

export function sectionForPath(pathname: string): HacklessSection {
  const normalized = pathname.replace(/\/+$/, '') || '/hackless';
  return (
    HACKLESS_SECTIONS.find((section) =>
      section.end
        ? normalized === section.path
        : normalized === section.path || normalized.startsWith(section.path + '/'),
    ) || HACKLESS_SECTIONS[0]
  );
}

export function HacklessWorkspace() {
  const location = useLocation();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);
  const validation = useHacklessStore((state) => state.validation);
  const loadEngines = useHacklessStore((state) => state.loadEngines);
  const loadAssessments = useHacklessStore((state) => state.loadAssessments);

  const current = useMemo(
    () => sectionForPath(location.pathname),
    [location.pathname],
  );

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    // Warm shared caches once; each section still renders its own loading,
    // error and empty states if the backend is unreachable.
    void loadEngines();
    void loadAssessments();
  }, [loadEngines, loadAssessments]);

  const scopeChip = validation
    ? validation.active && validation.target_ok
      ? { cls: 'ok', label: 'Scope active' }
      : { cls: 'warn', label: validation.active ? 'Target outside scope' : 'Scope inactive' }
    : { cls: '', label: 'Scope unchecked' };

  return (
    <div className="hl-root">
      {mobileOpen && (
        <div
          className="hl-overlay"
          aria-hidden="true"
          onClick={() => setMobileOpen(false)}
        />
      )}
      <aside className={'hl-sidebar' + (mobileOpen ? ' open' : '')}>
        <div className="hl-brand">
          <div className="hl-brand-row">
            <div className="hl-brand-mark">
              <ShieldCheck size={19} />
            </div>
            <div style={{ minWidth: 0 }}>
              <div className="hl-brand-title">HACKLESS</div>
              <div className="hl-brand-sub">Lab Security Workspace</div>
            </div>
            <button
              type="button"
              className="hl-btn hl-btn-ghost hl-btn-icon"
              style={{ marginLeft: 'auto' }}
              onClick={() => setMobileOpen(false)}
              aria-label="Close navigation"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        <nav className="hl-nav hl-scroll" aria-label="HACKLESS sections">
          <div className="hl-nav-label">Sections A–H</div>
          {HACKLESS_SECTIONS.map((section) => {
            const Icon = section.icon;
            return (
              <NavLink
                key={section.key}
                to={section.path}
                end={section.end}
                className={({ isActive }) =>
                  'hl-nav-item' + (isActive ? ' active' : '')
                }
              >
                <span className="hl-nav-letter">{section.letter}</span>
                <Icon size={15} className="hl-nav-icon" />
                <span>{section.label}</span>
              </NavLink>
            );
          })}
        </nav>

        <div className="hl-sidebar-foot">
          <button
            type="button"
            className="hl-back-btn"
            onClick={() => navigate('/')}
          >
            <ArrowLeft size={14} /> OpenJarvis’ga qaytish
          </button>
          <div className="hl-sidebar-note">
            Lab-only: faqat localhost, LAN yoki ruxsat etilgan scope. Public
            targetlar backend tomonidan rad etiladi.
          </div>
        </div>
      </aside>

      <div className="hl-main-wrap">
        <header className="hl-topbar">
          <button
            type="button"
            className="hl-menu-btn"
            onClick={() => setMobileOpen(true)}
            aria-label="Open navigation"
          >
            <Menu size={18} />
          </button>
          <div className="hl-crumb">
            <span className="hl-dim">HACKLESS</span>
            <span className="hl-crumb-sep">/</span>
            <strong>
              {current.letter} · {current.label}
            </strong>
          </div>
          <div className="hl-top-actions">
            <span className={'hl-scope-chip hide-mobile ' + scopeChip.cls}>
              <span className="dot" />
              {scopeChip.label}
            </span>
            <button
              type="button"
              className="hl-btn hl-btn-outline-cyan hl-btn-sm"
              onClick={() => navigate('/hackless/operations')}
            >
              <Play size={13} /> Assess
            </button>
            <button
              type="button"
              className="hl-btn hl-btn-ghost hl-btn-sm"
              onClick={() => navigate('/')}
              title="OpenJarvis’ga qaytish"
            >
              <ArrowLeft size={13} /> OpenJarvis
            </button>
          </div>
        </header>
        <main className="hl-content hl-scroll">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
