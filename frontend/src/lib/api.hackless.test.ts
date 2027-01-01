import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const fetchMock = vi.fn<typeof fetch>();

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

beforeEach(() => {
  vi.resetModules();
  vi.stubEnv('VITE_API_URL', '');
  fetchMock.mockReset();
  globalThis.fetch = fetchMock;
  const storage = new MemoryStorage();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage = storage;
  storage.setItem('openjarvis-settings', JSON.stringify({ apiUrl: 'http://localhost:8000' }));
});

afterEach(() => {
  vi.unstubAllEnvs();
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage = undefined;
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('HACKLESS API client', () => {
  it('loads the tool inventory and supports forced refresh', async () => {
    const payload = {
      tools: [
        {
          name: 'nmap',
          label: 'Nmap',
          category: 'network',
          description: 'Network scanner',
          available: true,
          version: '7.95',
          path: 'C:/Tools/nmap.exe',
          engine_ids: ['network'],
          install_hint: 'Install Nmap manually',
          last_used: null,
        },
      ],
      unavailable: ['dig'],
      tools_dir: 'C:/Tools',
      generated_at: 1766700000,
      cache_ttl_s: 30,
    };
    fetchMock.mockResolvedValueOnce(jsonResponse(payload));
    const { fetchHacklessTools } = await import('./api');

    const result = await fetchHacklessTools(true);
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://localhost:8000/v1/hackless/tools?refresh=true',
    );
    expect(result.tools[0].name).toBe('nmap');
    expect(result.unavailable).toEqual(['dig']);
  });

  it('parses plugin catalog fields and defaults missing diagnostics', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        plugins: [
          {
            id: 'my_engine',
            name: 'My Engine',
            version: '1.0.0',
            kind: 'intelligence',
            description: 'Owner plugin',
            permissions: ['filesystem.read'],
            enabled: true,
            loaded: true,
            file_name: 'my_engine.py',
            sha256: 'abc123',
          },
        ],
        directory: 'C:/Users/test/.openjarvis/hackless/plugins',
        diagnostics: [{ file: 'bad.py', error: 'invalid plugin id' }],
      }),
    );
    const { fetchHacklessPluginCatalog } = await import('./api');

    const catalog = await fetchHacklessPluginCatalog();
    expect(catalog.directory).toContain('hackless');
    expect(catalog.diagnostics).toEqual([
      { file: 'bad.py', error: 'invalid plugin id' },
    ]);
    expect(catalog.plugins[0].sha256).toBe('abc123');
    expect(catalog.plugins[0].loaded).toBe(true);
  });

  it('surfaces backend plugin enable errors instead of reporting success', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ error: 'plugin code failed to load' }, 400),
    );
    const { enableHacklessPlugin } = await import('./api');

    await expect(enableHacklessPlugin('my_engine')).rejects.toThrow(
      'Plugin enable failed: plugin code failed to load',
    );
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://localhost:8000/v1/hackless/plugins/my_engine/enable',
    );
  });

  it('fetches Markdown reports and verifies the evidence chain', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response('# Assessment report', {
        status: 200,
        headers: { 'Content-Type': 'text/markdown' },
      }),
    );
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ valid: true, count: 2, head: 'hash-2', assessment_id: 'abc' }),
    );
    const { fetchHacklessReportMarkdown, verifyHacklessEvidence } = await import('./api');

    await expect(fetchHacklessReportMarkdown('abc')).resolves.toBe('# Assessment report');
    await expect(verifyHacklessEvidence('abc')).resolves.toEqual({
      valid: true,
      count: 2,
      head: 'hash-2',
      assessment_id: 'abc',
    });
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      'http://localhost:8000/v1/hackless/assessments/abc/report?format=md',
      'http://localhost:8000/v1/hackless/assessments/abc/evidence/verify',
    ]);
  });

  it('sends the AI Security Brain request as non-streaming no-context chat', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ choices: [{ message: { content: 'Scope first, then assess.' } }] }),
    );
    const { askHacklessBrain } = await import('./api');

    const answer = await askHacklessBrain({
      model: 'qwen3:8b',
      messages: [{ role: 'user', content: 'What next?' }],
      temperature: 0.1,
      maxTokens: 256,
    });
    expect(answer).toBe('Scope first, then assess.');
    expect(fetchMock.mock.calls[0][0]).toBe('http://localhost:8000/v1/chat/completions');
    const init = fetchMock.mock.calls[0][1];
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toMatchObject({
      model: 'qwen3:8b',
      messages: [{ role: 'user', content: 'What next?' }],
      temperature: 0.1,
      max_tokens: 256,
      stream: false,
      no_context: true,
    });
  });

  it('rejects an empty AI Security Brain response', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ choices: [{ message: { content: '   ' } }] }),
    );
    const { askHacklessBrain } = await import('./api');

    await expect(
      askHacklessBrain({ model: 'qwen3:8b', messages: [] }),
    ).rejects.toThrow('The model returned an empty response.');
  });
});
