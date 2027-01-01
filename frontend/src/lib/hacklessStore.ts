import { create } from 'zustand';
import {
  fetchHacklessAssessment,
  fetchHacklessAssessments,
  fetchHacklessEngines,
  validateHacklessScope,
  type HacklessAssessment,
  type HacklessAssessmentSummary,
  type HacklessEngine,
  type HacklessScopeEntry,
  type HacklessScopeValidation,
} from './api';

const STORAGE_KEY = 'openjarvis-hackless-workspace';

export interface ScopeEntryDraft {
  id: string;
  kind: string;
  value: string;
  portsText: string;
}

export interface HacklessBrainEntry {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  ts: number;
  error?: boolean;
  model?: string;
}

interface PersistedWorkspace {
  target: string;
  workspaceRoot: string;
  scopeEntries: ScopeEntryDraft[];
  selectedEngineIds: string[] | null;
  selectedAssessmentId: string;
}

const DEFAULT_TARGET = 'http://127.0.0.1:8000/';
const DEFAULT_WORKSPACE_ROOT = '.';

function loadPersisted(): PersistedWorkspace {
  const fallback: PersistedWorkspace = {
    target: DEFAULT_TARGET,
    workspaceRoot: DEFAULT_WORKSPACE_ROOT,
    scopeEntries: [],
    selectedEngineIds: null,
    selectedAssessmentId: '',
  };
  if (typeof localStorage === 'undefined') return fallback;
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<PersistedWorkspace>;
    return {
      target: typeof parsed.target === 'string' ? parsed.target : fallback.target,
      workspaceRoot:
        typeof parsed.workspaceRoot === 'string'
          ? parsed.workspaceRoot
          : fallback.workspaceRoot,
      scopeEntries: Array.isArray(parsed.scopeEntries)
        ? parsed.scopeEntries
            .filter((entry) => entry && typeof entry === 'object')
            .map((entry, index) => ({
              id: String((entry as ScopeEntryDraft).id || 'scope-' + index),
              kind: String((entry as ScopeEntryDraft).kind || 'host'),
              value: String((entry as ScopeEntryDraft).value || ''),
              portsText: String((entry as ScopeEntryDraft).portsText || ''),
            }))
        : [],
      selectedEngineIds: Array.isArray(parsed.selectedEngineIds)
        ? parsed.selectedEngineIds.map(String)
        : null,
      selectedAssessmentId:
        typeof parsed.selectedAssessmentId === 'string'
          ? parsed.selectedAssessmentId
          : '',
    };
  } catch {
    return fallback;
  }
}

function savePersisted(state: HacklessStore): void {
  if (typeof localStorage === 'undefined') return;
  try {
    // Owner confirmation is intentionally NEVER persisted: it is an explicit
    // per-session attestation and must not survive a reload.
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        target: state.target,
        workspaceRoot: state.workspaceRoot,
        scopeEntries: state.scopeEntries,
        selectedEngineIds: state.selectedEngineIds,
        selectedAssessmentId: state.selectedAssessmentId,
      }),
    );
  } catch {
    // Storage can be unavailable or full; the in-memory workspace still works.
  }
}

export function parsePorts(portsText: string): number[] {
  const seen = new Set<number>();
  for (const part of portsText.split(/[,\s]+/)) {
    const token = part.trim();
    if (!token) continue;
    const value = Number(token);
    if (Number.isInteger(value) && value >= 1 && value <= 65535) seen.add(value);
  }
  return Array.from(seen).sort((a, b) => a - b);
}

export function scopeEntriesFromDrafts(
  drafts: ScopeEntryDraft[],
): HacklessScopeEntry[] {
  return drafts
    .map((draft) => {
      const entry: HacklessScopeEntry = {
        kind: draft.kind,
        value: draft.value.trim(),
      };
      const ports = parsePorts(draft.portsText);
      if (ports.length > 0) entry.ports = ports;
      return entry;
    })
    .filter((entry) => entry.kind || entry.value);
}

