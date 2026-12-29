import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('../lib/api', () => ({}));
vi.mock('../lib/connectors-api', () => ({}));

import { ControlCenterView, stateColor } from './ControlCenterPage';
import type { ControlCenterData, ControlCenterSection } from './ControlCenterPage';

function sampleData(): ControlCenterData {
  return {
    liveStatus: {
      data: {
        generated_at: 1766700000,
        system: {
          cpu: { percent: 37.2, count: 12, brand: 'Intel Test CPU', platform: 'windows' },
          memory: { percent: 48.4, used_gb: 7.6, total_gb: 15.7 },
          gpu: {
            vendor: 'nvidia',
            name: 'NVIDIA GeForce RTX 2050',
            vram_gb: 4,
            compute_capability: '8.6',
            count: 1,
            live: true,
            utilization_percent: 12.4,
            memory_used_mb: 134,
            memory_total_mb: 4096,
            temperature_c: 64,
            power_w: 6.6,
            reason: '',
          },
          error: null,
        },
        microphone: {
          input: {
            index: 3,
            name: 'Microphone Array',
            default_samplerate: 48000,
            max_input_channels: 2,
            supports_target_format: true,
            resolved: true,
            error: '',
            resolved_sample_rate: 48000,
            resolved_channels: 1,
            unavailable: false,
          },
          guard_owner: null,
          guard_held: false,
          wake: { state: 'READY', reason: 'listening for wake word' },
          voice: {
            ready: true,
            capabilities: [
              { key: 'wake', label: 'Wake word', ready: true },
              { key: 'stt', label: 'Speech to text', ready: true },
            ],
          },
          error: null,
        },
        speech: {
          stt: { backend: 'faster-whisper', model: 'small', language: 'uz' },
          tts: {
            backend: 'piper',
            configured_voice_id: 'uz_UZ-cv30fd02-medium',
            available: true,
            active_backend: 'piper',
            default_voice: 'uz_UZ-cv30fd02-medium',
            reason: '',
          },
        },
        integrations: {
          total: 2,
          connected: 1,
          items: [
            { connector_id: 'gmail', display_name: 'Gmail', auth_type: 'oauth', connected: true, chunks: 4 },
            { connector_id: 'slack', display_name: 'Slack', auth_type: 'oauth', connected: false, chunks: 0 },
          ],
          error: null,
        },
        jobs: {
          scheduler: {
            total: 3,
            active: 2,
            paused: 0,
            completed: 0,
            cancelled: 1,
            upcoming: [
              {
                id: 'b1fa44f6',
                prompt: 'Generate my morning digest',
                schedule_type: 'cron',
                schedule_value: '0 5 * * *',
                next_run: '2026-12-26T00:00:00+00:00',
                agent: 'morning_digest',
                kind: 'digest',
              },
            ],
            error: null,
          },
          agents: { total: 2, running: 1, names: ['Researcher'], error: null },
        },
      },
      error: null,
    },
    runtimeStatus: {
      data: {
        schema_version: 1,
        generated_at: 1766700000,
        publisher_enabled: true,
        overall: 'DEGRADED',
        summary: { READY: 3, STANDBY: 0, DEGRADED: 1, FAILED: 0, UNKNOWN: 3 },
        components: [
          { name: 'api', state: 'READY', reason: 'server is responding', updated_at: 1766700000, ttl: 30, age_seconds: 0.2, stale: false, details: {} },
          { name: 'browser', state: 'DEGRADED', reason: 'playwright browser missing', updated_at: 1766700000, ttl: 120, age_seconds: 1.1, stale: false, details: { engine: 'chromium' } },
          { name: 'vision', state: 'READY', reason: 'OCR languages: eng, uzb', updated_at: 1766700000, ttl: 120, age_seconds: 2.5, stale: false, details: { ocr_languages: 'eng, uzb' } },
          { name: 'wake', state: 'UNKNOWN', reason: 'no heartbeat observed', updated_at: null, ttl: 120, age_seconds: null, stale: true, details: {} },
        ],
      },
      error: null,
    },
    tools: {
      data: [
        { name: 'desktop_click', description: 'Click a desktop coordinate', category: 'desktop', source: 'tool', requires_credentials: false, credential_keys: [], configured: true },
        { name: 'desktop_screen', description: 'Capture desktop screen', category: 'desktop', source: 'tool', requires_credentials: false, credential_keys: [], configured: true },
        { name: 'desktop_type', description: 'Type text with keyboard', category: 'desktop', source: 'tool', requires_credentials: false, credential_keys: [], configured: false },
        { name: 'vision_screen', description: 'Understand screen with local VLM', category: 'vision', source: 'tool', requires_credentials: false, credential_keys: [], configured: true },
        { name: 'browser', description: 'Web browser automation', category: 'browser', source: 'tool', requires_credentials: false, credential_keys: [], configured: true },
        { name: 'web_search', description: 'Search the web', category: 'web', source: 'tool', requires_credentials: true, credential_keys: ['SEARCH_API_KEY'], configured: false },
      ],
      error: null,
    },
    connectors: {
      data: [
        { connector_id: 'gmail', display_name: 'Gmail', auth_type: 'oauth', connected: true, chunks: 4 },
        { connector_id: 'slack', display_name: 'Slack', auth_type: 'oauth', connected: false, chunks: 0 },
      ],
      error: null,
    },
    channelStatus: {
      data: {
        status: 'connected',
        adapters: [{ name: 'telegram', status: 'connected', reason: '' }],
      },
      error: null,
    },
    approvals: {
      data: [
        { id: 'a1', action_type: 'send_email', description: 'Send weekly report', payload: {}, permission_key: 'email.send', tier: 'medium', status: 'pending', created_at: '2026-12-29T10:00:00Z', expires_at: '2026-12-29T11:00:00Z' },
      ],
      error: null,
    },
    securityScan: {
      data: {
        has_warnings: true,
        has_failures: false,
        findings: [
          { name: 'file_permissions', status: 'warn', message: 'config readable by other users', platform: 'windows' },
          { name: 'encryption', status: 'pass', message: 'db encrypted', platform: 'windows' },
        ],
      },
      error: null,
    },
    hudMode: { data: { mode: 'full' }, error: null },
    hudVoice: { data: { backend: 'piper', voice_id: 'uz_UZ-cv30fd02-medium', label: 'Piper Uzbek' }, error: null },
    traces: {
      data: [
        { id: 'trace-1', created_at: '2026-12-29T10:00:00Z', duration_ms: 1234, steps: [{ step_type: 'browser_navigate' }, { step_type: 'llm_call' }] },
        { id: 'trace-2', created_at: '2026-12-29T10:05:00Z', duration_ms: 50, steps: [{ step_type: 'llm_call' }] },
      ],
      error: null,
    },
    agentsHealth: { data: { total: 2, by_status: { running: 1, error: 1 } }, error: null },
    errorAgents: {
      data: [
        { id: 'agent-1', name: 'Broken Agent', status: 'error', agent_type: 'assistant', config: {}, summary_memory: '', created_at: 0, updated_at: 0 },
      ],
      error: null,
    },
  };
}

