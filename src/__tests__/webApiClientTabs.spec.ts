import { beforeEach, describe, expect, it, vi } from 'vitest';

// 두 탭 = 저장소를 함께 쓰는 모듈 인스턴스 두 개
type Client = typeof import('../webApiClient');

describe('여러 탭의 토큰 갱신', () => {
  let store: Record<string, string>;
  let refreshTokens: Set<string>;
  let rotations: number;

  const reply = (status: number, body: unknown) => ({ status, json: async () => body });
  const profile = (id: string) => ({
    id,
    email: `${id}@x`,
    name: id,
    creditProfile: { score: 1, grade: 'A' },
  });

  beforeEach(() => {
    store = {
      'maars.accessToken': 'expired',
      'maars.refreshToken': 'r0',
      'maars.user': JSON.stringify(profile('alice')),
    };
    refreshTokens = new Set(['r0']);
    rotations = 0;
    vi.mocked(localStorage.getItem).mockImplementation((key) => store[key] ?? null);
    vi.mocked(localStorage.setItem).mockImplementation((key, value) => {
      store[key] = value;
    });
    vi.mocked(localStorage.removeItem).mockImplementation((key) => {
      delete store[key];
    });
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      await new Promise((resolve) => setTimeout(resolve, 5));
      if (url !== '/api/auth/refresh') {
        const sent = (init.headers as Record<string, string>).Authorization ?? '';
        return sent.startsWith('Bearer access-')
          ? reply(200, { success: true, data: sent })
          : reply(401, { success: false });
      }
      const { refreshToken } = JSON.parse(String(init.body));
      if (!refreshTokens.delete(refreshToken)) return reply(401, { success: false });
      rotations += 1;
      refreshTokens.add(`r${rotations}`);
      return reply(200, {
        success: true,
        data: { token: `access-${rotations}`, refreshToken: `r${rotations}` },
      });
    });
  });

  async function openTab(): Promise<{ api: Client; loggedOut: () => number }> {
    vi.resetModules();
    const api: Client = await import('../webApiClient');
    let count = 0;
    api.onForcedLogout(() => count++);
    return { api, loggedOut: () => count };
  }

  it('늦게 갱신한 탭은 다른 탭이 받은 토큰을 이어 쓴다', async () => {
    const [a, b] = [await openTab(), await openTab()];
    await a.api.getUserProfile('alice');

    const result = await b.api.getUserProfile('alice');

    expect([result.success, b.loggedOut(), store['maars.refreshToken']]).toEqual([true, 0, 'r1']);
  });

  it('두 탭이 동시에 갱신해도 아무도 로그아웃되지 않는다', async () => {
    const [a, b] = [await openTab(), await openTab()];

    const results = await Promise.all([
      a.api.getUserProfile('alice'),
      b.api.getUserProfile('alice'),
    ]);

    expect(results.map((r) => r.success)).toEqual([true, true]);
    expect([a.loggedOut(), b.loggedOut(), Boolean(store['maars.refreshToken'])]).toEqual([
      0,
      0,
      true,
    ]);
  });

  it('Web Locks 가 있으면 갱신 요청은 한 번만 나간다', async () => {
    let queue: Promise<unknown> = Promise.resolve();
    const request = (_: string, run: () => Promise<unknown>) => {
      const next = queue.then(run);
      queue = next.catch(() => undefined);
      return next;
    };
    vi.stubGlobal('navigator', { locks: { request } });
    const [a, b] = [await openTab(), await openTab()];

    const results = await Promise.all([
      a.api.getUserProfile('alice'),
      b.api.getUserProfile('alice'),
    ]);

    expect([results.map((r) => r.success), rotations]).toEqual([[true, true], 1]);
  });

  it('다른 탭이 다른 사용자로 로그인했으면 그 토큰을 쓰지도 지우지도 않는다', async () => {
    const a = await openTab();
    store['maars.accessToken'] = 'access-bob';
    store['maars.refreshToken'] = 'bob-refresh';
    store['maars.user'] = JSON.stringify(profile('bob'));

    const result = await a.api.getUserProfile('alice');

    expect([result.success, a.loggedOut(), store['maars.refreshToken']]).toEqual([
      false,
      1,
      'bob-refresh',
    ]);
  });
});
