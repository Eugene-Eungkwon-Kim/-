/**
 * 브라우저에서 Fastify 서버(src/server)를 호출하는 최소 fetch 클라이언트.
 * 서버가 이미 ServiceResult<T> 형태로 응답하므로 여기서는 파싱만 한다.
 */
import { withRefreshLease } from './refreshLease';

export type ServiceResult<T> =
  { success: true; data: T } | { success: false; error: { code: string; message: string } };

export interface UserProfile {
  id: string;
  email: string;
  name: string;
  creditProfile: { score: number | null; grade: string | null };
}

const ACCESS_TOKEN_KEY = 'maars.accessToken';
const REFRESH_TOKEN_KEY = 'maars.refreshToken';
const USER_KEY = 'maars.user';

// Day 9 - Task 4 (δ=1090): 새로고침 시 로그아웃되던 문제를 localStorage 영속화로 해소.
// 모듈 로드 시 1회만 읽으므로, 테스트에서 "로드 시 복원"을 검증하려면
// vi.resetModules() + 동적 import로 이 모듈을 다시 로드해야 한다.
let authToken: string | null = localStorage.getItem(ACCESS_TOKEN_KEY);
let refreshTokenValue: string | null = localStorage.getItem(REFRESH_TOKEN_KEY);

export function setAuthToken(token: string | null): void {
  authToken = token;
  if (token) localStorage.setItem(ACCESS_TOKEN_KEY, token);
  else localStorage.removeItem(ACCESS_TOKEN_KEY);
}

export function setRefreshTokenValue(token: string | null): void {
  refreshTokenValue = token;
  if (token) localStorage.setItem(REFRESH_TOKEN_KEY, token);
  else localStorage.removeItem(REFRESH_TOKEN_KEY);
}

export function getStoredUser(): UserProfile | null {
  const raw = localStorage.getItem(USER_KEY);
  return raw ? (JSON.parse(raw) as UserProfile) : null;
}

// 이 탭이 누구의 세션인지. 저장소는 탭끼리 함께 쓰므로 따로 기억한다
let sessionUserId: string | null = getStoredUser()?.id ?? null;

export function setStoredUser(user: UserProfile | null): void {
  sessionUserId = user?.id ?? null;
  if (user) localStorage.setItem(USER_KEY, JSON.stringify(user));
  else localStorage.removeItem(USER_KEY);
}

// --- 강제 로그아웃 구독 (상태 라이브러리 없이 최소 pub/sub) ---
const forcedLogoutListeners = new Set<() => void>();

export function onForcedLogout(callback: () => void): () => void {
  forcedLogoutListeners.add(callback);
  return () => forcedLogoutListeners.delete(callback);
}

function clearAuthState(): void {
  setAuthToken(null);
  setRefreshTokenValue(null);
  setStoredUser(null);
}

/** 저장소에 이 탭의 것이 아닌 토큰이 있는가 (다른 탭이 갱신했거나 다시 로그인했다) */
function storedByAnotherTab(): boolean {
  const stored = localStorage.getItem(REFRESH_TOKEN_KEY);
  return Boolean(stored) && stored !== refreshTokenValue;
}

function notifyForcedLogout(): void {
  // 다른 탭의 로그인은 지우지 않고 이 탭만 로그아웃한다
  if (storedByAnotherTab()) {
    authToken = null;
    refreshTokenValue = null;
    sessionUserId = null;
  } else {
    clearAuthState();
  }
  for (const cb of forcedLogoutListeners) cb();
}

function authHeaders(): Record<string, string> {
  return authToken ? { Authorization: `Bearer ${authToken}` } : {};
}

let refreshing: Promise<boolean> | null = null;

/** 동시에 401 을 받은 요청들이 갱신 하나를 함께 기다린다. 토큰은 한 번만 쓸 수 있다. */
function tryRefresh(): Promise<boolean> {
  refreshing ??= refreshAcrossTabs().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

/** Web Locks 가 있으면(https·localhost) 탭끼리도 한 번에 하나만 갱신한다 */
async function refreshAcrossTabs(): Promise<boolean> {
  const locks = globalThis.navigator?.locks;
  return locks
    ? await locks.request('maars.refresh', refreshOrAdopt)
    : withRefreshLease(refreshOrAdopt);
}

/** 같은 사용자가 다른 탭에서 받은 토큰만 이어 쓴다 */
function adoptStoredTokens(): boolean {
  const access = localStorage.getItem(ACCESS_TOKEN_KEY);
  if (!storedByAnotherTab() || !access || (getStoredUser()?.id ?? null) !== sessionUserId) {
    return false;
  }
  authToken = access;
  refreshTokenValue = localStorage.getItem(REFRESH_TOKEN_KEY);
  return true;
}

async function refreshOrAdopt(): Promise<boolean> {
  if (storedByAnotherTab()) return adoptStoredTokens();
  return (await refreshOnce()) || adoptStoredTokens();
}

/** /api/auth/refresh를 raw fetch로만 호출한다 — request()를 거치면 401 재귀 위험이 생긴다 */
async function refreshOnce(): Promise<boolean> {
  const sent = refreshTokenValue;
  if (!sent) return false;

  const res = await fetch('/api/auth/refresh', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refreshToken: sent }),
  });
  if (res.status !== 200) return false;

  const body = (await res.json()) as ServiceResult<{ token: string; refreshToken: string }>;
  if (!body.success) return false;

  // 기다리는 동안 로그아웃했거나 다시 로그인했으면 되살리지 않고 새 토큰을 폐기한다
  if (localStorage.getItem(REFRESH_TOKEN_KEY) !== sent) {
    await revokeOnServer(body.data.refreshToken);
    return false;
  }

  setAuthToken(body.data.token);
  setRefreshTokenValue(body.data.refreshToken);
  return true;
}