function render(section: ControlCenterSection, data = sampleData()): string {
  return renderToStaticMarkup(
    <ControlCenterView section={section} data={data} onSelect={() => {}} updatedAt={1766700000000} />,
  );
}

describe('ControlCenterView', () => {
  it('renders all nine backend-connected sections as tabs', () => {
    const html = render('system');
    for (const label of [
      'System Monitoring',
      'Voice Control',
      'Computer Control',
      'Vision Center',
      'Browser &amp; Research',
      'Task Manager',
      'Integrations',
      'Security Center',
      'Activity History',
    ]) {
      expect(html).toContain(label);
    }
  });

  it('shows runtime components and host telemetry in System Monitoring', () => {
    const html = render('system');
    expect(html).toContain('DEGRADED');
    expect(html).toContain('READY: 3');
    expect(html).toContain('playwright browser missing');
    expect(html).toContain('Intel Test CPU');
    expect(html).toContain('37%');
    expect(html).toContain('7.6 / 15.7 GB');
    expect(html).not.toContain('Temperature');
  });

  it('shows voice state, capabilities and HUD values in Voice Control', () => {
    const html = render('voice');
    expect(html).toContain('Microphone Array');
    expect(html).toContain('READY');
    expect(html).toContain('listening for wake word');
    expect(html).toContain('Wake word');
    expect(html).toContain('faster-whisper');
    expect(html).toContain('uz_UZ-cv30fd02-medium');
    expect(html).toContain('full');
    expect(html).toContain('Piper Uzbek');
    expect(html).toContain('UNKNOWN');
    expect(html).toContain('no heartbeat observed');
  });

  it('shows desktop tools, unconfigured flags and pending approvals in Computer Control', () => {
    const html = render('computer');
    expect(html).toContain('desktop_click');
    expect(html).toContain('desktop_type');
    expect(html).toContain('needs setup');
    expect(html).toContain('1 pending');
    expect(html).toContain('Send weekly report');
    expect(html).toContain('medium');
    expect(html).not.toContain('vision_screen');
  });

  it('shows vision component and vision tools only in Vision Center', () => {
    const html = render('vision');
    expect(html).toContain('OCR languages: eng, uzb');
    expect(html).toContain('vision_screen');
    expect(html).toContain('Understand screen with local VLM');
    expect(html).not.toContain('desktop_click');
  });

  it('shows browser status, browser tools and filtered browser traces', () => {
    const html = render('research');
    expect(html).toContain('playwright browser missing');
    expect(html).toContain('Web browser automation');
    expect(html).toContain('needs setup');
    expect(html).toContain('trace-1');
    expect(html).toContain('browser_navigate');
    expect(html).not.toContain('trace-2');
  });

  it('shows scheduler jobs, agents health and error agents in Task Manager', () => {
    const html = render('tasks');
    expect(html).toContain('2 active');
    expect(html).toContain('Generate my morning digest');
    expect(html).toContain('1 running / 2 managed');
    expect(html).toContain('running: 1');
    expect(html).toContain('error: 1');
    expect(html).toContain('Broken Agent');
  });

  it('shows connectors, channel adapters and live integration counts', () => {
    const html = render('integrations');
    expect(html).toContain('1/2 connected');
    expect(html).toContain('Gmail');
    expect(html).toContain('gmail · oauth · connected');
    expect(html).toContain('1/2 connected');
    expect(html).toContain('telegram');
    expect(html).toContain('connected');
  });

  it('shows security findings, approvals and degraded components', () => {
    const html = render('security');
    expect(html).toContain('DEGRADED');
    expect(html).toContain('file_permissions');
    expect(html).toContain('config readable by other users');
    expect(html).toContain('1 action awaiting decision');
    expect(html).toContain('browser');
  });

  it('shows all traces in Activity History', () => {
    const html = render('activity');
    expect(html).toContain('trace-1');
    expect(html).toContain('trace-2');
    expect(html).toContain('2 traces');
    expect(html).toContain('browser_navigate');
  });

  it('renders honest empty and error states instead of fake data', () => {
    const data = sampleData();
    data.liveStatus = { data: null, error: 'live status 500' };
    data.runtimeStatus = { data: null, error: 'status unavailable' };
    data.tools = { data: [], error: 'tools 500' };
    data.connectors = { data: [], error: null };
    data.channelStatus = { data: { status: 'not_configured', adapters: [] }, error: null };
    data.approvals = { data: [], error: null };
    data.securityScan = { data: { has_warnings: false, has_failures: false, findings: [] }, error: null };
    data.traces = { data: [], error: null };
    data.agentsHealth = { data: { total: 0, by_status: {} }, error: null };
    data.errorAgents = { data: [], error: null };

    const systemHtml = render('system', data);
    expect(systemHtml).toContain('status unavailable');
    expect(systemHtml).toContain('live status 500');
    expect(systemHtml).not.toContain('Intel Test CPU');

    const computerHtml = render('computer', data);
    expect(computerHtml).toContain('tools 500');
    expect(computerHtml).toContain('No pending approvals');

    const activityHtml = render('activity', data);
    expect(activityHtml).toContain('No traces recorded yet');

    const integrationsHtml = render('integrations', data);
    expect(integrationsHtml).toContain('No connectors registered');
    expect(integrationsHtml).toContain('No channel adapters are configured');
    expect(integrationsHtml).toContain('not_configured');

    const visionHtml = render('vision', data);
    expect(visionHtml).toContain('status unavailable');
  });

  it('maps runtime states to semantic colors without inventing readiness', () => {
    expect(stateColor('READY')).toBe('var(--color-success)');
    expect(stateColor('DEGRADED')).toBe('var(--color-warning)');
    expect(stateColor('FAILED')).toBe('var(--color-error)');
    expect(stateColor('UNKNOWN')).toBe('var(--color-text-tertiary)');
    expect(stateColor(undefined)).toBe('var(--color-text-tertiary)');
  });
});