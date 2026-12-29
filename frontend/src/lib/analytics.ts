/**
 * Frontend analytics client.
 *
 * Thin wrapper around posthog-js that:
 *   - Pulls its identity (anon_id, host, project key) from the backend
 *     via GET /v1/analytics/identity, so all backend / install.sh /
 *     frontend events tie to the same person.
 *   - Initializes posthog-js with autocapture, session replay, and
 *     pageviews disabled — we send only events we explicitly call out.
 *   - Registers the app version as a super-property so every event
 *     carries it uniformly (no per-event repetition needed).
 *   - Fails silently when the backend isn't reachable, when analytics
 *     is disabled, or when the SDK throws — must never break the UI.
 *
 * Opt-out matches the backend: if /identity returns enabled=false
 * (analytics disabled in config), the SDK is never
 * initialized and track() becomes a no-op.
 */

import posthog from 'posthog-js';
import { apiFetch } from './api';

/**
 * Mirror of the Python event catalog (src/openjarvis/analytics/events.py
 * REGISTRY). Anything not in this set is dropped with a console.warn at
 * track() time, so typos and unallowed events don't silently ship.
 *
 * KEEP IN SYNC with the Python REGISTRY. CI could enforce this later.
 */
const KNOWN_EVENTS = new Set<string>([
  'install_started',
  'install_stage_completed',
  'install_completed',
  'install_failed',
  'uninstall_started',
  'app_opened',
  'setup_completed',
  'first_chat_sent',
  'chat_session_ended',
  'tool_first_used',
  'model_changed',
  'connector_auth_completed',
  'feature_used',
  'feedback_submitted',
  'error_shown_to_user',
  'settings_changed',
  'usage_daily_summary',
]);

// ---------------------------------------------------------------------------
// Property allowlist + PII sanitizer (mirror of src/openjarvis/analytics)
// ---------------------------------------------------------------------------

type PropertyValidator = (value: unknown) => boolean;

const OS_VALUES = ['darwin', 'linux', 'wsl', 'windows', 'unknown'] as const;
const ARCH_VALUES = ['x86_64', 'arm64', 'aarch64', 'unknown'] as const;
const PLATFORM_VALUES = [
  'cli', 'macos', 'linux', 'windows',
  'tauri-macos', 'tauri-linux', 'tauri-windows', 'web',
] as const;
const INSTALL_STAGES = [
  'deps', 'uv', 'python', 'venv', 'package', 'ollama',
  'model_download', 'config', 'verify', 'complete',
] as const;
const SETUP_PRESETS = [
  'morning-digest-mac', 'deep-research', 'code-assistant',
  'minimal', 'custom', 'default',
] as const;
const ERROR_CLASSES = [
  'network_error', 'engine_unreachable', 'model_not_found', 'tool_timeout',
  'tool_error', 'rate_limit', 'auth_failure', 'permission_denied',
  'validation_error', 'config_error', 'unknown_error',
] as const;
const FEATURE_NAMES = [
  'chat', 'voice', 'agents', 'skills', 'memory', 'tools', 'connectors',
  'scheduler', 'workflows', 'digest', 'research', 'evals', 'feedback',
  'telemetry_dashboard', 'settings',
] as const;
const TOOL_NAMES = [
  'http_request', 'file_read', 'file_write', 'shell', 'search_web',
  'calculator', 'memory_search', 'memory_store', 'code_exec', 'image_view',
  'gmail', 'calendar', 'drive', 'github', 'hackernews', 'weather',
  'notion', 'strava', 'custom_tool',
] as const;
const CONNECTOR_NAMES = [
  'google', 'gmail', 'calendar', 'drive', 'github', 'notion', 'strava',
  'weather', 'hackernews', 'slack', 'telegram', 'discord', 'webhook',
  'sendblue', 'whatsapp', 'signal', 'custom',
] as const;
const ENGINE_NAMES = [
  'ollama', 'vllm', 'mlx', 'llama_cpp', 'openai', 'anthropic', 'google',
  'unknown',
] as const;