export function scopeValidationBody(state: {
  target: string;
  workspaceRoot: string;
  scopeEntries: ScopeEntryDraft[];
  ownerConfirmation: string;
}): Record<string, unknown> {
  return {
    target: state.target.trim(),
    workspace_root: state.workspaceRoot.trim() || '.',
    owner_confirmation: state.ownerConfirmation,
    scope_entries: scopeEntriesFromDrafts(state.scopeEntries),
  };
}

let scopeSeq = 0;
export function newScopeEntry(
  kind = 'host',
  value = '',
  portsText = '',
): ScopeEntryDraft {
  scopeSeq += 1;
  return {
    id: 'scope-' + Date.now().toString(36) + '-' + scopeSeq,
    kind,
    value,
    portsText,
  };
}

interface HacklessStore {
  target: string;
  workspaceRoot: string;
  scopeEntries: ScopeEntryDraft[];
  ownerConfirmation: string;
  selectedEngineIds: string[] | null;
  selectedAssessmentId: string;

  engines: HacklessEngine[];
  enginesLoading: boolean;
  enginesError: string;
  loadEngines: (force?: boolean) => Promise<void>;

  assessments: HacklessAssessmentSummary[];
  assessmentsLoading: boolean;
  assessmentsError: string;
  loadAssessments: () => Promise<void>;

  assessment: HacklessAssessment | null;
  assessmentLoading: boolean;
  assessmentError: string;
  selectAssessment: (id: string) => Promise<HacklessAssessment | null>;
  refreshSelectedAssessment: () => Promise<HacklessAssessment | null>;
  clearAssessment: () => void;
  upsertAssessmentSummary: (assessment: HacklessAssessment) => void;

  validation: HacklessScopeValidation | null;
  validationLoading: boolean;
  validationError: string;
  validateScope: () => Promise<HacklessScopeValidation | null>;

  brainMessages: HacklessBrainEntry[];
  setBrainMessages: (messages: HacklessBrainEntry[]) => void;
  addBrainMessage: (message: HacklessBrainEntry) => void;
  clearBrainMessages: () => void;

  setTarget: (target: string) => void;
  setWorkspaceRoot: (workspaceRoot: string) => void;
  setOwnerConfirmation: (value: string) => void;
  setSelectedEngineIds: (ids: string[] | null) => void;
  addScopeEntry: (kind?: string, value?: string, portsText?: string) => void;
  updateScopeEntry: (id: string, patch: Partial<Omit<ScopeEntryDraft, 'id'>>) => void;
  removeScopeEntry: (id: string) => void;
}

const initial = loadPersisted();

