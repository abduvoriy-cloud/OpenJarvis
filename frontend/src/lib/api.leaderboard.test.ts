import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./supabase', () => ({
  SUPABASE_URL: 'https://leaderboard.example',
  SUPABASE_ANON_KEY: 'anon-key',
  LEADERBOARD_ENABLED: true,
}));

const fetchMock = vi.fn();
vi.stubGlobal('fetch', fetchMock);

import { deleteSavings } from './api';

beforeEach(() => {
  fetchMock.mockReset();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.stubGlobal('fetch', fetchMock);
});

describe('leaderboard withdrawal', () => {
  it('deletes only the matching anon_id entry with the anon key', async () => {
    fetchMock.mockResolvedValue({ ok: true });
    await expect(deleteSavings('anon/1')).resolves.toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(
      'https://leaderboard.example/rest/v1/savings_entries?anon_id=eq.anon%2F1',
      expect.objectContaining({
        method: 'DELETE',
        headers: expect.objectContaining({
          apikey: 'anon-key',
          Authorization: 'Bearer anon-key',
        }),
      }),
    );
  });

  it('reports failure when the service rejects deletion', async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 403 });
    await expect(deleteSavings('anon-1')).resolves.toBe(false);
  });

  it('does not send a request without an anon_id', async () => {
    await expect(deleteSavings('')).resolves.toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});