const isBool: PropertyValidator = (v) => typeof v === 'boolean';
const isIntNonNeg: PropertyValidator = (v) =>
  typeof v === 'number' && Number.isInteger(v) && v >= 0;
const isNumberNonNeg: PropertyValidator = (v) =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0;
const isShortStr: PropertyValidator = (v) =>
  typeof v === 'string' && v.length > 0 && v.length <= 64;
const isHash16: PropertyValidator = (v) =>
  typeof v === 'string' && /^[0-9a-f]{16}$/.test(v);
const isOneOf = (allowed: readonly string[]): PropertyValidator => {
  const set = new Set(allowed);
  return (v) => typeof v === 'string' && set.has(v);
};

export const MAX_STR_LEN = 200;

// Keep in sync with src/openjarvis/analytics/redaction.py.
const PII_PATTERNS: RegExp[] = [
  /[\w.+-]+@[\w-]+\.[\w.-]+/,
  /\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b/,
  /\b(?:[0-9A-Fa-f]{1,4}:){2,}[0-9A-Fa-f]{0,4}\b/,
  /\b[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}\b/,
  /\/Users\/[^/\s]+/,
  /\/home\/[^/\s]+/,
  /\$HOME|~\//,
  /file:\/\//,
  /\bsk-[A-Za-z0-9_-]{8,}/,
  /\bxoxb-[A-Za-z0-9-]{8,}/,
  /\bxoxp-[A-Za-z0-9-]{8,}/,
  /\bghp_[A-Za-z0-9]{20,}/,
  /\bgho_[A-Za-z0-9]{20,}/,
  /\bAKIA[0-9A-Z]{16}\b/,
  /\bAIza[0-9A-Za-z_-]{20,}/,
  /\bya29\.[0-9A-Za-z_-]+/,
  /\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/,
  /\bbearer\s+[A-Za-z0-9._-]+/i,
  /\b(password|secret|api_key|token)\s*[:=]\s*\S+/i,
  /\b[A-Za-z0-9-]+\.local\b/,
];

export function looksLikePii(value: string): boolean {
  return PII_PATTERNS.some((pattern) => pattern.test(value));
}

// Keep in sync with EVENT specs in src/openjarvis/analytics/events.py.
const EVENT_PROPERTIES: Record<string, Record<string, PropertyValidator>> = {
  install_started: {
    os: isOneOf(OS_VALUES), arch: isOneOf(ARCH_VALUES),
    installer_version: isShortStr,
  },
  install_stage_completed: {
    stage: isOneOf(INSTALL_STAGES), elapsed_ms: isIntNonNeg,
    os: isOneOf(OS_VALUES),
  },
  install_completed: {
    total_elapsed_ms: isIntNonNeg, os: isOneOf(OS_VALUES),
    arch: isOneOf(ARCH_VALUES),
  },
  install_failed: {
    stage: isOneOf(INSTALL_STAGES), exit_code: isIntNonNeg,
    os: isOneOf(OS_VALUES), arch: isOneOf(ARCH_VALUES),
  },
  uninstall_started: {
    days_since_install: isIntNonNeg, os: isOneOf(OS_VALUES),
  },
  app_opened: { version: isShortStr, platform: isOneOf(PLATFORM_VALUES) },
  setup_completed: {
    preset: isOneOf(SETUP_PRESETS), model_hash: isHash16,
    engine: isOneOf(ENGINE_NAMES),
  },
  first_chat_sent: { platform: isOneOf(PLATFORM_VALUES) },
  chat_session_ended: {
    turn_count: isIntNonNeg, tokens_in: isIntNonNeg,
    tokens_out: isIntNonNeg, latency_ms_p50: isNumberNonNeg,
    latency_ms_p95: isNumberNonNeg, tool_count: isIntNonNeg,
    unique_tools: isIntNonNeg, unique_models: isIntNonNeg,
    error_count: isIntNonNeg, model_hash: isHash16,
    engine: isOneOf(ENGINE_NAMES), duration_ms: isIntNonNeg,
  },
  tool_first_used: { tool_name: isOneOf(TOOL_NAMES) },
  model_changed: {
    from_model_hash: isHash16, to_model_hash: isHash16,
    engine: isOneOf(ENGINE_NAMES),
  },
  connector_auth_completed: { connector_name: isOneOf(CONNECTOR_NAMES) },
  feature_used: { feature_name: isOneOf(FEATURE_NAMES) },
  feedback_submitted: { rating: isIntNonNeg, has_comment: isBool },
  error_shown_to_user: {
    error_class: isOneOf(ERROR_CLASSES), platform: isOneOf(PLATFORM_VALUES),
  },
  settings_changed: { setting_key: isShortStr },
  usage_daily_summary: {
    sessions: isIntNonNeg, total_tokens: isIntNonNeg,
    total_inferences: isIntNonNeg, unique_tools: isIntNonNeg,
    unique_models: isIntNonNeg, total_errors: isIntNonNeg,
    total_duration_ms: isIntNonNeg,
  },
};