/**
 * 401을 받으면 refresh를 한 번만 시도해 원 요청을 재시도한다. 재시도에서 온 401은
 * 다시 처리하지 않으므로(재귀 없음) 무한 루프 위험이 구조적으로 없다.
 */
async function request<T>(url: string, init: RequestInit): Promise<ServiceResult<T>> {
  const res = await fetch(url, { ...init, headers: { ...init.headers, ...authHeaders() } });

  if (res.status === 401 && authToken) {
    const refreshed = await tryRefresh();
    if (refreshed) {
      const retryRes = await fetch(url, {
        ...init,
        headers: { ...init.headers, ...authHeaders() },
      });
      return retryRes.json() as Promise<ServiceResult<T>>;
    }
    if (authToken) notifyForcedLogout();
  }

  return res.json() as Promise<ServiceResult<T>>;
}

async function postJson<T>(url: string, body: unknown): Promise<ServiceResult<T>> {
  return request<T>(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

async function getJson<T>(url: string): Promise<ServiceResult<T>> {
  return request<T>(url, {});
}

export interface LoanRecord {
  id: string;
  productId: string;
  originalAmount: number;
  currentBalance: number;
  status: string;
  monthlyPayment: number;
}

export interface PortfolioSummary {
  loanCount: number;
  totalOriginalAmount: number;
  totalCurrentBalance: number;
}

export function registerUser(input: {
  email: string;
  name: string;
  password: string;
  creditProfile?: { score: number };
}) {
  return postJson<UserProfile>('/api/users', input);
}

export function login(email: string, password: string) {
  return postJson<{ token: string; refreshToken: string; user: UserProfile }>('/api/auth/login', {
    email,
    password,
  });
}

async function revokeOnServer(refreshToken: string): Promise<void> {
  await fetch('/api/auth/logout', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refreshToken }),
  }).catch(() => undefined); // 서버 호출이 실패해도 클라이언트 로그아웃은 항상 진행한다
}

export async function logout(): Promise<void> {
  if (refreshTokenValue) await revokeOnServer(refreshTokenValue);
  clearAuthState();
}

export function getUserProfile(userId: string) {
  return getJson<UserProfile>(`/api/users/${userId}`);
}

export function applyForLoan(input: {
  userId: string;
  productId: string;
  originalAmount: number;
  interestRate: number;
  termMonths: number;
  startDate: string;
}) {
  return postJson<LoanRecord>('/api/loans', input);
}

export function getLoanPortfolio(userId: string) {
  return getJson<LoanRecord[]>(`/api/users/${userId}/loans`);
}

export function getLoanPortfolioSummary(userId: string) {
  return getJson<PortfolioSummary>(`/api/users/${userId}/loans/summary`);
}

export interface TransactionRecord {
  id: string;
  transactionType: 'deposit' | 'withdrawal' | 'loan_payment' | 'fee' | 'adjustment';
  amount: number;
  status: 'completed' | 'flagged' | 'reversed';
  occurredAt: string;
}

export function recordTransaction(input: {
  userId: string;
  transactionType: TransactionRecord['transactionType'];
  amount: number;
  occurredAt: string;
}) {
  return postJson<TransactionRecord>('/api/transactions', input);
}

export function getTransactionHistory(userId: string) {
  return getJson<TransactionRecord[]>(`/api/users/${userId}/transactions`);
}

// ---- Phase 15 - Section 2: 알림 ----

export interface NotificationRecord {
  id: string;
  userId: string;
  metric: string;
  severity: 'warning' | 'critical' | 'resolved';
  value: number;
  threshold: number;
  snapshotDate: string;
  readAt: string | null;
  createdAt: string;
}

export function getNotifications(
  userId: string,
  options: { unreadOnly?: boolean; limit?: number } = {},
) {
  const query = new URLSearchParams();
  if (options.unreadOnly) query.set('unreadOnly', 'true');
  if (options.limit !== undefined) query.set('limit', String(options.limit));

  const suffix = query.toString() ? `?${query}` : '';
  return getJson<NotificationRecord[]>(`/api/users/${userId}/notifications${suffix}`);
}

export function getUnreadCount(userId: string) {
  return getJson<{ count: number }>(`/api/users/${userId}/notifications/unread-count`);
}

export function markNotificationRead(userId: string, notificationId: string) {
  return postJson<NotificationRecord>(
    `/api/users/${userId}/notifications/${notificationId}/read`,
    {},
  );
}

/**
 * SSE 스트림용 1회용 티켓을 받는다.
 *
 * postJson을 거치므로 액세스 토큰이 만료됐으면 request()가 refresh 후 자동으로
 * 재시도한다 — EventSource는 Authorization 헤더를 못 붙이기 때문에, 인증 갱신은
 * 반드시 이 발급 단계에서 끝나 있어야 한다.
 */
export function issueStreamTicket() {
  return postJson<{ ticket: string; expiresInMs: number }>('/api/notifications/ticket', {});
}
