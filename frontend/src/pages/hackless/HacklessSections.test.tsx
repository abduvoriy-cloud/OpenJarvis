import type { ReactNode } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// The app store reads localStorage during module evaluation; provide a minimal
// node stub before imports (no jsdom dependency in this repo).
vi.hoisted(() => {
  const store = new Map<string, string>();
  (globalThis as unknown as { localStorage: unknown }).localStorage = {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      store.set(key, String(value));
    },
    removeItem: (key: string) => {
      store.delete(key);
    },
    clear: () => {
      store.clear();
    },
  };
});

const apiMocks = vi.hoisted(() => ({
  fetchHacklessEngines: vi.fn(),
  fetchHacklessAssessments: vi.fn(),
  fetchHacklessAssessment: vi.fn(),
  validateHacklessScope: vi.fn(),
  fetchHacklessTools: vi.fn(),
  fetchHacklessPluginCatalog: vi.fn(),
  fetchRuntimeResources: vi.fn(),
  fetchRuntimeStatus: vi.fn(),
  fetchHacklessReportJson: vi.fn(),
  fetchHacklessReportMarkdown: vi.fn(),
  verifyHacklessEvidence: vi.fn(),
  runHacklessAssessment: vi.fn(),
  askHacklessBrain: vi.fn(),
  applyHacklessFinding: vi.fn(),
  approveHacklessFinding: vi.fn(),
  planHacklessFinding: vi.fn(),
  rollbackHacklessFinding: vi.fn(),
  verifyHacklessFinding: vi.fn(),
  enableHacklessPlugin: vi.fn(),
  disableHacklessPlugin: vi.fn(),
}));

vi.mock('../../lib/api', () => apiMocks);

// Zustand's SSR snapshot returns only initial state; provide the seeded state
// through the store hook so static markup can be asserted with real fixtures.
const storeState = vi.hoisted(() => ({
  current: {} as Record<string, unknown>,
}));
vi.mock('../../lib/hacklessStore', () => ({
  useHacklessStore: (selector: (state: Record<string, unknown>) => unknown) =>
    selector(storeState.current),
  scopeEntriesFromDrafts: () => [],
}));

import type { HacklessAssessment } from '../../lib/api';
import { CommandCenterSection } from './CommandCenterSection';
import { BrainSection } from './BrainSection';
import { EnginesSection } from './EnginesSection';
import { OperationsSection } from './OperationsSection';
import { RemediationSection } from './RemediationSection';
import { ToolsSection } from './ToolsSection';
import { PluginsSection } from './PluginsSection';
import { EvidenceSection } from './EvidenceSection';

const assessmentId = 'bcf6a69e0f3a';

const sampleAssessment: HacklessAssessment = {
  id: assessmentId,
  created_at: 1766700000,
  phase: 'REPORT',
  target: 'http://127.0.0.1:8765/',
  status: 'completed',
  error: '',
  scope: {},
  findings: [
    {
      engine: 'web_api',
      title: 'Missing CSP header',
      severity: 'medium',
      target: 'http://127.0.0.1:8765/',
      evidence: 'Content-Security-Policy header absent in response',
      cwe: 'CWE-693',
      cve: '',
      remediation: 'Add a Content-Security-Policy header.',
      remediation_kind: 'header_add',
      remediation_payload: { header: 'Content-Security-Policy' },
      fingerprint: 'fp-1',
    },
    {
      engine: 'research',
      title: 'Review auth flow',
      severity: 'high',
      target: 'http://127.0.0.1:8765/',
      evidence: 'Manual review required for session handling',
      cwe: 'CWE-287',
      cve: '',
      remediation: 'Review the authentication flow manually.',
      remediation_kind: 'manual',
      remediation_payload: {},
      fingerprint: 'fp-2',
    },
  ],
  evidence: [
    {
      seq: 1,
      ts: 1766700001,
      engine: 'orchestrator',
      action: 'scope',
      target: 'http://127.0.0.1:8765/',
      detail: 'scope validated',
      finding_fp: '',
      prev_hash: '',
      record_hash: 'hash-1',
    },
    {
      seq: 2,
      ts: 1766700002,
      engine: 'web_api',
      action: 'probe',
      target: 'http://127.0.0.1:8765/',
      detail: 'CSP header absent',
      finding_fp: 'fp-1',
      prev_hash: 'hash-1',
      record_hash: 'hash-2',
    },
  ],
  phase_history: [{ phase: 'DISCOVER', ts: 1766700000 }],
  validation: { summary: '2 findings', evidence_chain_valid: true },
  remediation_plans: [
    {
      fingerprint: 'fp-1',
      kind: 'header_add',
      plan: 'Add CSP header',
      requires_backup: false,
    },
  ],
  remediation_log: [
    {
      action: 'plan',
      fingerprint: 'fp-1',
      kind: 'header_add',
      result: 'planned',
      at: 1766700003,
    },
  ],
  evidence_head: 'hash-2',
};

const summary = {
  id: assessmentId,
  status: 'completed',
  phase: 'REPORT',
  target: 'http://127.0.0.1:8765/',
  findings: 2,
  evidence: 2,
  error: '',
  created_at: 1766700000,
  updated_at: 1766700002,
  severity_counts: { critical: 0, high: 1, medium: 1, low: 0 },
  engines: ['web_api', 'research'],
  evidence_head: 'hash-2',
};

const baselineSummary = {
  ...summary,
  id: 'baseline0001',
  created_at: 1766600000,
  target: 'http://127.0.0.1:8765/',
};

