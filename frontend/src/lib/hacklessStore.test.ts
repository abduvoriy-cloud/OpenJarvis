import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('./api', () => ({
  fetchHacklessEngines: vi.fn(),
  fetchHacklessAssessments: vi.fn(),
  fetchHacklessAssessment: vi.fn(),
  validateHacklessScope: vi.fn(),
}));

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    this.store.set(key, value);
  }
  removeItem(key: string): void {
    this.store.delete(key);
  }
  clear(): void {
    this.store.clear();
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HACKLESS scope helpers', () => {
  it('parses, deduplicates, sorts and validates port lists', async () => {
    const { parsePorts } = await import('./hacklessStore');
    expect(parsePorts('443, 80, 443, bad, 0, 70000, 8080')).toEqual([80, 443, 8080]);
    expect(parsePorts('')).toEqual([]);
  });

  it('builds scope entries from drafts and drops completely empty rows', async () => {
    const { scopeEntriesFromDrafts, scopeValidationBody } = await import('./hacklessStore');
    const entries = scopeEntriesFromDrafts([
      { id: '1', kind: 'host', value: ' localhost ', portsText: '80' },
      { id: '2', kind: '', value: '', portsText: '' },
      { id: '3', kind: 'ip', value: ' 127.0.0.1 ', portsText: 'not-a-port' },
    ]);
    expect(entries).toEqual([
      { kind: 'host', value: 'localhost', ports: [80] },
      { kind: 'ip', value: '127.0.0.1' },
    ]);
    expect(
      scopeValidationBody({
        target: ' http://127.0.0.1:8000/ ',
        workspaceRoot: ' . ',
        scopeEntries: [{ id: '1', kind: 'url_prefix', value: 'http://127.0.0.1:8000/', portsText: '' }],
        ownerConfirmation: 'lab-owner',
      }),
    ).toEqual({
      target: 'http://127.0.0.1:8000/',
      workspace_root: '.',
      owner_confirmation: 'lab-owner',
      scope_entries: [{ kind: 'url_prefix', value: 'http://127.0.0.1:8000/' }],
    });
  });
});

describe('HACKLESS workspace persistence', () => {
  it('persists safe workspace fields but never owner confirmation', async () => {
    const storage = new MemoryStorage();
    vi.stubGlobal('localStorage', storage);
    vi.resetModules();
    const mod = await import('./hacklessStore');
    const store = mod.useHacklessStore;

    store.getState().setOwnerConfirmation('I own this lab - secret attestation');
    store.getState().setTarget('http://127.0.0.1:8765/');
    store.getState().setWorkspaceRoot('C:/lab');
    store.getState().addScopeEntry('host', 'localhost', '8000');
    store.getState().setSelectedEngineIds(['network']);
    store.getState().setOwnerConfirmation('I own this lab - secret attestation');

    const raw = storage.getItem('openjarvis-hackless-workspace') || '';
    const saved = JSON.parse(raw) as Record<string, unknown>;
    expect(saved.target).toBe('http://127.0.0.1:8765/');
    expect(saved.workspaceRoot).toBe('C:/lab');
    expect(saved.selectedEngineIds).toEqual(['network']);
    expect(Array.isArray(saved.scopeEntries)).toBe(true);
    expect(saved).not.toHaveProperty('ownerConfirmation');
    expect(raw).not.toContain('secret attestation');
    expect(store.getState().ownerConfirmation).toBe(
      'I own this lab - secret attestation',
    );

    // Reloading the module restores safe fields but resets owner confirmation.
    vi.resetModules();
    const reloaded = await import('./hacklessStore');
    expect(reloaded.useHacklessStore.getState().target).toBe('http://127.0.0.1:8765/');
    expect(reloaded.useHacklessStore.getState().workspaceRoot).toBe('C:/lab');
    expect(reloaded.useHacklessStore.getState().ownerConfirmation).toBe('');
  });
});
