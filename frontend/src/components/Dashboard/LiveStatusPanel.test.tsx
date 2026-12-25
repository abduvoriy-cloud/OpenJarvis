import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  fetchLiveStatus: vi.fn(),
}));

vi.mock('../../lib/api', () => ({
  fetchLiveStatus: mocks.fetchLiveStatus,
}));

import { LiveStatusView } from './LiveStatusPanel';
import type { LiveStatus } from '../../lib/api';

function sampleStatus(): LiveStatus {
  return {
    generated_at: 1766700000,
    system: {
      cpu: {
        percent: 37.2,
        count: 12,
        brand: 'Intel Test CPU',
        platform: 'windows',
      },
      memory: { percent: 48.4, used_gb: 7.6, total_gb: 15.7 },
      gpu: {
        vendor: 'nvidia',
        name: 'NVIDIA GeForce RTX 2050',
        vram_gb: 4.0,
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
          { key: 'capture', label: 'Microphone capture', ready: true },
          { key: 'stt', label: 'Speech to text', ready: true },
          { key: 'tts', label: 'Text to speech (local)', ready: true },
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
      total: 5,
      connected: 4,
      items: [
        { connector_id: 'weather', display_name: 'Weather', auth_type: 'none', connected: true, chunks: 2 },
        { connector_id: 'news_rss', display_name: 'News RSS', auth_type: 'none', connected: true, chunks: 15 },
        { connector_id: 'gmail', display_name: 'Gmail', auth_type: 'oauth', connected: true, chunks: 0 },
        { connector_id: 'github_notifications', display_name: 'GitHub Notifications', auth_type: 'token', connected: true, chunks: 3 },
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
  };
}

describe('LiveStatusView', () => {
  beforeEach(() => {
    mocks.fetchLiveStatus.mockReset();
  });

  it('shows the connecting state before the first snapshot arrives', () => {
    const html = renderToStaticMarkup(<LiveStatusView status={null} error={null} />);
    expect(html).toContain('Live Status');
    expect(html).toContain('Connecting to local runtime');
  });

  it('shows the request error when no snapshot has loaded', () => {
    const html = renderToStaticMarkup(
      <LiveStatusView status={null} error="Failed to fetch live status: 500" />,
    );
    expect(html).toContain('Live status unavailable');
    expect(html).toContain('Failed to fetch live status: 500');
  });

  it('renders live system, microphone, integration and job values', () => {
    const html = renderToStaticMarkup(<LiveStatusView status={sampleStatus()} error={null} />);

    // System
    expect(html).toContain('Intel Test CPU');
    expect(html).toContain('37%');
    expect(html).toContain('48%');
    expect(html).toContain('7.6 / 15.7 GB');
    expect(html).toContain('NVIDIA GeForce RTX 2050');
    expect(html).toContain('12%');
    expect(html).toContain('64°C');
    expect(html).toContain('134 / 4096 MB');
    expect(html).toContain('6.6 W');
    expect(html).toContain('compute 8.6');

    // Microphone & voice
    expect(html).toContain('Microphone Array');
    expect(html).toContain('48000 Hz');
    expect(html).toContain('READY');
    expect(html).toContain('listening for wake word');
    expect(html).toContain('Microphone capture');
    expect(html).toContain('Voice pipeline');
    expect(html).toContain('faster-whisper');
    expect(html).toContain('piper');
    expect(html).toContain('uz_UZ-cv30fd02-medium');

    // Integrations
    expect(html).toContain('4/5 connected');
    expect(html).toContain('GitHub Notifications');
    expect(html).toContain('15 chunks');

    // Jobs
    expect(html).toContain('2 active');
    expect(html).toContain('3 total');
    expect(html).toContain('Generate my morning digest');
    expect(html).toContain('digest');
    expect(html).toContain('1 running / 2');
    expect(html).toContain('Researcher');
  });

  it('renders unavailable data honestly instead of inventing values', () => {
    const status = sampleStatus();
    status.system.gpu = {
      vendor: 'nvidia',
      name: 'NVIDIA GeForce RTX 2050',
      vram_gb: 4.0,
      compute_capability: '8.6',
      count: 1,
      live: false,
      utilization_percent: null,
      memory_used_mb: null,
      memory_total_mb: null,
      temperature_c: null,
      power_w: null,
      reason: 'no NVIDIA GPU visible',
    };
    status.system.cpu.percent = null;
    status.system.memory.percent = null;
    status.system.error = 'hardware detection: boom';
    status.microphone.input = {
      index: null,
      name: '',
      resolved: false,
      error: 'PortAudio not available',
    };
    status.microphone.voice = {
      ready: false,
      capabilities: [
        {
          key: 'capture',
          label: 'Microphone capture',
          ready: false,
          reason: 'missing sounddevice',
          missing_packages: ['sounddevice'],
        },
      ],
    };
    status.speech.tts.available = false;
    status.integrations.error = 'catalog unavailable';
    status.jobs.scheduler.error = 'db locked';
    status.jobs.agents.error = 'agent db broken';

    const html = renderToStaticMarkup(<LiveStatusView status={status} error={null} />);

    expect(html).toContain('unavailable');
    expect(html).toContain('no NVIDIA GPU visible');
    expect(html).not.toContain('°C');
    expect(html).not.toContain('VRAM');
    expect(html).toContain('hardware detection: boom');
    expect(html).toContain('PortAudio not available');
    expect(html).toContain('incomplete');
    expect(html).toContain('missing sounddevice');
    expect(html).toContain('catalog unavailable');
    expect(html).toContain('db locked');
    expect(html).toContain('agent db broken');
  });

  it('keeps showing the last snapshot with a stale marker on poll errors', () => {
    const html = renderToStaticMarkup(
      <LiveStatusView status={sampleStatus()} error="Failed to fetch live status: 503" />,
    );
    expect(html).toContain('stale');
    expect(html).toContain('Failed to fetch live status: 503');
    expect(html).toContain('NVIDIA GeForce RTX 2050');
  });
});