beforeEach(() => {
  storeState.current = {
    target: 'http://127.0.0.1:8765/',
    workspaceRoot: '.',
    scopeEntries: [
      { id: 's1', kind: 'url_prefix', value: 'http://127.0.0.1:8765/', portsText: '' },
    ],
    ownerConfirmation: 'I own this lab',
    selectedEngineIds: ['web_api'],
    selectedAssessmentId: assessmentId,
    engines: [
      {
        id: 'web_api',
        kind: 'attack',
        title: 'Web API Engine',
        description: 'HTTP checks',
        permissions: ['network.active', 'tools.execute'],
        phase_hook: 'DISCOVER',
        tools: [{ name: 'curl', available: true }],
      },
      {
        id: 'research',
        kind: 'intelligence',
        title: 'Research Engine',
        description: 'Manual research',
        permissions: ['network.passive'],
        tools: [],
      },
    ],
    enginesLoading: false,
    enginesError: '',
    assessments: [summary, baselineSummary],
    assessmentsLoading: false,
    assessmentsError: '',
    assessment: sampleAssessment,
    assessmentLoading: false,
    assessmentError: '',
    validation: {
      active: true,
      permissions: ['network.active', 'tools.execute'],
      entries: [{ kind: 'url_prefix', value: 'http://127.0.0.1:8765/' }],
      entries_error: '',
      warnings: [],
      target: 'http://127.0.0.1:8765/',
      target_kind: 'url',
      target_ok: true,
      target_reason: '',
    },
    validationLoading: false,
    validationError: '',
    brainMessages: [],
    loadEngines: vi.fn(),
    loadAssessments: vi.fn(),
    selectAssessment: vi.fn(),
    refreshSelectedAssessment: vi.fn(),
    validateScope: vi.fn(),
    setTarget: vi.fn(),
    setWorkspaceRoot: vi.fn(),
    addScopeEntry: vi.fn(),
    updateScopeEntry: vi.fn(),
    removeScopeEntry: vi.fn(),
    setOwnerConfirmation: vi.fn(),
    setSelectedEngineIds: vi.fn(),
    addBrainMessage: vi.fn(),
    clearBrainMessages: vi.fn(),
    upsertAssessmentSummary: vi.fn(),
  };
});

function renderInRouter(element: ReactNode): string {
  return renderToStaticMarkup(<MemoryRouter>{element}</MemoryRouter>);
}

describe('HACKLESS sections', () => {
  it('renders all A-H section headers', () => {
    const cases: Array<[string, ReactNode]> = [
      ['HACKLESS Command Center', <CommandCenterSection />],
      ['AI Security Brain', <BrainSection />],
      ['Security Engines', <EnginesSection />],
      ['Security Operations', <OperationsSection />],
      ['Remediation Center', <RemediationSection />],
      ['Security Tools Center', <ToolsSection />],
      ['Plugin Center', <PluginsSection />],
      ['Evidence &amp; Reports', <EvidenceSection />],
    ];
    for (const [expected, element] of cases) {
      expect(renderInRouter(element)).toContain(expected);
    }
  });

  it('renders real assessment findings, evidence and report actions in EvidenceSection', () => {
    const html = renderInRouter(<EvidenceSection />);
    expect(html).toContain(assessmentId);
    expect(html).toContain('Missing CSP header');
    expect(html).toContain('Review auth flow');
    expect(html).toContain('Evidence trail');
    expect(html).toContain('hash-2');
    expect(html).toContain('evidence chain');
    expect(html).toContain('Preview Markdown');
    expect(html).toContain('Download .md');
    expect(html).toContain('Download .json');
    expect(html).toContain('Copy JSON');
    expect(html).toContain('Compare by fingerprint');
    expect(html).toContain('baseline0001');
  });

  it('renders owner confirmation, scope validation and engine permissions in OperationsSection', () => {
    const html = renderInRouter(<OperationsSection />);
    expect(html).toContain('Security Operations');
    expect(html).toContain('Owner confirmation');
    expect(html).toContain('Owner confirmation (majburiy, saqlanmaydi)');
    expect(html).toContain('scope active');
    expect(html).toContain('target in scope');
    expect(html).toContain('network.active');
    expect(html).toContain('tools.execute');
    expect(html).toContain('Web API Engine');
    expect(html).toContain('scope permission’lari yetarli');
  });

  it('renders approval-gated remediation findings and audit data in RemediationSection', () => {
    const html = renderInRouter(<RemediationSection />);
    expect(html).toContain('Remediation Center');
    expect(html).toContain('Missing CSP header');
    expect(html).toContain('Review auth flow');
    expect(html).toContain('header_add');
    expect(html).toContain('manual only');
    expect(html).toContain('Remediation plans');
    expect(html).toContain('Add CSP header');
    expect(html).toContain('Remediation log');
    expect(html).toContain('Plan');
    expect(html).toContain('Approve');
    expect(html).toContain('Apply');
    expect(html).toContain('Verify');
    expect(html).toContain('Rollback');
  });

  it('shows the honest empty state when no assessment is selected for evidence', () => {
    storeState.current = {
      ...storeState.current,
      selectedAssessmentId: '',
      assessment: null,
      assessmentLoading: false,
    };
    const html = renderInRouter(<EvidenceSection />);
    expect(html).toContain('Evidence ko‘rish uchun assessment tanlang');
    expect(html).toContain('New assessment');
  });
});
