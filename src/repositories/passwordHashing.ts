// bcryptjs(순수 JS, 네이티브 애드온 없음)는 async API를 써도 CPU 바운드 해싱이
// libuv 워커풀로 안 넘어가 메인 스레드에서 처리량을 못 얻는다(실측:
// PERFORMANCE.md "Priority 1: User Registration" 2026-12-14 항목). 이 모듈은
// 작은 worker_threads 풀에 해싱을 맡겨 실제 병렬화를 얻는다 — 워커 안에서는
// 동기 bcrypt를 써도 그 워커 하나만 블로킹되고, 메인 스레드와 다른 워커는
// 영향받지 않는다.

import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { Worker } from 'node:worker_threads';

// vite-node가 의존 모듈에 넘기는 import.meta.url은 콘솔에 찍으면 정상적인
// file:// 문자열처럼 보이지만 실제 타입은 원시 string이 아니라서, URL
// 생성자에 base로 그냥 넘기면 "The URL must be of scheme file"로 실패한다
// (테스트로 직접 재현·확인함) — String()으로 강제 변환해야 한다.
const WORKER_PATH = fileURLToPath(new URL('./passwordHashing.worker.js', String(import.meta.url)));
const POOL_SIZE = Math.max(1, Math.min(4, os.cpus().length));

interface WorkerResponse {
  id: number;
  result?: string | boolean;
  error?: string;
}

interface PendingRequest {
  resolve: (value: string | boolean) => void;
  reject: (err: Error) => void;
}

class PasswordHashingPool {
  private readonly workers: Worker[] = [];
  private readonly pending = new Map<number, PendingRequest>();
  private nextId = 0;

  private ensureWorkers(): void {
    while (this.workers.length < POOL_SIZE) {
      const worker = new Worker(WORKER_PATH);
      worker.unref(); // 이 풀이 프로세스 종료를 막지 않게 한다 (테스트·서버 종료 모두 영향 없음)
      worker.on('message', (msg: WorkerResponse) => this.handleMessage(msg));
      worker.on('error', (err: Error) => this.rejectAllPending(err));
      this.workers.push(worker);
    }
  }

  private handleMessage(msg: WorkerResponse): void {
    const pending = this.pending.get(msg.id);
    if (!pending) return;
    this.pending.delete(msg.id);
    if (msg.error) pending.reject(new Error(msg.error));
    else pending.resolve(msg.result as string | boolean);
  }

  private rejectAllPending(err: Error): void {
    for (const pending of this.pending.values()) pending.reject(err);
    this.pending.clear();
  }

  private dispatch(
    action: 'hash' | 'compare',
    password: string,
    saltRoundsOrHash: string | number,
  ): Promise<string | boolean> {
    this.ensureWorkers();
    const id = this.nextId++;
    const worker = this.workers[id % this.workers.length];
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      worker.postMessage({ id, action, password, saltRoundsOrHash });
    });
  }

  async hash(password: string, saltRounds: number): Promise<string> {
    return (await this.dispatch('hash', password, saltRounds)) as string;
  }

  async compare(password: string, hash: string): Promise<boolean> {
    return (await this.dispatch('compare', password, hash)) as boolean;
  }
}

const pool = new PasswordHashingPool();

export function hashPassword(password: string, saltRounds: number): Promise<string> {
  return pool.hash(password, saltRounds);
}

export function comparePassword(password: string, hash: string): Promise<boolean> {
  return pool.compare(password, hash);
}
