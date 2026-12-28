import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { Pool, PoolClient } from 'pg';
import { MIGRATIONS_DIR } from '../connection';
import {
  applyMigrationsAsync,
  getMigrationStatusAsync,
  rollbackLastMigrationAsync,
} from '../migrationRunner';
import { createTestPool } from './testDatabase';

/** 서버 여러 대가 동시에 시작할 때. 다른 시험과 겹치지 않게 전용 스키마를 쓴다. */
describe('마이그레이션 동시 실행', () => {
  const SCHEMA = 'migration_lock_test';
  let pool: Pool;
  let clients: PoolClient[];

  beforeEach(async () => {
    pool = createTestPool();
    await pool.query(`DROP SCHEMA IF EXISTS ${SCHEMA} CASCADE`);
    await pool.query(`CREATE SCHEMA ${SCHEMA}`);
    clients = [await pool.connect(), await pool.connect(), await pool.connect()];
    for (const client of clients) await client.query(`SET search_path TO ${SCHEMA}`);
  });

  afterEach(async () => {
    for (const client of clients) client.release(true);
    await pool.query(`DROP SCHEMA IF EXISTS ${SCHEMA} CASCADE`);
    await pool.end();
  });

  const appliedCount = async () =>
    (await getMigrationStatusAsync(clients[0], MIGRATIONS_DIR)).filter((m) => m.applied).length;

  it('동시에 시작해도 모두 성공하고 각 마이그레이션은 한 번만 적용된다', async () => {
    const results = await Promise.all(clients.map((c) => applyMigrationsAsync(c, MIGRATIONS_DIR)));

    const total = await appliedCount();
    expect(results.flat()).toHaveLength(total);
    expect(results.filter((applied) => applied.length > 0)).toHaveLength(1);
  });

  it('동시에 롤백하면 서로 다른 단계를 되돌린다', async () => {
    await applyMigrationsAsync(clients[0], MIGRATIONS_DIR);
    const total = await appliedCount();

    const rolled = await Promise.all(
      clients.slice(0, 2).map((c) => rollbackLastMigrationAsync(c, MIGRATIONS_DIR)),
    );

    expect(new Set(rolled).size).toBe(2);
    expect(await appliedCount()).toBe(total - 2);
  });

  it('실패해도 잠금을 남기지 않는다', async () => {
    await expect(applyMigrationsAsync(clients[0], '/no/such/dir')).rejects.toThrow();

    const held = await pool.query(
      "SELECT count(*)::int AS n FROM pg_locks WHERE locktype = 'advisory'",
    );
    expect(held.rows[0].n).toBe(0);
  });
});
