import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { Pool } from 'pg';
import { initializeTestDatabase, cleanupTestDatabase } from '@db/__tests__/testDatabase';
import { buildServer } from '@/server/app';
import type { FastifyInstance } from 'fastify';
import {
  calculateMetrics,
  simulateConcurrentLoad,
  formatMetricsTable,
  type LoadTestResult,
} from './utils/performanceUtils';

/**
 * Day 12 - Task E (δ=800): 성능 기준 설정 (Performance Benchmarking)
 *
 * Baseline performance measurement for critical API endpoints.
 * Tests measure response times under various load conditions.
 */
describe('Performance Benchmarks (Day 12 - Task E, δ=800)', () => {
  let pool: Pool;
  let app: FastifyInstance;
  let backupDir: string;
  const results: LoadTestResult[] = [];

  beforeEach(async () => {
    process.env.ENCRYPTION_KEY = 'de0de0de0de0de0de0de0de0de0de0de0de0de0de0de0de0de0de0de0de0de0d';
    pool = await initializeTestDatabase();
    backupDir = fs.mkdtempSync(path.join(os.tmpdir(), 'maars-perf-spec-'));
    app = await buildServer(pool, { jwtSecret: 'test-secret', backupDir });
  });

  afterEach(async () => {
    fs.rmSync(backupDir, { recursive: true, force: true });
    await cleanupTestDatabase();
    delete process.env.ENCRYPTION_KEY;
  });

  // Helper to register a user and get auth token
  async function registerAndLogin(email: string): Promise<{ userId: string; token: string }> {
    const registerRes = await app.inject({
      method: 'POST',
      url: '/api/users',
      payload: { email, name: 'Test User', password: 'test-password-123' },
    });
    const userId = registerRes.json().data.id;

    const loginRes = await app.inject({
      method: 'POST',
      url: '/api/auth/login',
      payload: { email, password: 'test-password-123' },
    });
    const token = loginRes.json().data.token;

    return { userId, token };
  }

  describe('E1: User Registration Performance', () => {
    it('should register single user in acceptable time', async () => {
      // 측정 대상은 정상 상태의 등록 비용(bcrypt + INSERT)이다. 파일의 첫 요청을
      // 그대로 재면 커넥션 풀 최초 획득과 JIT 예열이 함께 잡혀, 스위트가 무거워질
      // 때마다 임계값을 넘나든다. 한 건을 버리고 그 다음을 측정한다.
      await app.inject({
        method: 'POST',
        url: '/api/users',
        payload: { email: 'warmup-user@example.com', name: 'Warmup User', password: 'test-password-123' },
      });

      const startTime = performance.now();
      const res = await app.inject({
        method: 'POST',
        url: '/api/users',
        payload: { email: 'single-user@example.com', name: 'Single User', password: 'test-password-123' },
      });
      const latency = performance.now() - startTime;

      expect(res.statusCode).toBe(200);
      expect(latency).toBeLessThan(300); // Single request should be < 300ms (includes bcrypt hashing)
    });

    it('should handle concurrent registrations with acceptable latency', async () => {
      const result = await simulateConcurrentLoad(
        async (config: any) => {
          const startTime = performance.now();
          const res = await app.inject(config);
          return { statusCode: res.statusCode, latency: performance.now() - startTime };
        },
        {
          endpoint: '/api/users',
          method: 'POST',
          concurrency: 10,
          totalRequests: 20,
          requestFactory: (index) => ({
            method: 'POST',
            url: '/api/users',
            payload: {
              email: `user-${Date.now()}-${index}@example.com`,
              name: `User ${index}`,
              password: 'test-password-123',
            },
          }),
        }
      );

      results.push(result);
      expect(result.successCount).toBe(20);
      expect(result.latency.p95).toBeLessThan(1500); // p95 should be < 1500ms (includes password hashing)
    });
  });

  describe('E2: Login Performance', () => {
    it('should authenticate user in acceptable time', async () => {
      const { email } = { email: 'login-perf@example.com' };
      await registerAndLogin(email);

      const startTime = performance.now();
      const res = await app.inject({
        method: 'POST',
        url: '/api/auth/login',
        payload: { email, password: 'test-password-123' },
      });
      const latency = performance.now() - startTime;

      expect(res.statusCode).toBe(200);
      expect(latency).toBeLessThan(300); // Single login should be < 300ms
    });

    it('should handle concurrent login attempts', async () => {
      const userEmail = `concurrent-login-${Date.now()}@example.com`;
      // Register user first
      const registerRes = await app.inject({
        method: 'POST',
        url: '/api/users',
        payload: { email: userEmail, name: 'Test User', password: 'test-password-123' },
      });
      expect(registerRes.statusCode).toBe(200);

      const result = await simulateConcurrentLoad(
        async (config: any) => {
          const startTime = performance.now();
          const res = await app.inject(config);
          return { statusCode: res.statusCode, latency: performance.now() - startTime };
        },
        {
          endpoint: '/api/auth/login',
          method: 'POST',
          concurrency: 3,
          totalRequests: 6,
          requestFactory: () => ({
            method: 'POST',
            url: '/api/auth/login',
            payload: { email: userEmail, password: 'test-password-123' },
          }),
        }
      );

      results.push(result);
      expect(result.successCount).toBeGreaterThan(2);
      expect(result.latency.p95).toBeLessThan(500); // p95 should be < 500ms
    });
  });

  describe('E3: Loan Portfolio Query Performance', () => {
    it('should query empty portfolio quickly', async () => {
      const { userId, token } = await registerAndLogin('loan-query@example.com');

      const startTime = performance.now();
      const res = await app.inject({
        method: 'GET',
        url: `/api/users/${userId}/loans`,
        headers: { authorization: `Bearer ${token}` },
      });
      const latency = performance.now() - startTime;

      expect(res.statusCode).toBe(200);
      expect(latency).toBeLessThan(150);
    });

    it('should query portfolio with multiple loans', async () => {
      const { userId, token } = await registerAndLogin(`loan-perf-${Date.now()}@example.com`);

      // Add 10 loans
      for (let i = 0; i < 10; i++) {
        await app.inject({
          method: 'POST',
          url: '/api/loans',
          headers: { authorization: `Bearer ${token}` },
          payload: {
            userId,
            productId: `product-${i}`,
            originalAmount: 100000 + i * 10000,
            interestRate: 3.0 + i * 0.1,
            termMonths: 60 + i * 12,
            startDate: '2025-01-01',
          },
        });
      }

      const startTime = performance.now();
      const res = await app.inject({
        method: 'GET',
        url: `/api/users/${userId}/loans`,
        headers: { authorization: `Bearer ${token}` },
      });
      const latency = performance.now() - startTime;

      expect(res.statusCode).toBe(200);
      expect(latency).toBeLessThan(250); // Should still be fast with 10 loans
      expect(res.json().data.length).toBe(10);
    });
  });

  describe('E4: Transaction History Query Performance', () => {
    it('should query empty transaction history quickly', async () => {
      const { userId, token } = await registerAndLogin(`tx-query@example.com`);

      const startTime = performance.now();
      const res = await app.inject({
        method: 'GET',
        url: `/api/users/${userId}/transactions`,
        headers: { authorization: `Bearer ${token}` },
      });
      const latency = performance.now() - startTime;

      expect(res.statusCode).toBe(200);
      expect(latency).toBeLessThan(150);
    });

    it('should handle multiple concurrent profile queries', async () => {
      const { userId, token } = await registerAndLogin(`concurrent-profile@example.com`);

      const result = await simulateConcurrentLoad(
        async (config: any) => {
          const startTime = performance.now();
          const res = await app.inject(config);
          return { statusCode: res.statusCode, latency: performance.now() - startTime };
        },
        {
          endpoint: `/api/users/${userId}`,
          method: 'GET',
          concurrency: 10,
          totalRequests: 20,
          requestFactory: () => ({
            method: 'GET',
            url: `/api/users/${userId}`,
            headers: { authorization: `Bearer ${token}` },
          }),
        }
      );

      results.push(result);
      expect(result.successCount).toBe(20);
      expect(result.latency.p95).toBeLessThan(250); // p95 for read should be < 250ms
    });
  });

  describe('E5: Database Performance Characteristics', () => {
    it('should measure transaction record creation latency', async () => {
      const { userId, token } = await registerAndLogin(`tx-record@example.com`);

      const latencies: number[] = [];
      for (let i = 0; i < 5; i++) {
        const startTime = performance.now();
        await app.inject({
          method: 'POST',
          url: '/api/transactions',
          headers: { authorization: `Bearer ${token}` },
          payload: {
            userId,
            transactionType: 'deposit',
            amount: 10000 + i * 1000,
            occurredAt: '2025-01-01',
          },
        });
        latencies.push(performance.now() - startTime);
      }

      const metrics = calculateMetrics(latencies);
      expect(metrics.p95).toBeLessThan(300); // Transaction creation should be < 300ms p95
    });

    it('should maintain performance under moderate load', async () => {
      const { userId, token } = await registerAndLogin(`load-test@example.com`);

      const result = await simulateConcurrentLoad(
        async (config: any) => {
          const startTime = performance.now();
          const res = await app.inject(config);
          return { statusCode: res.statusCode, latency: performance.now() - startTime };
        },
        {
          endpoint: '/api/loans',
          method: 'POST',
          concurrency: 5,
          totalRequests: 15,
          requestFactory: (index) => ({
            method: 'POST',
            url: '/api/loans',
            headers: { authorization: `Bearer ${token}` },
            payload: {
              userId,
              productId: `product-perf-${index}`,
              originalAmount: 200000,
              interestRate: 4.5,
              termMonths: 72,
              startDate: '2025-01-01',
            },
          }),
        }
      );

      results.push(result);
      expect(result.successCount).toBeGreaterThan(10);
      expect(result.errorRate).toBeLessThan(25); // Allow some failures under load
    });
  });

  describe('E6: Extended Load / Scaling Test (100+ concurrent users)', () => {
    // PERFORMANCE.md "Scaling Tests: Plan load tests with 100+ concurrent
    // users" — this was open until now. The other scenarios above share the
    // file's test-sized connection pool (max: 5, see testDatabase.ts), which
    // is appropriate for them but would make a 100-concurrent run measure
    // pool queueing instead of the app's own scaling behavior. This block
    // gets its own pool sized like production (connection.ts: max: 20)
    // instead of touching the shared default for every other test.
    let scalePool: Pool;
    let scaleApp: FastifyInstance;
    let scaleBackupDir: string;

    beforeEach(async () => {
      scalePool = await initializeTestDatabase({ max: 20 });
      scaleBackupDir = fs.mkdtempSync(path.join(os.tmpdir(), 'maars-perf-scale-'));
      scaleApp = await buildServer(scalePool, { jwtSecret: 'test-secret', backupDir: scaleBackupDir });
    });

    afterEach(() => {
      fs.rmSync(scaleBackupDir, { recursive: true, force: true });
    });

    it(
      'should handle 100+ concurrent registrations (production-sized pool)',
      async () => {
        const result = await simulateConcurrentLoad(
          async (config: any) => {
            const startTime = performance.now();
            const res = await scaleApp.inject(config);
            return { statusCode: res.statusCode, latency: performance.now() - startTime };
          },
          {
            endpoint: '/api/users',
            method: 'POST',
            concurrency: 100,
            totalRequests: 150,
            requestFactory: (index) => ({
              method: 'POST',
              url: '/api/users',
              payload: {
                email: `scale-user-${Date.now()}-${index}@example.com`,
                name: `Scale User ${index}`,
                password: 'test-password-123',
              },
            }),
          }
        );

        results.push({ ...result, scenario: `${result.scenario} [100+ pool=20]` });
        // 느슨한 문턱값: 이 테스트의 목적은 "몇 ms 이내"를 강제하는 게
        // 아니라 100명 동시 접속에서 깨지지 않고 성공률을 유지하는지
        // 확인하는 것 — 구체적인 p95 숫자는 PERFORMANCE.md에 측정값으로
        // 남긴다.
        expect(result.successCount).toBe(150);
        expect(result.errorRate).toBe(0);
      },
      30000
    );

    it(
      'should handle 100+ concurrent reads on a cheap endpoint',
      async () => {
        const { userId, token } = await (async () => {
          const email = `scale-read-${Date.now()}@example.com`;
          const registerRes = await scaleApp.inject({
            method: 'POST',
            url: '/api/users',
            payload: { email, name: 'Scale Read User', password: 'test-password-123' },
          });
          const id = registerRes.json().data.id;
          const loginRes = await scaleApp.inject({
            method: 'POST',
            url: '/api/auth/login',
            payload: { email, password: 'test-password-123' },
          });
          return { userId: id, token: loginRes.json().data.token };
        })();

        const result = await simulateConcurrentLoad(
          async (config: any) => {
            const startTime = performance.now();
            const res = await scaleApp.inject(config);
            return { statusCode: res.statusCode, latency: performance.now() - startTime };
          },
          {
            endpoint: `/api/users/${userId}`,
            method: 'GET',
            concurrency: 100,
            totalRequests: 200,
            requestFactory: () => ({
              method: 'GET',
              url: `/api/users/${userId}`,
              headers: { authorization: `Bearer ${token}` },
            }),
          }
        );

        results.push({ ...result, scenario: `${result.scenario} [100+ pool=20]` });
        expect(result.successCount).toBe(200);
        expect(result.errorRate).toBe(0);
      },
      30000
    );
  });

  describe('Performance Summary', () => {
    it('should output performance results', () => {
      // This test acts as a placeholder to collect results
      // In a real scenario, results would be written to a file or report
      if (results.length > 0) {
        console.log('\n=== Performance Benchmark Results ===');
        console.log(formatMetricsTable(results));
        console.log('\n');
      }
    });
  });
});