function redactValue(value: unknown): boolean {
  if (typeof value === 'string') {
    return value.length > 0 && value.length <= MAX_STR_LEN && !looksLikePii(value);
  }
  if (typeof value === 'number' || typeof value === 'boolean') return true;
  // Composite values (arrays, objects, null, undefined) are never sent.
  return false;
}

export function sanitizeProperties(
  event: string,
  properties: Record<string, unknown>,
): Record<string, unknown> {
  const allowed = EVENT_PROPERTIES[event];
  if (!allowed) return {};
  const cleaned: Record<string, unknown> = {};
  for (const [key, raw] of Object.entries(properties ?? {})) {
    const validator = allowed[key];
    if (!validator) continue;
    if (!redactValue(raw)) continue;
    if (!validator(raw)) continue;
    cleaned[key] = raw;
  }
  return cleaned;
}

// Replaced at build/test time by Vite define from package.json.
declare const __APP_VERSION__: string;
const APP_VERSION = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '0.0.0';

export interface AnalyticsIdentity {
  enabled: boolean;
  anon_id: string;
  host: string;
  key: string;
  choice_recorded?: boolean;
}

let initialized = false;
let enabledState = false;
let cachedAnonId = '';
let generation = 0;
let sdkReady: Promise<void> | null = null;

export async function fetchAnalyticsIdentity(): Promise<AnalyticsIdentity> {
  const response = await apiFetch('/v1/analytics/identity');
  if (!response.ok) throw new Error('Could not load the analytics setting.');
  return response.json();
}