export const useHacklessStore = create<HacklessStore>((set, get) => {
  const persist = () => savePersisted(get());

  return {
    target: initial.target,
    workspaceRoot: initial.workspaceRoot,
    scopeEntries: initial.scopeEntries,
    ownerConfirmation: '',
    selectedEngineIds: initial.selectedEngineIds,
    selectedAssessmentId: initial.selectedAssessmentId,

    engines: [],
    enginesLoading: false,
    enginesError: '',
    loadEngines: async (force = false) => {
      const state = get();
      if (state.enginesLoading) return;
      if (!force && state.engines.length > 0) return;
      set({ enginesLoading: true, enginesError: '' });
      try {
        const engines = await fetchHacklessEngines();
        set({ engines, enginesLoading: false });
      } catch (err) {
        set({
          enginesLoading: false,
          enginesError: err instanceof Error ? err.message : String(err),
        });
      }
    },

    assessments: [],
    assessmentsLoading: false,
    assessmentsError: '',
    loadAssessments: async () => {
      set({ assessmentsLoading: true, assessmentsError: '' });
      try {
        const assessments = await fetchHacklessAssessments();
        set({ assessments, assessmentsLoading: false });
      } catch (err) {
        set({
          assessmentsLoading: false,
          assessmentsError: err instanceof Error ? err.message : String(err),
        });
      }
    },

    assessment: null,
    assessmentLoading: false,
    assessmentError: '',
    selectAssessment: async (id) => {
      if (!id) return null;
      set({
        selectedAssessmentId: id,
        assessmentLoading: true,
        assessmentError: '',
      });
      persist();
      try {
        const assessment = await fetchHacklessAssessment(id);
        // Ignore a stale response if the user selected another assessment.
        if (get().selectedAssessmentId !== id) return assessment;
        set({ assessment, assessmentLoading: false });
        return assessment;
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        if (get().selectedAssessmentId === id) {
          set({ assessmentLoading: false, assessmentError: message });
        }
        return null;
      }
    },
    refreshSelectedAssessment: async () => {
      const id = get().selectedAssessmentId;
      if (!id) return null;
      try {
        const assessment = await fetchHacklessAssessment(id);
        if (get().selectedAssessmentId !== id) return assessment;
        set({ assessment, assessmentError: '' });
        get().upsertAssessmentSummary(assessment);
        return assessment;
      } catch (err) {
        set({
          assessmentError: err instanceof Error ? err.message : String(err),
        });
        return null;
      }
    },
    clearAssessment: () =>
      set({ assessment: null, assessmentError: '' }),
    upsertAssessmentSummary: (assessment) => {
      const severity_counts: Record<string, number> = {
        critical: 0,
        high: 0,
        medium: 0,
        low: 0,
      };
      for (const finding of assessment.findings) {
        severity_counts[finding.severity] =
          (severity_counts[finding.severity] || 0) + 1;
      }
      const summary: HacklessAssessmentSummary = {
        id: assessment.id,
        status: assessment.status,
        phase: assessment.phase,
        target: assessment.target,
        findings: assessment.findings.length,
        evidence: assessment.evidence.length,
        error: assessment.error,
        created_at: assessment.created_at,
        updated_at:
          assessment.evidence.length > 0
            ? assessment.evidence[assessment.evidence.length - 1].ts
            : assessment.created_at,
        severity_counts,
        engines: Array.from(
          new Set(assessment.findings.map((finding) => finding.engine)),
        ).sort(),
        evidence_head: assessment.evidence_head,
      };
      set((state) => {
        const exists = state.assessments.some((item) => item.id === summary.id);
        const assessments = exists
          ? state.assessments.map((item) =>
              item.id === summary.id ? summary : item,
            )
          : [summary, ...state.assessments];
        assessments.sort(
          (a, b) => Number(b.created_at || 0) - Number(a.created_at || 0),
        );
        return { assessments };
      });
    },

    validation: null,
    validationLoading: false,
    validationError: '',
    validateScope: async () => {
      set({ validationLoading: true, validationError: '' });
      try {
        const validation = await validateHacklessScope(
          scopeValidationBody(get()),
        );
        set({ validation, validationLoading: false });
        return validation;
      } catch (err) {
        set({
          validationLoading: false,
          validationError: err instanceof Error ? err.message : String(err),
        });
        return null;
      }
    },

    brainMessages: [],
    setBrainMessages: (brainMessages) => set({ brainMessages }),
    addBrainMessage: (message) =>
      set((state) => ({ brainMessages: [...state.brainMessages, message] })),
    clearBrainMessages: () => set({ brainMessages: [] }),

    setTarget: (target) => {
      set({ target, validation: null, validationError: '' });
      persist();
    },
    setWorkspaceRoot: (workspaceRoot) => {
      set({ workspaceRoot, validation: null, validationError: '' });
      persist();
    },
    setOwnerConfirmation: (ownerConfirmation) => {
      // Not persisted; also invalidates the previous server-side validation.
      set({ ownerConfirmation, validation: null, validationError: '' });
    },
    setSelectedEngineIds: (selectedEngineIds) => {
      set({ selectedEngineIds });
      persist();
    },
    addScopeEntry: (kind = 'host', value = '', portsText = '') => {
      set((state) => ({
        scopeEntries: [
          ...state.scopeEntries,
          newScopeEntry(kind, value, portsText),
        ],
        validation: null,
        validationError: '',
      }));
      persist();
    },
    updateScopeEntry: (id, patch) => {
      set((state) => ({
        scopeEntries: state.scopeEntries.map((entry) =>
          entry.id === id ? { ...entry, ...patch } : entry,
        ),
        validation: null,
        validationError: '',
      }));
      persist();
    },
    removeScopeEntry: (id) => {
      set((state) => ({
        scopeEntries: state.scopeEntries.filter((entry) => entry.id !== id),
        validation: null,
        validationError: '',
      }));
      persist();
    },
  };
});
