import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// 두 탭 = 저장소를 함께 쓰는 모듈 인스턴스 두 개
type Client = typeof import('../webApiClient');

describe('여러 탭의 토큰 갱신', () => {
  let store: Record<string, string>;
  let refreshTokens: Set<string>;
  let rotations: number;
  let refreshDelay: number;
  let refreshCalls: number;

  const reply = (status: number, body: unknown) => ({ status, json: async () => body });
  const profile = (id: string) => ({
    id,
    email: `${id}@x`,
    name: id,
    creditProfile: { score: 1, grade: 'A' },
  });

  // 앞 시험이 심은 가짜 탭 잠금이 다음 시험에 남지 않게 한다
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  beforeEach(() => {
    vi.stubGlobal('navigator', {}); // 탭 잠금이 없는 브라우저
    store = {
      'maars.accessToken': 'expired',
      'maars.refreshToken': 'r0',
      'maars.user': JSON.stringify(profile('alice')),
    };
    refreshTokens = new Set(['r0']);
    rotations = 0;
    refreshDelay = 5;
    refreshCalls = 0;
    vi.mocked(localStorage.getItem).mockImplementation((key) => store[key] ?? null);
    vi.mocked(localStorage.setItem).mockImplementation((key, value) => {
      store[key] = value;
    });
    vi.mocked(localStorage.removeItem).mockImplementation((key) => {
      delete store[key];
    });
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      const wait = url === '/api/auth/refresh' ? refreshDelay : 5;
      if (url === '/api/auth/refresh') refreshCalls += 1;
      if (url === '/api/auth/logout') {
        refreshTokens.delete(JSON.parse(String(init.body)).refreshToken);
        return reply(200, { success: true, data: {} });
      }
      if (url !== '/api/auth/refresh') {
        const sent = (init.headers as Record<string, string>).Authorization ?? '';
        return sent.startsWith('Bearer access-')
          ? reply(200, { success: true, data: sent })
          : reply(401, { success: false });
      }
      const { refreshToken } = JSON.parse(String(init.body));
      const valid = refreshTokens.delete(refreshToken);
      if (valid) refreshTokens.add(`r${++rotations}`);
      const issued = rotations;
      await new Promise((resolve) => setTimeout(resolve, valid ? wait : 5));
      if (!valid) return reply(401, { success: false });
      return reply(200, {
        success: true,
        data: { token: `access-${issued}`, refreshToken: `r${issued}` },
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

  it('응답이 느려도 두 탭 모두 유지되고 토큰은 한 번만 쓰인다', async () => {
    refreshDelay = 1500;
    const [a, b] = [await openTab(), await openTab()];

    const results = await Promise.all([
      a.api.getUserProfile('alice'),
      b.api.getUserProfile('alice'),
    ]);

    expect(results.map((r) => r.success)).toEqual([true, true]);
    expect([a.loggedOut(), b.loggedOut(), refreshCalls]).toEqual([0, 0, 1]);
    expect(store['maars.user']).toBeDefined();
  });

  it('표시의 유효시간보다 늦은 응답도 두 탭이 기다린다', async () => {
    refreshDelay = 6500;
    const [a, b] = [await openTab(), await openTab()];

    const results = await Promise.all([
      a.api.getUserProfile('alice'),
      b.api.getUserProfile('alice'),
    ]);

    expect([results.map((r) => r.success), refreshCalls]).toEqual([[true, true], 1]);
  }, 20000);

  it('갱신 응답을 기다리는 동안 로그아웃하면 세션이 되살아나지 않는다', async () => {
    refreshDelay = 300;
    const [a, b] = [await openTab(), await openTab()];
    const pending = a.api.getUserProfile('alice');
    await new Promise((resolve) => setTimeout(resolve, 150));

    await b.api.logout();
    const result = await pending;

    expect(result.success).toBe(false);
    expect([store['maars.refreshToken'], store['maars.accessToken']]).toEqual([
      undefined,
      undefined,
    ]);
    expect([...refreshTokens]).toEqual([]);
  });

  it('갱신 중에 닫힌 탭이 남긴 표시는 오래되면 무시한다', async () => {
    store['maars.refreshLease'] = JSON.stringify({ owner: 'closed-tab', until: Date.now() - 1 });
    const a = await openTab();

    const result = await a.api.getUserProfile('alice');

    expect(result.success).toBe(true);
    expect(store['maars.refreshLease']).toBeUndefined();
  });
});