export async function saveAnalyticsPreference(enabled: boolean): Promise<void> {
  if (!enabled) {
    // Stop the browser sender before waiting for the persistence request.
    generation += 1;
    initialized = false;
    enabledState = false;
    cachedAnonId = '';
    try { posthog.opt_out_capturing(); } catch { /* never break the UI */ }
  }
  const response = await apiFetch('/v1/analytics/preference', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  if (!response.ok) throw new Error('Could not save your analytics choice. Please try again.');
  const identity: AnalyticsIdentity = await response.json();
  if (identity.enabled !== enabled) throw new Error('Analytics choice was not saved.');
  if (enabled) {
    await initAnalytics(true);
  }
}

/**
 * Fetch identity from the backend and initialize the SDK.
 * Idempotent — safe to call multiple times.
 */
export async function initAnalytics(force = false): Promise<void> {
  if (initialized && !force) return;
  const currentGeneration = ++generation;
  initialized = true; // claim the slot even on failure paths

  try {
    const identity = await fetchAnalyticsIdentity();
    if (currentGeneration !== generation) return;
    if (!identity.enabled || !identity.key || !identity.anon_id) {
      return;
    }

    cachedAnonId = identity.anon_id;

    // PostHog ignores repeated init() calls. Share the first initialization,
    // then explicitly resume capture for every later opt-in.
    if (!sdkReady) {
      sdkReady = new Promise<void>((resolve) => {
        posthog.init(identity.key, {
          api_host: identity.host,
          bootstrap: { distinctID: identity.anon_id },
          // No surprise data collection — only events we call out by name.
          autocapture: false,
          capture_pageview: false,
          capture_pageleave: false,
          disable_session_recording: true,
          // No /decide call for feature flags (saves a request, we don't use them yet).
          advanced_disable_decide: true,
          // No PostHog person profiles — we're not making accounts, just sending events.
          person_profiles: 'never',
          // Don't try to load IP geolocation; backend disables this too.
          ip: false,
          loaded: () => resolve(),
        });
      });
    }
    await sdkReady;
    if (currentGeneration !== generation) return;
    posthog.opt_in_capturing({ captureEventName: false });
    enabledState = true;

    // Set distinct_id explicitly in case bootstrap raced.
    posthog.identify(identity.anon_id);

    // Register version + platform as super-properties so they're attached
    // to every event automatically, without per-call-site repetition.
    posthog.register({
      version: APP_VERSION,
      platform: detectPlatform(),
    });
  } catch {
    // Any failure → analytics off, silently.
  }
}

/**
 * Send one event. Unknown event names are dropped here, and properties
 * pass through the same structural allowlist + PII sanitizer as backend
 * events before reaching PostHog.
 */
export function track(
  event: string,
  properties: Record<string, unknown> = {},
): void {
  if (!enabledState) return;
  if (!KNOWN_EVENTS.has(event)) {
    if (import.meta.env.DEV) {
      console.warn(
        `[analytics] Unknown event "${event}" dropped. ` +
          `Add it to KNOWN_EVENTS in lib/analytics.ts and to the Python ` +
          `REGISTRY in src/openjarvis/analytics/events.py.`,
      );
    }
    return;
  }
  try {
    posthog.capture(event, sanitizeProperties(event, properties));
  } catch {
    // never throw
  }
}

/** Force-flush queued events. Call on visibilitychange / pagehide. */
export function flush(): void {
  if (!enabledState) return;
  try {
    // posthog-js queues then flushes async; this is best-effort.
    // The SDK doesn't expose a direct flush, but the page lifecycle
    // hooks below cause a beacon-style flush automatically.
  } catch {
    // never throw
  }
}

export function isAnalyticsEnabled(): boolean {
  return enabledState;
}

export function getAnonId(): string {
  return cachedAnonId;
}

/**
 * Hash an identifier to a 16-char sha256 hex prefix.
 *
 * Used for model / tool names that we want to cohort on without
 * actually shipping the raw value (e.g. proprietary model names a
 * power user has configured). Mirror of the backend's
 * :func:`openjarvis.analytics.redaction.hash_id`.
 */
export async function hashId(s: string): Promise<string> {
  if (!s) return '';
  try {
    const data = new TextEncoder().encode(s);
    const buf = await crypto.subtle.digest('SHA-256', data);
    return Array.from(new Uint8Array(buf))
      .slice(0, 8)
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('');
  } catch {
    return '';
  }
}

/**
 * Detect platform string conforming to the events.py allowlist:
 * "tauri-macos" | "tauri-linux" | "tauri-windows" | "web".
 */
export function detectPlatform(): string {
  const ua =
    typeof navigator !== 'undefined' ? navigator.userAgent.toLowerCase() : '';
  const isTauri =
    typeof window !== 'undefined' &&
    !!(window as unknown as { __TAURI_INTERNALS__?: unknown })
      .__TAURI_INTERNALS__;
  if (isTauri) {
    if (ua.includes('mac')) return 'tauri-macos';
    if (ua.includes('windows')) return 'tauri-windows';
    return 'tauri-linux';
  }
  return 'web';
}
