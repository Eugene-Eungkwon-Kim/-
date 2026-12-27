import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { FastifyInstance } from 'fastify';
import type { Pool } from 'pg';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { checkBackupDue } from '@api/adminService';
import { cleanupTestDatabase, initializeTestDatabase } from '@db/__tests__/testDatabase';
import { BackupManager } from '@repositories/BackupManager';
import { LoanRepository } from '@repositories/LoanRepository';
import { buildServer } from '@/server/app';

/** 검토에서 재현한 결함의 회귀 테스트 — 잔액, 토큰, 분석값, 백업 */
describe('검토 결함 회귀', () => {
  let pool: Pool;
  let app: FastifyInstance;
  let backupDir: string;

  beforeEach(async () => {
    process.env.ENCRYPTION_KEY = 'ab'.repeat(32);
    pool = await initializeTestDatabase();
    backupDir = fs.mkdtempSync(path.join(os.tmpdir(), 'maars-backup-'));
    app = await buildServer(pool, { jwtSecret: 'test-secret', backupDir });
  });

  afterEach(async () => {
    await app.close();
    await cleanupTestDatabase();
    fs.rmSync(backupDir, { recursive: true, force: true });
    delete process.env.ENCRYPTION_KEY;
  });

  async function signUp(extra: object = {}) {
    const email = `r${Math.random().toString(36).slice(2)}@example.com`;
    const password = `pw-${Math.random().toString(36).slice(2)}`;
    await app.inject({
      method: 'POST',
      url: '/api/users',
      payload: { email, name: 'R', password, ...extra },
    });
    const data = (
      await app.inject({ method: 'POST', url: '/api/auth/login', payload: { email, password } })
    ).json().data;
    return {
      id: data.user.id,
      refresh: data.refreshToken,
      headers: { authorization: `Bearer ${data.token}` },
    };
  }

  type Session = Awaited<ReturnType<typeof signUp>>;

  const post = (who: Session, url: string, payload: object) =>
    app.inject({ method: 'POST', url, headers: who.headers, payload });

  async function openLoan(who: Session) {
    const payload = {
      userId: who.id,
      productId: 'p',
      originalAmount: 1000000,
      interestRate: 3,
      termMonths: 12,
      startDate: '2026-01-15',
    };
    return (await post(who, '/api/loans', payload)).json().data;
  }

  const pay = (who: Session, loanId: string, extra: object) =>
    post(who, `/api/loans/${loanId}/payments`, {
      paymentDate: '2026-02-15',
      principal: 100000,
      interest: 0,
      ...extra,
    });

  it('동시에 들어온 상환이 모두 잔액에 반영된다', async () => {
    const who = await signUp();
    const loan = await openLoan(who);

    await Promise.all(Array.from({ length: 5 }, () => pay(who, loan.id, {})));

    const row = (
      await pool.query('SELECT current_balance, total_paid FROM loans WHERE id = $1', [loan.id])
    ).rows[0];
    expect(row).toEqual({ current_balance: 500000, total_paid: 500000 });
  });

  it.each(['failed', 'pending'])('%s 상환은 기록만 하고 대출을 바꾸지 않는다', async (status) => {
    const who = await signUp();
    const loan = await openLoan(who);

    const res = await pay(who, loan.id, { principal: 1000000, status });

    expect(res.json().data).toMatchObject({
      currentBalance: 1000000,
      totalPaid: 0,
      status: loan.status,
    });
    const count = await pool.query('SELECT COUNT(*) AS n FROM loan_payments WHERE loan_id = $1', [
      loan.id,
    ]);
    expect(Number(count.rows[0].n)).toBe(1);
  });

  it('문자열 숫자는 거부한다', async () => {
    const who = await signUp();
    const loan = await openLoan(who);

    expect((await pay(who, loan.id, { principal: '100', interest: '0' })).statusCode).toBe(400);
    const term = await post(who, '/api/loans', {
      userId: who.id,
      productId: 'p',
      originalAmount: 1000000,
      interestRate: 3,
      termMonths: '240',
      startDate: '2026-01-15',
    });
    expect(term.statusCode).toBe(400);
  });

  it('같은 리프레시 토큰은 동시에 보내도 한 번만 쓸 수 있다', async () => {
    for (let trial = 0; trial < 5; trial++) {
      const who = await signUp();
      const send = () =>
        app.inject({
          method: 'POST',
          url: '/api/auth/refresh',
          payload: { refreshToken: who.refresh },
        });

      const statuses = (await Promise.all([send(), send(), send()])).map((r) => r.statusCode);

      expect(statuses.filter((s) => s === 200)).toHaveLength(1);
    }
  });

  it('입력한 0 은 0 이고, 위험 평가가 월 잉여금을 소득으로 덮지 않는다', async () => {
    const who = await signUp({
      financialSnapshot: {
        monthlyIncome: 3000000,
        monthlyExpenses: 2900000,
        totalDebt: 0,
        totalAssets: 0,
      },
    });
    const body = { userId: who.id, snapshotDate: '2026-12-01' };
    const surplus = async () =>
      (
        await pool.query('SELECT monthly_surplus FROM financial_snapshots WHERE user_id = $1', [
          who.id,
        ])
      ).rows[0].monthly_surplus;

    const analysis = (await post(who, '/api/analytics/financial-analysis', body)).json().data;
    await post(who, '/api/analytics/risk-assessment', body);

    expect(analysis.currentStatus).toMatchObject({
      totalDebt: 0,
      totalAssets: 0,
      netWorth: 0,
      debtToIncomeRatio: 0,
    });
    expect(await surplus()).toBe(100000);
  });

  it.each([
    ['완납', "status = 'closed', current_balance = 0, next_payment_date = NULL", 'closed'],
    ['상환', "current_balance = 500000, next_payment_date = '2026-03-15'", 'active'],
  ])('연체 판정과 겹친 %s 은 연체로 덮이지 않는다', async (_, change, expected) => {
    const loan = await openLoan(await signUp());
    const payer = await pool.connect();
    await payer.query('BEGIN');
    await payer.query(`UPDATE loans SET ${change} WHERE id = $1`, [loan.id]);

    const detecting = new LoanRepository(pool).detectDelinquentLoans('2026-03-01');
    await new Promise((resolve) => setTimeout(resolve, 300));
    await payer.query('COMMIT');
    payer.release();
    const marked = await detecting;

    const row = (await pool.query('SELECT status FROM loans WHERE id = $1', [loan.id])).rows[0];
    expect([row.status, marked]).toEqual([expected, []]);
  });

  it('실패한 백업은 완료로 치지 않는다', async () => {
    await pool.query(
      "INSERT INTO backup_history (id, backup_type, backup_path, size_bytes, status) VALUES ('f', 'full', '/x', 0, 'failed')",
    );

    const due = await checkBackupDue(
      pool,
      backupDir,
      24,
      new Date(Date.now() + 3600_000).toISOString(),
    );

    expect(due).toEqual({ success: true, data: true });
  });

  it('백업 도중에 들어온 기록이 있어도 복원된다', async () => {
    await openLoan(await signUp());
    let injected = false;
    const writeOnce = async (sql: string) => {
      if (injected || sql !== 'SELECT * FROM users') return;
      injected = true;
      await openLoan(await signUp());
    };
    const spy = <T extends object>(target: T): T =>
      new Proxy(target, {
        get: (t: any, key) => {
          if (key === 'connect') return async () => spy(await t.connect());
          if (key !== 'query') return typeof t[key] === 'function' ? t[key].bind(t) : t[key];
          return async (sql: string, values?: unknown[]) => {
            const result = await t.query(sql, values);
            await writeOnce(sql);
            return result;
          };
        },
      });

    const backup = await new BackupManager(spy(pool), backupDir).createFullBackup();

    expect(injected).toBe(true);
    const sql = fs.readFileSync(backup.backupPath, 'utf-8');
    const tables = await pool.query(
      "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'schema_migrations'",
    );
    await pool.query(
      `TRUNCATE ${tables.rows.map((r: { tablename: string }) => r.tablename).join(', ')} CASCADE`,
    );
    const client = await pool.connect();
    try {
      await expect(client.query(sql)).resolves.toBeDefined();
    } finally {
      await client.query('ROLLBACK').catch(() => undefined);
      client.release();
    }
  });
});
