/**
 * Web Locks 가 없는 브라우저(http 접속 등)에서 탭끼리 토큰 갱신을 한 번에 하나만 하게 한다.
 * 저장소에는 탭 식별자와 만료 시각만 둔다. 토큰은 여전히 한 번만 쓸 수 있다.
 */
const KEY = 'maars.refreshLease';
const TTL_MS = 5000; // 닫힌 탭의 표시는 이 시간이 지나면 무시한다
const HEARTBEAT_MS = 1000; // 응답이 늦어도 살아 있는 동안은 표시를 갱신한다
const SETTLE_MS = 50; // 동시에 쓴 탭 중 마지막 하나만 남을 시간
const POLL_MS = 100;

const tabId = Math.random().toString(36).slice(2);

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

function holder(): { owner: string; until: number } | null {
  const raw = localStorage.getItem(KEY);
  return raw ? (JSON.parse(raw) as { owner: string; until: number }) : null;
}

function renew(): void {
  localStorage.setItem(KEY, JSON.stringify({ owner: tabId, until: Date.now() + TTL_MS }));
}

function heldByOther(): boolean {
  const current = holder();
  return current !== null && current.owner !== tabId && current.until > Date.now();
}

async function acquire(): Promise<void> {
  do {
    while (heldByOther()) await sleep(POLL_MS);
    renew();
    await sleep(SETTLE_MS);
  } while (holder()?.owner !== tabId);
}

export async function withRefreshLease<T>(run: () => Promise<T>): Promise<T> {
  await acquire();
  const heartbeat = setInterval(renew, HEARTBEAT_MS);
  try {
    return await run();
  } finally {
    clearInterval(heartbeat);
    if (holder()?.owner === tabId) localStorage.removeItem(KEY);
  }
}
